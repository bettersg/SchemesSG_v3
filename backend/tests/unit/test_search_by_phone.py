"""Unit tests for putting services that take calls first when someone wants to call.

Behaviour under test: asking to call moves phone lines up after the relevance cut-off, so it never changes which
schemes come back. Nothing moves without it, or when no phone line is about the topic. The vector search and BM25 ranking are stubbed.
"""

import pandas as pd
import pytest
from agent.tools.search import search_schemes_tool
from search.handler import QueryHandler
from search.retriever import SAFETY_CEILING, SearchModel


HELPLINE = ["Counselling", "Helpline services"]
SCHEMES = pd.DataFrame(
    [
        ("whatsapp", 0.90, HELPLINE, "A confidential WhatsApp helpline.", "Send a WhatsApp message to 8000 0000."),
        ("centre", 0.85, ["Counselling"], "Counselling at a family centre.", "Call the hotline of a centre near you."),
        ("line", 0.82, HELPLINE, "Emotional support.", "Call the 24-hour hotline at 1800 000 0000."),
        ("irrelevant", 0.55, HELPLINE, "A helpline for pet owners.", "Call the helpline."),
    ],
    columns=["scheme_id", "combined_scores", "what_it_gives", "summary", "how_to_apply"],
)
TODAY = ["whatsapp", "centre", "line"]
LINES_FIRST = ["line", "whatsapp", "centre"]


@pytest.fixture
def model(mocker):
    mocker.patch.object(SearchModel, "_instance", None)
    mocker.patch.object(SearchModel, "initialised", True)
    model = SearchModel(mocker.MagicMock())
    mocker.patch.object(model, "search", return_value=SCHEMES)
    mocker.patch.object(model, "rank", side_effect=lambda _query, results: results)
    return model


def test_without_a_request_to_call_the_order_and_scores_are_as_before(model):
    results = model.aggregate_and_rank_results("emotional support")

    pd.testing.assert_frame_equal(results, SCHEMES.head(3))


def test_a_request_to_call_reorders_the_same_schemes(model):
    results = model.aggregate_and_rank_results("telephone helplines", by_phone=True)

    assert results["scheme_id"].tolist() == LINES_FIRST
    assert results["combined_scores"].tolist() == pytest.approx([1.02, 0.9, 0.85])


@pytest.mark.parametrize(("best_match", "expected"), [(0.78, TODAY), (0.79, LINES_FIRST)])
def test_phone_lines_move_up_only_when_one_is_about_the_topic(model, best_match, expected):
    """Otherwise a hotline about debt, which has none, would bring up lines for other problems."""
    model.search.return_value = SCHEMES.assign(combined_scores=[0.90, 0.85, best_match, 0.55])

    results = model.aggregate_and_rank_results("hotline about debt", by_phone=True)

    assert results["scheme_id"].tolist() == expected


def test_a_requested_count_is_taken_after_phone_lines_move_up(model):
    results = model.aggregate_and_rank_results("telephone helplines", requested_target=1, by_phone=True)

    assert results["scheme_id"].tolist() == ["line"]


def test_a_phone_line_from_beyond_the_ceiling_stays_out(model):
    others = [(f"s{n}", 0.9, ["Counselling"], "", "") for n in range(SAFETY_CEILING)]
    late = ("late", 0.89, HELPLINE, "A helpline.", "")
    model.search.return_value = pd.DataFrame([*others, late], columns=SCHEMES.columns)

    results = model.aggregate_and_rank_results("telephone helplines", by_phone=True)

    assert len(results) == SAFETY_CEILING and "late" not in set(results["scheme_id"])


@pytest.mark.parametrize("office", ["BEDOK", "SENGKANG", "No Location"])
def test_a_phone_line_moves_up_wherever_its_office_is(model, office):
    model.search.return_value = SCHEMES.assign(planning_area=["BEDOK", "SENGKANG", office, "BEDOK"])

    results = model.aggregate_and_rank_results("telephone helplines", town="SENGKANG", by_phone=True)

    assert dict(zip(results["scheme_id"], results["combined_scores"])) == pytest.approx(
        {"line": 1.02, "centre": 0.95, "whatsapp": 0.7}
    )


@pytest.mark.parametrize(
    ("scheme", "moves"),
    [
        ({"scheme": "Counselling Hotline (Mandarin)"}, True),
        ({"summary": "Two helplines for carers."}, True),
        ({"how_to_apply": "Reach out via the 24-hour hotline, WhatsApp or email."}, True),
        ({"scheme": "Youth Text Helpline"}, False),
        ({"summary": "A WhatsApp helpline."}, False),
        ({"summary": "A WhatsApp helpline.", "how_to_apply": "Or call the hotline at 1800 000 0000."}, True),
        ({"how_to_apply": "Fill in the form. " * 10 + "In danger, call the police hotline."}, False),
        ({"summary": "Help for carers.", "how_to_apply": "Call the office to book."}, False),
        ({"summary": "A helpline.", "what_it_gives": ["Counselling"]}, False),
        ({"summary": "A helpline.", "what_it_gives": float("nan")}, False),  # what pandas makes of a missing field
        ({"scheme": float("nan"), "summary": None, "how_to_apply": float("nan")}, False),
    ],
)
def test_what_a_listing_says_decides_whether_it_takes_calls(model, scheme, moves):
    model.search.return_value = pd.DataFrame(
        [{"scheme_id": "s", "combined_scores": 0.8, "what_it_gives": HELPLINE} | scheme]
    )

    results = model.aggregate_and_rank_results("telephone helplines", by_phone=True)

    assert results["combined_scores"].tolist() == pytest.approx([1.0 if moves else 0.8])


@pytest.mark.parametrize(("asked", "expected"), [({"call_about": "feelings"}, LINES_FIRST), ({}, TODAY)])
def test_the_agents_request_to_call_reaches_the_search(model, mocker, asked, expected):
    mocker.patch("agent.tools.search.FirebaseManager")
    mocker.patch.object(QueryHandler, "save_llm_query", return_value="doc-1")

    results = search_schemes_tool.invoke({"queries": ["telephone helplines"], **asked})

    assert [scheme["scheme_id"] for scheme in results["data"]] == expected


@pytest.mark.parametrize(
    ("asked", "searched"),
    [
        ({"call_about": "feelings"}, {"helpline for stress", "helpline for carers"}),
        ({}, {"helpline for stress", "helpline for carers", "Family Service Centre"}),
    ],
)
def test_a_family_service_centre_is_not_added_to_a_request_to_call(model, mocker, asked, searched):
    mocker.patch("agent.tools.search.FirebaseManager")
    mocker.patch.object(QueryHandler, "save_llm_query", return_value="doc-1")

    search_schemes_tool.invoke({"queries": ["helpline for stress", "helpline for carers"], **asked})

    assert {call.args[0] for call in model.search.call_args_list} == searched
