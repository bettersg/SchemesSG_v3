import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import partial
from itertools import zip_longest
from time import perf_counter
from typing import Any
from uuid import uuid1

import pandas as pd
from integrations import FirebaseManager
from loguru import logger
from utils.latency import log_elapsed

from .retriever import MIXED_CEILING, SAFETY_CEILING, SearchModel
from .types import PredictParams


os.environ["KMP_DUPLICATE_LIB_OK"] = "True"
# LLM_SEARCH_RESULT_KEYS = ["scheme_type", "scheme_id", "agency", "image", "scheme_name", "summary", "description"]


class QueryHandler:
    """Core handler that delegates search to `SearchModel` (in retriever.py) and
    persists the agent's queries.
    """

    def __init__(self, firebase_manager: FirebaseManager):
        self.search_model = SearchModel(firebase_manager)
        self.__class__.firebase_manager = firebase_manager

    def _sanitize_for_firestore(self, data):
        """
        Sanitize data for Firestore by removing NaN/NaT values.
        """
        if isinstance(data, dict):
            return {k: self._sanitize_for_firestore(v) for k, v in data.items()}
        elif isinstance(data, list):
            return [self._sanitize_for_firestore(item) for item in data]
        elif isinstance(data, float) and pd.isna(data):
            return None
        elif pd.isna(data):
            return None
        elif isinstance(data, datetime):
            return int(data.timestamp())
        return data

    def save_llm_query(self, query: str, session_id: str, schemes_response: list[dict[str, str | int]]) -> None:
        """Save user query to firestore"""

        sanitized_response = self._sanitize_for_firestore(schemes_response)

        user_query = {
            "query_text": query,
            "query_timestamp": datetime.now(tz=timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT"),
            "schemes_response": sanitized_response,
            "session_id": session_id,
        }

        try:
            # Add to the 'llmQuery' collection in firestore; the id is returned to the agent
            update_time, doc_ref = self.__class__.firebase_manager.firestore_client.collection("llmQuery").add(
                user_query
            )
            logger.info(f"Successfully saved session {session_id} to Firestore")
            return doc_ref.id
        except Exception as e:
            logger.exception(f"Failed to save session {session_id} to Firestore", e)
            raise e

    def predict_for_agent(self, params: PredictParams) -> dict[str, Any]:
        """Method to be called by agent for search tool.

        Runs the queries side by side and takes the best of each in turn, so
        every need has a scheme near the top.

        Returns up to the user's requested count of relevant schemes (the
        relevance floor always wins, so we never pad below it), and flags a
        shortfall when fewer relevant schemes exist than the user asked for so
        the agent can explain the gap.
        """

        search = partial(
            self.search_model.aggregate_and_rank_results,
            threshold=params.similarity_threshold,
            requested_target=params.requested_target,
            trace_id=params.session_id,
            exclude_scheme_id=params.exclude_scheme_id,
            town=params.town,
            by_phone=params.by_phone,
            whole_town=params.whole_town,
        )
        with ThreadPoolExecutor(len(params.queries)) as pool:
            rankings = [ranked.to_dict(orient="records") for ranked in pool.map(search, params.queries)]

        mixed: dict[str, dict[str, Any]] = {}
        for turn in zip_longest(*rankings):
            for scheme in filter(None, turn):
                mixed.setdefault(scheme["scheme_id"], scheme)
        ceiling = MIXED_CEILING if len(params.queries) > 1 else SAFETY_CEILING
        results_dict = list(mixed.values())[: params.requested_target][:ceiling]

        session_id = params.session_id if params.session_id else str(uuid1())

        started_at = perf_counter()
        doc_id = self.save_llm_query(params.query_text, session_id, results_dict)
        log_elapsed(logger, session_id, "query_persistence", started_at, result_count=len(results_dict))

        shortfall = params.requested_target is not None and len(results_dict) < params.requested_target

        results_json = {
            "session_id": session_id,
            "docID": doc_id,
            "data": results_dict,
            "requested_target": params.requested_target,
            "shortfall": shortfall,
            "mh": 0.7,
        }

        return results_json
