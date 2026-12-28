"""Replay benchmark queries through current search with synthetic index data."""

from types import SimpleNamespace

import pytest
from search.retriever import SearchModel

from scripts.benchmark_queries import QUERIES
from tests.fakes import FakeDocumentSnapshot


pytestmark = pytest.mark.eval


@pytest.mark.parametrize(
    ("query_id", "direct_match", "related_match", "off_topic"),
    [
        pytest.param(
            "s01",
            "single parent financial assistance",
            "household expenses relief",
            "parent networking",
            id="single-parent-financial-assistance",
        ),
        pytest.param(
            "s02",
            "healthcare subsidies for seniors",
            "older adult clinic fees",
            "seniors recreational tours",
            id="senior-healthcare-subsidies",
        ),
    ],
)
def test_search_ranks_relevant_schemes_and_excludes_retired_and_off_topic_results(
    query_id, direct_match, related_match, off_topic, mocker, monkeypatch
):
    query = next(row["query"] for row in QUERIES if row["id"] == query_id)
    schemes = {
        "retired": {"scheme": "Former subsidy", "search_booster": direct_match, "status": "retired"},
        "related": {"scheme": "Related support", "search_booster": related_match},
        "direct": {"scheme": "Direct support", "search_booster": direct_match},
        "decoy": {"scheme": "Off-topic item", "search_booster": off_topic},
    }
    distances = {"retired": 0.01, "related": 0.1, "direct": 0.17, "decoy": 0.9}
    index = mocker.Mock()
    query_results = index.select.return_value.find_nearest.return_value
    query_results.get.return_value = [
        FakeDocumentSnapshot(doc_id, {"vector_distance": distance})
        for doc_id, distance in distances.items()
    ]
    scheme_collection = mocker.Mock()
    scheme_collection.document.side_effect = lambda doc_id: doc_id
    database = mocker.Mock()
    database.collection.side_effect = {
        "schemes_embeddings": index,
        "schemes": scheme_collection,
    }.__getitem__
    database.get_all.side_effect = lambda refs: [FakeDocumentSnapshot(doc_id, schemes[doc_id]) for doc_id in refs]
    embeddings = mocker.Mock()
    embeddings.embed_query.return_value = [0.0, 1.0, 0.0]
    monkeypatch.setattr(SearchModel, "embeddings", embeddings)
    monkeypatch.setattr(SearchModel, "db", database)
    monkeypatch.setattr(SearchModel, "firebase_manager", SimpleNamespace(firestore_client=database))

    model = object.__new__(SearchModel)
    result = model.aggregate_and_rank_results(query)

    assert result["scheme_id"].tolist() == ["direct", "related"]
    embeddings.embed_query.assert_called_once_with(query)
