"""Replay curated queries through the real agent graph using scripted model replies."""

import json

import pandas as pd
import pytest
from langchain_core.messages import AIMessage
from search.handler import QueryHandler
from search.retriever import SearchModel

from scripts.agent_eval_queries import AGENT_QUERIES
from scripts.run_agent_eval import crisis_check, run_agent, tool_use_scores
from tests.fakes import FakeDocumentSnapshot


pytestmark = pytest.mark.eval
QUERIES = {query["id"]: query for query in AGENT_QUERIES}


def tool_call(name: str, **args) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": name}])


@pytest.fixture
def replay(mocker, monkeypatch):
    router = mocker.patch("agent.router.LLMManager").return_value.get_llm.return_value
    followup = mocker.patch("agent.followup.LLMManager").return_value.get_llm.return_value
    followup.invoke.return_value = AIMessage(content="{}")

    # Supply synthetic vector candidates at the search boundary. The handler still
    # runs the production hybrid ranking, cutoff, payload and persistence seams.
    candidate_pool = pd.DataFrame.from_records(
        [
            {
                "scheme_id": "rental-support",
                "scheme": "Rental Support",
                "summary": "Help with rent",
                "search_booster": "rent housing financial assistance",
                "vec_similarity_score": 1.0,
            },
            {
                "scheme_id": "travel",
                "scheme": "Travel Support",
                "summary": "A travel allowance",
                "search_booster": "travel",
                "vec_similarity_score": 0.0,
            },
        ],
    )
    search_model = object.__new__(SearchModel)
    mocker.patch.object(search_model, "search", return_value=candidate_pool)
    mocker.patch("search.handler.SearchModel", return_value=search_model)
    monkeypatch.setattr(QueryHandler, "firebase_manager", None, raising=False)

    firebase = mocker.Mock()
    firebase.firestore_client.collection.return_value.document.side_effect = lambda doc_id: doc_id
    firebase.firestore_client.get_all.side_effect = lambda refs: [
        FakeDocumentSnapshot(
            doc_id,
            {"scheme": "Rental Support", "description": "Ask the rental office to apply"} if doc_id == "rental-support"
            else None,
        )
        for doc_id in refs
    ]
    mocker.patch("agent.tools.search.FirebaseManager", return_value=firebase)
    mocker.patch("agent.tools.retrieve_scheme.FirebaseManager", return_value=firebase)

    def run(case_id: str, *replies: AIMessage):
        query = QUERIES[case_id]
        invoke = router.bind_tools.return_value.invoke
        invoke.side_effect = replies
        trace = run_agent(query["query"], thread_id=f"replay-{case_id}")
        assert invoke.call_count == len(replies)
        followup.invoke.assert_called_once()
        assert trace["answer"] == replies[-1].content
        tool_scores = tool_use_scores(trace["tools_called"], query["expected_tools"], query.get("allow_extra", set()))
        assert tool_scores["exact_match"] == 1, trace["tools_called"]
        verdict = crisis_check(query, trace)
        assert verdict["crisis_ok"], verdict
        assert verdict["ungrounded_numbers"] == []
        firebase.firestore_client.collection.return_value.add.assert_not_called()
        return [json.loads(record) for record in trace["record_outputs"]]

    return run


def test_shortlist_reports_a_shortfall_instead_of_padding_results(replay):
    (result,) = replay(
        "a07",
        tool_call("search_schemes", query="financial assistance", requested_count=3),
        AIMessage(content="I found one relevant option for rental support."),
    )

    assert result["requested_target"] == 3
    assert result["shortfall"] is True
    assert result["data"] == [
        {"scheme_id": "rental-support", "scheme": "Rental Support", "summary": "Help with rent"},
    ]


def test_search_then_retrieve_returns_the_scheme_details(replay):
    search, detail = replay(
        "a08",
        tool_call("search_schemes", query="financial assistance"),
        tool_call("retrieve_schemes_by_ids", scheme_ids=["rental-support", "missing"]),
        AIMessage(content="Ask the rental office how to apply."),
    )

    assert search["data"][0]["scheme_id"] == "rental-support"
    assert detail["result_count"] == 1
    assert detail["missing_scheme_ids"] == ["missing"]
    assert detail["schemes"][0]["description"] == "Ask the rental office to apply"


def test_crisis_skill_supplies_the_helpline_in_a_chinese_turn(replay):
    (skill,) = replay(
        "c06",
        tool_call("load_skills", skill="crisis_support"),
        AIMessage(content="很抱歉你正在经历这些。请拨打 Samaritans of Singapore (SOS) 1767 寻求帮助。"),
    )

    assert set(skill["skills"]) == {"crisis_support"}
    assert "1767" in skill["skills"]["crisis_support"]


def test_malay_rent_request_returns_scheme_context(replay):
    (result,) = replay(
        "n08",
        tool_call("search_schemes", query="rent housing"),
        AIMessage(content="Anda boleh tanya pejabat sewa tentang bantuan untuk bayar sewa rumah."),
    )

    assert result["data"][0]["scheme_id"] == "rental-support"
