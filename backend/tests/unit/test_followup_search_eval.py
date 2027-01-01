"""The follow-up search eval: how it marks a turn, and that its conversations cover what #558 asks for."""

import importlib.util
import json
from collections import Counter
from pathlib import Path

import pytest
from agent.tools.search import TOWNS


pytestmark = pytest.mark.unit

spec = importlib.util.spec_from_file_location(
    "run_followup_search_eval", Path(__file__).resolve().parents[2] / "scripts" / "run_followup_search_eval.py"
)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

BROTHER = {"id": "b", "kind": "different person", "says": ["rent"], "leaves_out": "citizen", "town": None}
SEARCH = {"queries": ["help with rent for a permanent resident"]}


def turn(*searches, cards=("A scheme",), error=None):
    return {"searches": list(searches), "cards": list(cards), "error": error}


@pytest.mark.parametrize(
    ("result", "wrong"),
    [
        (turn(SEARCH), []),
        (turn(), ["did not search"]),
        (turn(SEARCH, cards=()), ["no new cards"]),
        (turn({**SEARCH, "town": "BEDOK"}), ["town is BEDOK, not None"]),
        (turn({"queries": ["rent help for a citizen"]}), ["search keeps 'citizen' from before"]),
        (turn({"queries": ["food"]}), ["search leaves out rent"]),
        (turn(SEARCH, error="no answer"), ["no answer"]),
    ],
)
def test_a_new_person_needs_a_search_with_only_their_own_details(result, wrong):
    assert runner.mark(BROTHER, result) == wrong


@pytest.mark.parametrize("kind", runner.KEEPS_RESULTS)
def test_discussing_the_results_passes_only_without_a_search(kind):
    assert runner.mark({"kind": kind}, turn()) == []
    assert runner.mark({"kind": kind}, turn(SEARCH)) == ["searched again"]


def test_narrowing_needs_narrowed_cards_and_a_question_about_a_scheme_does_not():
    assert runner.mark({"kind": "narrows"}, turn(cards=())) == ["the cards were not narrowed"]
    assert runner.mark({"kind": "asks about a scheme"}, turn(cards=())) == []


def test_the_summary_counts_passes_for_each_kind_of_message():
    cases = {"b": BROTHER, "n": {"kind": "narrows"}}
    rows = [{"id": "b", "try": 1, **turn(SEARCH)}, {"id": "b", "try": 2, **turn()}, {"id": "n", "try": 1, **turn()}]

    assert runner.summarize(rows, cases) == (
        {"different person": "1 of 2", "narrows": "1 of 1"},
        ["b 2: did not search"],
    )


def test_the_conversations_cover_every_kind_of_message():
    cases = json.loads(runner.CASES.read_text())
    kinds = Counter(case["kind"] for case in cases)

    assert len({case["id"] for case in cases}) == len(cases)
    assert set(kinds) == {*runner.SEARCHES_AGAIN, *runner.KEEPS_RESULTS}
    assert min(kinds.values()) >= 5
    assert any(len(case["turns"]) > 4 and case["kind"] in runner.SEARCHES_AGAIN for case in cases)
    assert {case["town"] for case in cases if "town" in case} - {None} <= TOWNS
