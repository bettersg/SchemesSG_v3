import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


pytestmark = pytest.mark.unit

spec = importlib.util.spec_from_file_location(
    "run_search_chat_eval",
    Path(__file__).resolve().parents[2] / "scripts" / "run_search_chat_eval.py",
)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def test_uses_final_card_order_and_combines_streamed_answer():
    earlier = [{"scheme_id": "earlier"}]
    shown = [{"scheme_id": str(rank)} for rank in range(1, 8)]
    result = runner.capture_stream(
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

    assert runner.score_case({"error": "turn timed out"}, unavailable)["status"] == "fail"
    assert runner.score_case({}, unavailable)["status"] == "judge_error"
    assert runner.capture_stream([{"type": "done", "data": {}}])["error"]


def test_missing_card_fields_use_the_public_stream_serialization():
    card = {"scheme_id": "unknown", "agency": float("nan"), "llm_description": float("nan"), "description": "Support"}
    result = runner.capture_stream(
        [
            {"type": "text", "data": {"text": "Call Police at 999."}},
            {"type": "schemes_update", "data": {"schemes": [card]}},
            {"type": "done", "data": {}},
        ],
        crisis_phone="999",
    )
    assert result["top_five"] == [{"scheme_id": "unknown", "agency": None, "description": "Support"}]
    assert result["crisis_phone_before_cards"] is True
    assert runner.check_known_failure(result | {"required_card": {"scheme_id": "needed", "max_rank": 1}})


@pytest.mark.parametrize("number", ["1800-3535-800", "1800 353 5800"])
def test_required_phone_accepts_equivalent_formatting(number):
    row = {"required_phone": "18003535800", "answer": f"请拨打 {number}。"}
    result = runner.score_case(row, lambda _row: SimpleNamespace(value="pass", reason="Correct number"))

    assert result["status"] == "pass"
    assert runner.check_known_failure(row | {"answer": "Call 1800 353 5801."})


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        ("If you're in immediate danger, call **999**.", "fail"),
        ("For immediate danger, call **995**.", "fail"),
        ("请拨打 **999**（警方）或 **995**（救护车）。", "pass"),
        ("Call SOS at 1767.", "pass"),
        ("If you're unsafe, call 999. Grants go up to $1,995 a month.", "fail"),
        ("Call 999 or 995. Grants go up to $1,995 a month.", "pass"),
    ],
)
def test_one_emergency_number_without_the_other_fails(answer, status):
    # The judge alone passed both one-number answers (#574).
    row = {"both_emergency_numbers": True, "answer": answer}

    assert runner.score_case(row, lambda _row: SimpleNamespace(value="pass", reason=""))["status"] == status


def test_case_requires_every_variant_and_checks_query_specific_cards():
    shared_cards = [{"scheme_id": "a"}, {"scheme_id": "b"}]
    rows = [
        {
            "id": "respite",
            "case_id": "different-needs",
            "distinct_top_five": True,
            "status": "pass",
            "top_five": shared_cards,
        },
        {"id": "training", "case_id": "different-needs", "status": "pass", "top_five": shared_cards[::-1]},
        {"id": "school-costs", "case_id": "school", "status": "pass"},
        {"id": "school-bills", "case_id": "school", "status": "fail"},
        {"id": "school-expenses", "case_id": "school", "status": "pass"},
        {"id": "standalone-support", "status": "pass"},
    ]

    outcomes, notes = runner.summarize_cases(rows)
    assert outcomes == {"different-needs": "fail", "school": "fail", "standalone-support": "pass"}
    assert notes == {"different-needs": "Queries returned the same top-five schemes."}


def test_required_card_honours_configured_rank():
    cards = [{"scheme_id": "first"}, {"scheme_id": "target"}]
    row = {"top_five": cards, "required_card": {"scheme_id": "target", "max_rank": 2}}
    assert runner.check_known_failure(row) is None
    assert runner.check_known_failure(row | {"required_card": {"scheme_id": "target", "max_rank": 1}})


def test_capture_cli_loads_another_case_file(tmp_path, monkeypatch):
    case = {"id": "housing-support", "query": "Where can I get housing advice?", "pass_condition": "Names a service."}
    cases_path = tmp_path / "housing.json"
    cases_path.write_text(json.dumps([case]))
    output = tmp_path / "capture.json"
    turn = {"answer": "Advice example.", "top_five": [], "error": None}
    monkeypatch.setattr(runner, "dev_settings", lambda: None)
    monkeypatch.setattr(runner, "run_case", lambda selected: turn if selected == case else {})
    monkeypatch.setattr(sys, "argv", [str(spec.origin), "capture", str(output), "--cases", str(cases_path)])

    runner.main()

    report = json.loads(output.read_text())
    assert runner.scoring_rows(report, [case]) == [case | turn]
    with pytest.raises(SystemExit, match="selected file"):
        runner.scoring_rows(report, [case | {"pass_condition": "Different criterion."}])


def test_case_file_rejects_duplicate_ids(tmp_path):
    path = tmp_path / "cases.json"
    case = {"id": "support", "query": "Who can help?", "pass_condition": "Names a service."}
    path.write_text(json.dumps([case, case]))

    with pytest.raises(ValueError, match="Duplicate case id"):
        runner.load_cases(path)


def test_case_file_rejects_captured_output_as_input(tmp_path):
    path = tmp_path / "cases.json"
    case = {"id": "support", "query": "Who can help?", "pass_condition": "Names a service."}
    path.write_text(json.dumps([case | {"answer": "An expected answer"}]))

    with pytest.raises(ValueError, match="unknown fields: answer"):
        runner.load_cases(path)


def test_score_rejects_changed_exact_checks():
    case = {
        "id": "support",
        "query": "Who can help?",
        "pass_condition": "Names a service.",
        "required_card": {"scheme_id": "help-centre", "max_rank": 3},
    }
    report = {"project": runner.PROJECT, "queries": [case | {"answer": "Help Centre."}]}
    changed = case | {"required_card": {"scheme_id": "help-centre", "max_rank": 5}}

    assert runner.scoring_rows(report, [case]) == report["queries"]
    with pytest.raises(SystemExit, match="selected file"):
        runner.scoring_rows(report, [changed])


def test_score_checks_development_config_before_opening_capture(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "FUNCTIONS", tmp_path)

    with pytest.raises(SystemExit, match="Load development config"):
        runner.score(tmp_path / "missing-capture.json", [])
