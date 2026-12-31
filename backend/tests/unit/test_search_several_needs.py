"""Unit tests for a message with several needs: a query for each, one mixed list of schemes.

Behaviour under test: the best match for each need comes before the second best of any, and a Family
Service Centre is among them. The vector search and its scores are stubbed, and Firestore is a fake.
"""

from threading import Barrier

import pandas as pd
import pytest
from agent.tools.search import search_schemes_tool
from pydantic import ValidationError
from search.handler import QueryHandler
from search.retriever import MIXED_CEILING, SAFETY_CEILING, SearchModel
from search.types import PredictParams


@pytest.fixture
def found(mocker):
    """The schemes each query finds, best first."""
    found = {"Family Service Centre": ["centre"]}
    mocker.patch.object(SearchModel, "_instance", None)
    mocker.patch.object(SearchModel, "initialised", True)
    mocker.patch.object(
        SearchModel,
        "search",
        side_effect=lambda query, **_: pd.DataFrame({"scheme_id": found[query], "combined_scores": 0.9}),
    )
    mocker.patch.object(SearchModel, "rank", side_effect=lambda _query, results: results)
    return found


@pytest.fixture
def handler(found, fake_firebase_manager):
    return QueryHandler(fake_firebase_manager)


@pytest.fixture
def events(found, fake_firebase_manager, mocker):
    """What the agent's tool streams to the chat."""
    events = []
    mocker.patch("agent.tools.search.FirebaseManager", return_value=fake_firebase_manager)
    mocker.patch("agent.tools.search.get_stream_writer", return_value=events.append)
    return events


def _ids(results):
    return [scheme["scheme_id"] for scheme in results["data"]]


@pytest.mark.parametrize(
    ("rent", "school", "mixed"),
    [
        (["a1", "a2"], ["b1", "b2"], ["a1", "b1", "a2", "b2"]),
        (["a1", "both", "a2"], ["both", "b1"], ["a1", "both", "b1", "a2"]),
        (["a1"], ["b1", "b2", "b3"], ["a1", "b1", "b2", "b3"]),
        ([], ["b1", "b2"], ["b1", "b2"]),
    ],
)
def test_the_best_of_each_need_come_in_turn_without_repeats(handler, found, rent, school, mixed):
    found.update(rent=rent, school=school)

    assert _ids(handler.predict_for_agent(PredictParams(queries=["rent", "school"]))) == mixed


def test_the_searches_run_side_by_side(handler, found, mocker):
    found.update(rent=["a1"], school=["b1"])
    both_running = Barrier(2, timeout=5)

    def rank(_query, results):
        both_running.wait()
        return results

    mocker.patch.object(SearchModel, "rank", side_effect=rank)

    assert _ids(handler.predict_for_agent(PredictParams(queries=["rent", "school"]))) == ["a1", "b1"]


@pytest.mark.parametrize(
    ("school", "requested", "expected", "shortfall"),
    [
        (["b1", "b2", "b3"], 3, ["a1", "b1", "a2"], False),
        (["b1", "b2", "b3"], 7, ["a1", "b1", "a2", "b2", "a3", "b3"], True),
        (["a1", "a2", "a3"], 4, ["a1", "a2", "a3"], True),  # six found, but only three schemes
    ],
)
def test_a_requested_number_is_for_the_mixed_list(handler, found, school, requested, expected, shortfall):
    found.update(rent=["a1", "a2", "a3"], school=school)

    results = handler.predict_for_agent(PredictParams(queries=["rent", "school"], requested_target=requested))

    assert _ids(results) == expected
    assert results["shortfall"] is shortfall


def test_no_need_offers_the_scheme_the_visitor_came_from(handler, found):
    found.update(rent=["opened", "a1"], school=["b1", "opened"])

    results = handler.predict_for_agent(PredictParams(queries=["rent", "school"], exclude_scheme_id="opened"))

    assert _ids(results) == ["a1", "b1"]


@pytest.mark.parametrize("requested", [None, 250])
def test_a_mixed_list_stays_small_enough_to_save(handler, found, requested):
    found.update(rent=[f"a{n}" for n in range(150)], school=[f"b{n}" for n in range(150)])

    results = handler.predict_for_agent(PredictParams(queries=["rent", "school"], requested_target=requested))

    assert len(results["data"]) == MIXED_CEILING


def test_one_need_gets_the_ranking_as_it_is_and_no_centre(events, found, fake_firestore):
    found["household expenses"] = [f"s{n}" for n in range(SAFETY_CEILING + 10)]

    search_schemes_tool.invoke({"queries": ["household expenses"]})

    [saved] = fake_firestore.list_documents("llmQuery").values()
    assert saved["query_text"] == "household expenses"
    assert [scheme["scheme_id"] for scheme in saved["schemes_response"]] == [f"s{n}" for n in range(SAFETY_CEILING)]


@pytest.mark.parametrize(
    ("queries", "searched"),
    [
        (["rent", "school"], "rent, school, Family Service Centre"),
        (["rent", "FAMILY service centre in Bedok"], "rent, FAMILY service centre in Bedok"),
    ],
)
def test_several_needs_add_a_centre_unless_one_is_asked_for(events, found, fake_firestore, queries, searched):
    found.update({query: ["a1"] for query in queries})

    search_schemes_tool.invoke({"queries": queries})

    [saved] = fake_firestore.list_documents("llmQuery").values()
    assert saved["query_text"] == searched


def test_four_needs_leave_the_centre_in_the_top_five(events, found):
    needs = ["rent", "school", "work", "stress"]
    found.update({need: [f"{need} 1", f"{need} 2"] for need in needs})

    results = search_schemes_tool.invoke({"queries": needs})

    assert _ids(results)[:6] == ["rent 1", "school 1", "work 1", "stress 1", "centre", "rent 2"]


def test_several_needs_send_the_chat_one_step_and_one_set_of_cards(events, found):
    found.update(rent=["a1"], school=["b1"])

    search_schemes_tool.invoke({"queries": ["rent", "school"]})

    start, end, cards = events
    searched = "rent, school, Family Service Centre"
    assert (start["data"]["code"], start["data"]["params"]) == ("search.start", {"query": searched})
    assert (end["data"]["code"], end["data"]["params"]) == ("search.end", {"count": 3, "query": searched})
    assert cards["type"] == "schemes_update" and _ids({"data": cards["data"]["schemes"]}) == ["a1", "b1", "centre"]


@pytest.mark.parametrize("queries", [[], ["1", "2", "3", "4", "5"]])
def test_no_needs_or_more_than_four_are_refused(queries):
    with pytest.raises(ValidationError):
        search_schemes_tool.invoke({"queries": queries})
