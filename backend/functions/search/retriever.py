import os
from time import perf_counter
from typing import Dict, List, Optional

import pandas as pd
from dotenv import find_dotenv, load_dotenv
from google.cloud.firestore_v1.base_vector_query import DistanceMeasure
from google.cloud.firestore_v1.vector import Vector
from integrations import EmbeddingsManager, FirebaseManager
from loguru import logger
from utils.catalog_pagination import DETAIL_FIELDS
from utils.latency import log_elapsed
from utils.scheme_lifecycle import NON_SEARCHABLE_STATUSES

from .scorers import (
    PHONE_BOOST,
    compute_vec_scores,
    place_for,
    rank_results,
    similar_match,
    takes_calls,
    town_adjustment,
)


load_dotenv(find_dotenv())

os.environ["KMP_DUPLICATE_LIB_OK"] = "True"

# Collection for storing embeddings (separate from schemes collection)
EMBEDDINGS_COLLECTION = "schemes_embeddings"
SCHEMES_COLLECTION = "schemes"

# Search funnel tuning. We score essentially the whole candidate pool, then
# keep everything that clears the relevance bar. The result count is driven by
# relevance (and an optional user-requested target), not a fixed top-N. Values
# are starting points to be tuned against real queries.
#
# RETRIEVAL_LIMIT is a sentinel, not a result count: find_nearest returns at
# most the whole collection, so a value at/above the corpus size means
# "retrieve everything". 1000 is Firestore's hard maximum for find_nearest.limit
# and comfortably exceeds the current corpus, so it stands in for "all
# candidates". The relevance threshold (not this number) decides what's returned.
RETRIEVAL_LIMIT = 1000  # Firestore's max find_nearest limit; effectively "all candidates"
# Permissive relevance floor on the normalized combined score (0-1). It is not a
# precise relevance gate (embedding distances are too compressed for that without
# a reranker); empirically it keeps hundreds of results for a broad query and a
# focused handful for a specific one, while dropping the clearly-irrelevant tail.
# Ranking carries relevance; this only trims the tail. Tune against real queries.
RELEVANCE_THRESHOLD = 0.6
SAFETY_CEILING = 300  # hard upper bound on results returned, regardless of request
MIXED_CEILING = 200  # for several queries: 300 came to 1001 KB on dev, and Firestore refuses a save over 1 MiB
# How many top-ranked schemes the LLM reads to write its answer. The UI shows all
# relevant results (the user scrolls); the LLM only needs the top slice, which
# bounds per-turn token cost as the corpus grows.
LLM_RESULT_LIMIT = 50
# How many of the closest schemes `similar_scheme_ids` considers. On the Dec 2026
# corpus, 100 finds everything worth showing, for an eighth of the reads.
SIMILAR_POOL_SIZE = 100
# Below this, two schemes are not similar enough to say so, and a page shows a
# short row or none. In blind ratings of 69 schemes it cut useless suggestions
# from 20% to 5%. Those used an open embedding model, so check real rows after
# changing ours. Raise it for fewer, surer rows.
SIMILAR_MIN_MATCH = 0.3
# What `similar_match` reads, and `status`.
SIMILAR_FIELDS = ["scheme", "search_booster", "scheme_type", "what_it_gives", "who_is_it_for", "status"]


def fetch_schemes_by_ids(firebase_manager: FirebaseManager, scheme_ids: List[str]) -> tuple[List[Dict], List[str]]:
    """Fetch schemes by Firestore document ID, preserving request order."""

    db = firebase_manager.firestore_client
    unique_scheme_ids = list(dict.fromkeys([scheme_id.strip() for scheme_id in scheme_ids if scheme_id.strip()]))
    if not unique_scheme_ids:
        return [], []

    scheme_details_by_id: dict[str, Dict] = {}

    collection = db.collection(SCHEMES_COLLECTION)
    doc_refs = [collection.document(scheme_id) for scheme_id in unique_scheme_ids]
    for doc in db.get_all(doc_refs):
        if not doc.exists:
            continue

        scheme_data = doc.to_dict()
        if scheme_data.get("status") in NON_SEARCHABLE_STATUSES:
            continue
        # Search results stream to the browser, so drop internal fields here.
        public_data = {field: scheme_data[field] for field in DETAIL_FIELDS if field in scheme_data}
        public_data["scheme_id"] = doc.id
        scheme_details_by_id[doc.id] = public_data

    scheme_details = [
        scheme_details_by_id[scheme_id] for scheme_id in unique_scheme_ids if scheme_id in scheme_details_by_id
    ]
    missing_scheme_ids = [scheme_id for scheme_id in unique_scheme_ids if scheme_id not in scheme_details_by_id]

    return scheme_details, missing_scheme_ids


def _nearest(db, vector: Vector, limit: int) -> tuple[List[str], List[float]]:
    """Ids and real cosine distances of the schemes closest to a vector."""
    vector_query = (
        db.collection(EMBEDDINGS_COLLECTION)
        .select(["vector_distance"])
        .find_nearest(
            vector_field="embedding",
            query_vector=vector,
            distance_measure=DistanceMeasure.COSINE,
            limit=limit,
            distance_result_field="vector_distance",
        )
    )
    results = vector_query.get()
    return [doc.id for doc in results], [doc.to_dict().get("vector_distance") for doc in results]


def similar_scheme_ids(firebase_manager: FirebaseManager, scheme_id: str) -> List[str]:
    """
    Schemes similar enough to stand in for this one, best match first. Often few,
    sometimes none: nothing is added to fill a row.

    It reads the embedding search already stores, so no model is called. Also empty
    when the scheme has no embedding: unknown, unlisted, or not indexed yet.
    """
    db = firebase_manager.firestore_client
    own = db.collection(EMBEDDINGS_COLLECTION).document(scheme_id).get()
    if not own.exists:
        return []

    # One extra, because the closest scheme to a scheme is itself.
    nearest = zip(*_nearest(db, own.get("embedding"), SIMILAR_POOL_SIZE + 1))
    distances = {other_id: distance for other_id, distance in nearest if other_id != scheme_id}
    furthest = max(distances.values(), default=0)
    if not furthest:
        return []

    schemes = db.collection(SCHEMES_COLLECTION)
    refs = [schemes.document(doc_id) for doc_id in [scheme_id, *distances]]
    # A scheme that was just unlisted or deleted keeps its embedding until the next reindex.
    found = {doc.id: doc.to_dict() for doc in db.get_all(refs, field_paths=SIMILAR_FIELDS) if doc.exists}
    details = {doc_id: data for doc_id, data in found.items() if data.get("status") not in NON_SEARCHABLE_STATUSES}
    if scheme_id not in details:
        return []

    # Distances mean different things in different embedding models. Measured
    # against the furthest of the pool, four models agree on what is close.
    matches = {
        other_id: similar_match(1 - distance / furthest, details[scheme_id], details[other_id])
        for other_id, distance in distances.items()
        if other_id in details
    }
    return sorted(
        (other_id for other_id, match in matches.items() if match >= SIMILAR_MIN_MATCH),
        key=matches.__getitem__,
        reverse=True,
    )


class SearchModel:
    """Singleton-patterned class for schemes search model"""

    _instance = None

    db = None
    embeddings = None
    index = None

    firebase_manager = None

    initialised = False

    @classmethod
    def initialise(cls):
        """Initialises the class by loading data from firestore, and loading pretrained models to Transformers"""

        if cls.initialised:
            return

        cls.db = cls.firebase_manager.firestore_client
        cls.embeddings = EmbeddingsManager("text-embedding-3-large").model
        # Note: Vector search uses Firestore's findNearest() on schemes_embeddings collection
        # No separate index initialization needed - Firestore handles it

        cls.initialised = True

    def fetch_schemes_batch(self, scheme_ids: List[str], trace_id: str | None = None) -> List[Dict]:
        """
        Fetch multiple schemes with one Firestore get_all call and remove scraped_text.

        Args:
            scheme_ids (List[str]): List of scheme IDs to fetch

        Returns:
            List[Dict]: List of scheme details as dictionaries
        """

        # Lifecycle changes must be visible immediately; do not cache documents.
        started_at = perf_counter()
        scheme_details, _ = fetch_schemes_by_ids(self.__class__.firebase_manager, scheme_ids)
        log_elapsed(logger, trace_id, "scheme_hydration", started_at, candidate_count=len(scheme_ids))
        return scheme_details

    def __new__(cls, firebase_manager: FirebaseManager):
        """Implementation of singleton pattern (returns initialised instance)"""

        if cls._instance is None:
            cls._instance = super(SearchModel, cls).__new__(cls)
            cls.firebase_manager = firebase_manager
            # Initialize the instance (e.g., load models)
            cls._instance.initialise()
        return cls._instance

    def __init__(self, firebase_manager: FirebaseManager):
        if not self.__class__.initialised:
            self.__class__.firebase_manager = firebase_manager
            self.__class__.initialise()

    def search(
        self,
        query_text: str,
        pool_size: Optional[int] = None,
        trace_id: str | None = None,
    ) -> pd.DataFrame:
        """
        Embed the input query, search the Firestore vector index across the whole
        candidate pool, and return a merged DataFrame containing scheme metadata
        and the real cosine distance for each match.
        """
        if pool_size is None:
            pool_size = RETRIEVAL_LIMIT

        # Step 1: Generate query embedding
        started_at = perf_counter()
        vec = self.__class__.embeddings.embed_query(query_text)
        log_elapsed(logger, trace_id, "query_embedding", started_at)

        # Step 2: Query embeddings collection using Firestore vector search,
        # asking Firestore to return the actual cosine distance per match.
        # find_nearest returns at most the whole collection, so a sentinel limit
        # above the corpus size means "retrieve everything".
        started_at = perf_counter()
        ids, distances = _nearest(self.__class__.db, Vector(vec), pool_size)
        log_elapsed(logger, trace_id, "firestore_vector_query", started_at, candidate_count=len(ids))

        if not ids:
            logger.warning(f"No vector search results for query: {query_text}")
            return pd.DataFrame(columns=["scheme_id", "vec_similarity_score", "query"])

        # Convert the real cosine distances into normalized relevance scores
        score_df = compute_vec_scores(ids, distances)

        # Step 3: Fetch full scheme data from schemes collection
        try:
            scheme_df = pd.DataFrame(self.fetch_schemes_batch(ids, trace_id=trace_id))
        except Exception as e:
            logger.error("Error fetching schemes: %s", e)
            raise

        if scheme_df.empty:
            logger.warning(f"No schemes found for doc_ids: {ids}")
            return pd.DataFrame(columns=["scheme_id", "vec_similarity_score", "query"])

        merged = pd.merge(scheme_df, score_df, on="scheme_id")
        merged["query"] = query_text
        return merged

    def rank(self, query_text: str, results: pd.DataFrame) -> pd.DataFrame:
        """
        Apply BM25 ranking to the provided search results and compute combined scores.
        """
        # Delegate ranking to the external ranker helper
        return rank_results(query_text, results)

    def aggregate_and_rank_results(
        self,
        query_text: str,
        threshold: Optional[float] = None,
        requested_target: Optional[int] = None,
        trace_id: str | None = None,
        exclude_scheme_id: str | None = None,
        town: str | None = None,
        by_phone: bool = False,
        whole_town: bool = False,
    ) -> pd.DataFrame:
        """
        Perform hybrid vector + BM25 retrieval, then return a relevance-driven
        result set: every candidate whose combined score clears `threshold`,
        ordered best-first.

        `requested_target` is the count the user asked for (e.g. "20 healthcare
        schemes"). It caps the results, but the relevance floor always wins: we
        never pad below `threshold` to hit the number. When no target is given,
        all above-threshold results are returned. A hard `SAFETY_CEILING` always
        applies. The result count therefore varies with the query.

        `town` is a planning area. It moves schemes there up and schemes only in
        other towns down, before `requested_target` is counted out. `by_phone`
        moves phone lines up in the same way, whatever town they are in.

        `whole_town` is for someone who named a town and no need: only the
        schemes in the town, then those that serve it from elsewhere. No
        threshold, because nothing says what would be relevant.
        """
        if threshold is None:
            threshold = RELEVANCE_THRESHOLD

        cap = SAFETY_CEILING if requested_target is None else min(requested_target, SAFETY_CEILING)

        # Retrieve the full candidate pool, independent of how many we return.
        # Lifecycle changes must be visible immediately, so ranked metadata is not cached.
        results = self.search(query_text, trace_id=trace_id)

        # Handle empty results - skip ranking if no vector results
        if results.empty:
            logger.warning(f"No search results to rank for query: {query_text}")
            return results

        started_at = perf_counter()
        ranked = self.rank(query_text, results).drop_duplicates("scheme_id")
        log_elapsed(logger, trace_id, "bm25_hybrid_ranking", started_at, candidate_count=len(results))

        ranked = ranked[ranked["scheme_id"] != exclude_scheme_id]
        if town and whole_town:
            places = pd.Series(
                [place_for(town, scheme) for scheme in ranked.to_dict(orient="records")], index=ranked.index
            )
            if (places == "in").any():  # otherwise a normal search, which also finds help for all of Singapore
                return pd.concat([ranked[places == "in"], ranked[places == "serves"]]).head(cap)

        relevant = ranked[ranked["combined_scores"] >= threshold]
        if town or by_phone:
            # The ceiling comes first, so that these only reorder.
            relevant = relevant.head(SAFETY_CEILING)
            adjustments = []
            for scheme in relevant.to_dict(orient="records"):
                if by_phone and takes_calls(scheme):
                    adjustments.append(PHONE_BOOST)  # in any town, because people can call from anywhere
                elif town:
                    adjustments.append(
                        town_adjustment(place_for(town, scheme), scheme.get("vec_similarity_score", 1.0))
                    )
                else:
                    adjustments.append(0.0)
            relevant = relevant.assign(combined_scores=relevant["combined_scores"] + adjustments)
            relevant = relevant.sort_values("combined_scores", ascending=False)
        return relevant.head(cap)
