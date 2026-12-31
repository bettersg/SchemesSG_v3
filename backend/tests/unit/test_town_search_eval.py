"""The town search eval: how it marks the first five schemes, and that its questions can be marked."""

import importlib.util
import json
from pathlib import Path

import pytest
from new_scheme.onemap import PLANNING_AREAS


pytestmark = pytest.mark.unit

spec = importlib.util.spec_from_file_location(
    "run_town_search_eval", Path(__file__).resolve().parents[2] / "scripts" / "run_town_search_eval.py"
)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

ANSWERS = {
    "grant": {"fit": 2, "reach": "everyone", "towns": []},
    "centre": {"fit": 2, "reach": "local", "towns": ["BEDOK"]},
    "clinic": {"fit": 1, "reach": "travel", "towns": ["BEDOK", "YISHUN"]},
    "vague": {"fit": 2, "reach": "unknown", "towns": []},
}


@pytest.mark.parametrize(
    ("card", "town", "expected"),
    [
        ("grant", "YISHUN", "right"),
        ("centre", "BEDOK", "right"),
        ("centre", "YISHUN", "elsewhere"),
        ("centre", None, "right"),
        ("clinic", "YISHUN", "partly"),
        ("clinic", "TUAS", "elsewhere"),
        ("vague", "BEDOK", "partly"),
        ("vague", None, "right"),
        ("something else", "BEDOK", "wrong need"),
    ],
)
def test_a_scheme_is_marked_by_what_it_is_worth_to_someone_in_that_town(card, town, expected):
    assert runner.mark(card, ANSWERS, town) == expected


def test_the_summary_counts_questions_and_averages_the_first_five():
    rows = [
        ({"town": "BEDOK"}, ANSWERS, ["grant", "centre", "clinic", "x", "y"]),
        ({"town": "TUAS"}, ANSWERS, ["centre", "clinic", "x", "y", "z"]),
    ]

    assert runner.summarize(rows) == {
        "questions": 2,
        "a right scheme in the first five": 1,
        "a right scheme nearby, where one exists": "1 of 1",
        "a right scheme open to everyone, where one exists": "1 of 2",
        "a scheme too far away in the first five": 1,
        "average five": {"right": 1.0, "partly": 0.5, "elsewhere": 1.0, "wrong need": 2.5},
    }


def test_every_question_can_be_marked():
    cases, answers = (json.loads(path.read_text()) for path in (runner.CASES, runner.ANSWERS))

    assert len({case["id"] for case in cases}) == len(cases)
    assert {case["town"] for case in cases} - {None} <= PLANNING_AREAS
    assert {case["need"] for case in cases} - {None} == set(answers)
    for schemes in answers.values():
        for scheme in schemes.values():
            assert scheme["fit"] in (1, 2) and scheme["reach"] in ("everyone", "travel", "local", "unknown")
            assert set(scheme["towns"]) <= PLANNING_AREAS
