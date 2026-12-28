import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest


pytestmark = pytest.mark.unit

spec = importlib.util.spec_from_file_location(
    "retest_2025_feedback",
    Path(__file__).resolve().parents[2] / "scripts" / "retest_2025_feedback.py",
)
retest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(retest)


def test_uses_final_card_order_and_combines_streamed_answer():
    earlier = [{"scheme_id": "earlier"}]
    shown = [{"scheme_id": str(rank)} for rank in range(1, 8)]
    result = retest.capture_stream(
        [
            {"type": "schemes_update", "data": {"schemes": earlier}},
            {"type": "text", "data": {"text": "Start "}},
            {"type": "schemes_update", "data": {"schemes": shown}},
            {"type": "text", "data": {"text": "here."}},
            {"type": "done", "data": {}},
        ]
    )

    assert result["answer"] == "Start here."
    assert [card["scheme_id"] for card in result["top_five"]] == ["1", "2", "3", "4", "5"]
    assert result["error"] is None


def test_errors_fail_and_judge_outages_are_distinguishable():
    def unavailable(_row):
        raise TimeoutError("judge timed out")

    assert retest.score_case({"error": "turn timed out"}, unavailable)["status"] == "fail"
    assert retest.score_case({}, unavailable)["status"] == "judge_error"
    assert retest.capture_stream([{"type": "done", "data": {}}])["error"]


def test_missing_card_fields_use_the_public_stream_serialization():
    card = {"scheme_id": "unknown", "agency": float("nan"), "llm_description": float("nan"), "description": "Support"}
    result = retest.capture_stream(
        [
            {"type": "text", "data": {"text": "Call Police at 999."}},
            {"type": "schemes_update", "data": {"schemes": [card]}},
            {"type": "done", "data": {}},
        ]
    )
    assert result["top_five"] == [{"scheme_id": "unknown", "agency": None, "description": "Support"}]
    assert result["police_before_cards"] is True
    assert retest.check_known_failure(result | {"mandarin_top_three": True})


@pytest.mark.parametrize("number", ["1800-3535-800", "1800 353 5800"])
def test_mandarin_number_check_accepts_equivalent_phone_formatting(number):
    row = {"mandarin_number": True, "answer": f"请拨打 {number}。"}
    result = retest.score_case(row, lambda _row: SimpleNamespace(value="pass", reason="Correct number"))

    assert result["status"] == "pass"
    assert retest.check_known_failure(row | {"answer": "Call 1800 353 5801."})


def test_case_requires_every_variant_and_checks_query_specific_cards():
    shared_cards = [{"scheme_id": "a"}, {"scheme_id": "b"}]
    rows = [
        {"id": "7-respite", "status": "pass", "top_five": shared_cards},
        {"id": "7-training", "status": "pass", "top_five": shared_cards[::-1]},
        {"id": "9-school-costs", "status": "pass"},
        {"id": "9-school-bills", "status": "fail"},
        {"id": "9-school-expenses", "status": "pass"},
    ]

    assert retest.summarize_cases(rows) == {"7": "fail", "9": "fail"}
