import math
import re
import string
from typing import Any

import pandas as pd
from langchain_community.retrievers import BM25Retriever
from langchain_core.documents import Document
from utils.catalog_filtering import _as_list


VEC_SIMILARITY_WEIGHT = 0.7
BM25_SIMILARITY_WEIGHT = 0.3
# How far a town moves a scheme's score, chosen with scripts/run_town_search_eval.py. A bigger boost brings up the wrong
# kind of help, and a smaller drop leaves more schemes that are too far away in the first five. Help that is only for
# people who live elsewhere drops further.
TOWN_BOOST = 0.1
OTHER_TOWN_DROP = 0.2
FOR_OTHERS_DROP = 0.4
# Below this similarity, where the best match is 1, a scheme mostly shares words such as "child" with the search. Having no
# address may not put it ahead of a good match in another town.
WEAK_MATCH = 0.8
# Kinds of help that people apply for and don't have to travel to, as `what_it_gives` words them.
APPLIED_FOR = ("financial assistance", "mortgage assistance", "transport subsidies", "funding for", "legal aid")
# Job help mostly means a visit, unless its `how_to_apply` starts with this.
APPLY_ONLINE = re.compile(r"^\W*apply\b[^.]*\bonline\b", re.IGNORECASE)
# The same for help that comes to people, as the scheme's name or summary words it.
COMES_TO_YOU = re.compile(
    r"\bhome[- ](visit|deliver|care\b|nursing|medical|personal care|help)|\bhomecare\b"
    r"|\bdeliver(s|ed|ing|y)?\b[^.]*\b(homes?|doorstep)\b|\b(meals?|food|ration|grocery)[- ]deliver",
    re.IGNORECASE,
)
NO_PLACE = frozenset({"", "none", "no location"})
SERVES_EVERYWHERE = re.compile(
    r"^\s*(singapore|worldwide)\b|\b(islandwide|nationwide|across singapore)\b", re.IGNORECASE
)
# How far a phone line moves up when someone wants to call. On 14 saved searches, 0.15 still left a WhatsApp-only
# service in the first five.
PHONE_BOOST = 0.2
PHONE_LINE = re.compile(r"(?<!whatsapp )(?<!text )\b(helpline|hotline)", re.IGNORECASE)


# They say nothing about what someone needs, so a scheme that shares only these with a search doesn't match it.
FILLER = frozenset(
    "a an and any are as at be by for from get has have help i in is me my need needs of on or our that the their they "
    "this to was we who with you your".split()
)


def _words(text: str) -> list[str]:
    words = (word.strip(string.punctuation) for word in text.lower().split())
    return [word for word in words if word and word not in FILLER]


def rank_results(query_text: str, results: pd.DataFrame) -> pd.DataFrame:
    """Re-rank results using BM25 and combine with vector scores.

    Returns a DataFrame with 'bm25_score' and 'combined_scores' columns, sorted
    by combined score descending.
    """
    docs = [
        Document(page_content=content or "", metadata={"id": sid})
        for sid, content in zip(results["scheme_id"], results["search_booster"])
    ]
    retriever = BM25Retriever.from_documents(docs, preprocess_func=_words)
    retriever.k = len(docs)

    if retriever.vectorizer.get_scores(_words(query_text)).any():
        bm25_results = [
            (doc.metadata["id"], 1.0 - (i / retriever.k)) for i, doc in enumerate(retriever.invoke(query_text))
        ]
    else:  # no word matches, as for "help me" or a search in Chinese, so the order of the words would be random
        bm25_results = list(zip(results["scheme_id"], results["vec_similarity_score"]))
    bm25_df = pd.DataFrame(bm25_results, columns=["scheme_id", "bm25_score"])

    results = pd.merge(results, bm25_df, on="scheme_id", how="left")
    results["combined_scores"] = (
        results["vec_similarity_score"] * VEC_SIMILARITY_WEIGHT
        + results["bm25_score"].fillna(0) * BM25_SIMILARITY_WEIGHT
    )
    return results.sort_values("combined_scores", ascending=False)


def place_for(town: str, scheme: dict[str, Any]) -> str:
    """Where a scheme is for someone in `town`: "in" it, somewhere else but "serves" it, "anywhere", "elsewhere", or only
    "for others", who live in another area.

    A place in another town is elsewhere even when it takes people from all of Singapore, because they would have to
    travel there (#405). Help they apply for or call, or that comes to them, is anywhere, because its planning area is
    only the office. The fields are free text or lists, in any case. One in five listings has an address and no planning
    area: that place is in the town if its address says so, and otherwise in one of the many others.
    """
    located, served = (
        [area for area in _as_list(value) if area.strip().lower() not in NO_PLACE]
        for value in (scheme.get("planning_area"), scheme.get("service_area"))
    )
    # Several areas in one text, such as "Hougang, Sengkang", are where it helps people and not where an office is.
    served = served or [area for area in located if "," in area]
    located = located or [address for address in _as_list(scheme.get("address")) if re.search(r"\d", address)]
    # "Serangoon Road" is a road that runs through other towns.
    names_town = re.compile(rf"\b{re.escape(town)}\b(?!\s+r(oa)?d\b)", re.IGNORECASE).search
    if any(map(names_town, located)):
        return "in"
    if any(map(names_town, served)):
        return "serves"
    open_to_all = (
        not served or any(map(SERVES_EVERYWHERE.search, served)) or "no service boundaries" in " ".join(served).lower()
    )
    if not open_to_all:
        return "for others"
    gives = [item.lower() for item in _as_list(scheme.get("what_it_gives"))]
    applied_for = any(item.startswith(APPLIED_FOR) for item in gives) or (
        "employment assistance" in gives and any(map(APPLY_ONLINE.search, _as_list(scheme.get("how_to_apply"))))
    )
    words = (text for field in ("scheme", "summary") for text in _as_list(scheme.get(field)))
    no_trip = not located or applied_for or takes_calls(scheme) or any(map(COMES_TO_YOU.search, words))
    return "anywhere" if no_trip else "elsewhere"


def town_adjustment(place: str, similarity: float = 1.0) -> float:
    """What to add to a scheme's score, by its `place_for` the person's town and how well it matches the search."""
    if place == "anywhere" and similarity < WEAK_MATCH:
        place = "elsewhere"
    return {
        "in": TOWN_BOOST,
        "serves": TOWN_BOOST,
        "elsewhere": -OTHER_TOWN_DROP,
        "for others": -FOR_OTHERS_DROP,
    }.get(place, 0.0)


def takes_calls(scheme: dict[str, Any]) -> bool:
    """Whether a scheme is a phone line, going by its own words.

    The tag also covers services that only take texts, and the phone field can hold a WhatsApp number. Only the start of
    `how_to_apply` counts, because later steps often name someone else's emergency line.
    """
    if "Helpline services" not in _as_list(scheme.get("what_it_gives")):
        return False
    name, summary, how_to_apply = (
        " ".join(_as_list(scheme.get(field))) for field in ("scheme", "summary", "how_to_apply")
    )
    return any(map(PHONE_LINE.search, (name, summary, how_to_apply[:120])))


def compute_vec_scores(ids: list[str], distances: list[float]) -> pd.DataFrame:
    """Convert real cosine distances into a normalized 0-1 relevance score.

    Firestore returns a cosine distance per match where 0 means identical and
    larger means less similar. We turn that into a relevance score where a
    closer match scores higher, so a relevance threshold can be applied
    downstream. Returns a DataFrame with columns `scheme_id` and
    `vec_similarity_score`.
    """
    if not ids:
        return pd.DataFrame(columns=["scheme_id", "vec_similarity_score"])

    # Smaller distance = better match = higher relevance.
    relevance = [-d for d in distances]

    # Normalize to 0-1 across this result set (best match -> 1).
    if len(relevance) > 1 and max(relevance) > min(relevance):
        lo, hi = min(relevance), max(relevance)
        relevance = [(r - lo) / (hi - lo) for r in relevance]
    else:
        relevance = [1.0 for _ in relevance]

    return pd.DataFrame(zip(ids, relevance), columns=["scheme_id", "vec_similarity_score"])


# A scheme's tags, by how much sharing one says about two schemes: the need
# most, then the kind of help, then who it is for.
TAG_WEIGHTS = {"scheme_type": 3.0, "what_it_gives": 2.0, "who_is_it_for": 1.5}
# Words that say little about what a scheme does: glue words, and ones many
# unlike schemes share. A dialysis subsidy is not a rent subsidy.
COMMON_KEYWORDS = frozenset(
    "a and at by for from in of on or the to with "
    "programme programmes scheme schemes service services singapore support "
    "aid allowance assistance cash centre community daily financial free fund funding funds "
    "general grant grants group groups hardship help income individuals low need needs needy "
    "payment people person persons provide provides public reimbursement social subsidies "
    "subsidised subsidy urgent".split()
)


def _keywords(scheme: dict) -> set[str]:
    # Some schemes have no keywords. Their name stands in.
    text = scheme.get("search_booster") or scheme.get("scheme") or ""
    return set(re.findall(r"[a-z0-9]+", text.lower())) - COMMON_KEYWORDS


def _tags(scheme: dict) -> dict[tuple[str, str], float]:
    return {(field, tag): weight for field, weight in TAG_WEIGHTS.items() for tag in scheme.get(field) or []}


def similar_match(meaning: float, scheme: dict, other: dict) -> float:
    """
    How well one scheme stands in for another, from 0 (unrelated) to 1 (the same).

    Half is closeness in meaning, a quarter the share of this scheme's keywords the
    other has, and a quarter how far their tags overlap. No one of them is enough:
    broad tags match a dialysis scheme with a cancer fund, and meaning alone matches
    any two bursaries. The weights come from 1,015 real pairs rated blind by AI reviewers.
    """
    wanted = _keywords(scheme)
    keywords = len(wanted & _keywords(other)) / len(wanted) if wanted else 0.0

    own, theirs = _tags(scheme), _tags(other)
    sizes = math.sqrt(sum(w * w for w in own.values()) * sum(w * w for w in theirs.values()))
    tags = sum(weight * theirs[tag] for tag, weight in own.items() if tag in theirs) / sizes if sizes else 0.0

    return 0.5 * meaning + 0.25 * keywords + 0.25 * tags
