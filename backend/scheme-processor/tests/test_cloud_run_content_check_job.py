"""Unit tests for Cloud Run Job monthly scheme content check and its Slack integration."""

from unittest.mock import MagicMock

import pytest
from slack_sdk.errors import SlackApiError

from app.run_content_check import (
    build_content_check_error_message,
    build_content_check_summary_message,
    get_slack_channel,
    get_slack_client,
    run_job_core,
)


def test_get_slack_client_and_channel(monkeypatch):
    """get_slack_client and get_slack_channel read environment variables and raise ValueError when unset."""
    monkeypatch.delenv("SLACK_BOT_TOKEN", raising=False)
    monkeypatch.delenv("SLACK_CHANNEL_ID", raising=False)

    with pytest.raises(ValueError, match="SLACK_BOT_TOKEN not set"):
        get_slack_client()

    with pytest.raises(ValueError, match="SLACK_CHANNEL_ID not set"):
        get_slack_channel()

    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-test-token")
    monkeypatch.setenv("SLACK_CHANNEL_ID", "C123456")

    client = get_slack_client()
    assert client.token == "xoxb-test-token"
    assert get_slack_channel() == "C123456"


def test_build_content_check_summary_message():
    """build_content_check_summary_message formats summary, flagged schemes, failures, and Notion sync."""
    results_summary = {
        "total_checked": 10,
        "outcomes": {
            "unchanged": 7,
            "flagged": 2,
            "baseline": 1,
            "skipped": 0,
            "scrape_failed": 0,
            "error": 0,
        },
        "duration_seconds": 125,
    }
    flagged_schemes = [
        {"doc_id": "s1", "scheme_name": "Scheme 1", "check_id": "c1", "detail": "eligibility changed"},
        {"doc_id": "s2", "scheme_name": "Scheme 2", "check_id": "c2", "detail": "contact updated"},
    ]
    failed_schemes = []

    msg = build_content_check_summary_message(
        results_summary, flagged_schemes, failed_schemes
    )

    assert "text" in msg
    assert "blocks" in msg
    assert "10 checked, 2 flagged" in msg["text"]

    blocks = msg["blocks"]
    assert any("Monthly Scheme Content Check Complete" in str(b) for b in blocks)
    assert any("Total schemes checked: *10*" in str(b) for b in blocks)
    assert any("Flagged Schemes (2)" in str(b) for b in blocks)
    assert any("Scheme 1" in str(b) for b in blocks)


def test_build_content_check_summary_message_with_failures():
    """build_content_check_summary_message renders failed schemes section with outcome and error details."""
    results_summary = {
        "total_checked": 5,
        "outcomes": {
            "unchanged": 4,
            "flagged": 0,
            "baseline": 0,
            "skipped": 0,
            "scrape_failed": 1,
            "error": 0,
        },
        "duration_seconds": 45,
    }
    failed_schemes = [
        {"doc_id": "s3", "scheme_name": "Scheme 3", "outcome": "scrape_failed", "detail": "Timeout 30s"}
    ]

    msg = build_content_check_summary_message(
        results_summary, flagged_schemes=[], failed_schemes=failed_schemes
    )

    assert "1 failed" in msg["text"]
    assert any("Could not be checked: *1*" in str(b) for b in msg["blocks"])
    assert any("Failed Checks (1)" in str(b) for b in msg["blocks"])
    assert any("Scheme 3" in str(b) for b in msg["blocks"])
    assert any("Timeout 30s" in str(b) for b in msg["blocks"])


def test_build_content_check_summary_message_length_safety():
    """build_content_check_summary_message truncates long error details and enforces Slack limits."""
    results_summary = {
        "total_checked": 60,
        "outcomes": {"unchanged": 10, "flagged": 10, "scrape_failed": 40, "error": 0},
        "duration_seconds": 300,
    }
    # Massive error detail simulating stack trace or HTML error
    huge_error = "Server Error 500: Database failed with connection timeout\n" * 50
    flagged = [
        {"doc_id": f"flag-{i}", "scheme_name": f"Flagged Scheme {i}", "detail": "Field updated"}
        for i in range(10)
    ]
    failures = [
        {"doc_id": f"fail-{i}", "scheme_name": f"Failed Scheme {i}", "outcome": "scrape_failed", "detail": huge_error}
        for i in range(500)
    ]

    msg = build_content_check_summary_message(
        results_summary, flagged_schemes=flagged, failed_schemes=failures
    )

    # 1. Total blocks must not exceed Slack limit of 50
    assert len(msg["blocks"]) <= 50

    # 2. No section block may exceed Slack limit of 3000 chars
    for block in msg["blocks"]:
        if block.get("type") == "section" and "text" in block:
            assert len(block["text"]["text"]) <= 3000

    # 3. Fallback text must not exceed Slack limit of 4000 chars
    assert len(msg["text"]) <= 4000

    # 4. Truncation notice included when blocks exceed capacity
    assert any("omitted due to Slack message limits" in str(b) for b in msg["blocks"])


def test_build_content_check_error_message():
    """build_content_check_error_message builds a clear failure alert."""
    msg = build_content_check_error_message("Database connection timed out")
    assert "Content Check Failed" in msg["text"]
    assert any("Database connection timed out" in str(b) for b in msg["blocks"])


def test_run_job_core_sends_slack_notification(monkeypatch):
    """run_job_core checks schemes and posts summary message to Slack."""
    mock_db = MagicMock()
    mock_store = MagicMock()

    mock_slack = MagicMock()
    fake_scheme_ids = ["s1"]

    monkeypatch.setattr(
        "app.run_content_check.check_single_scheme_in_job",
        lambda doc_id, store, now: {
            "scheme_id": doc_id,
            "scheme_name": "Test Scheme",
            "outcome": "flagged",
            "detail": "eligibility changed",
            "check_id": "chk-1",
        },
    )

    res = run_job_core(
        db=mock_db,
        store=mock_store,
        scheme_ids=fake_scheme_ids,
        concurrency=1,
        slack_client=mock_slack,
        slack_channel="C123456",
    )

    assert res["success"] is True
    assert res["total_checked"] == 1
    assert res["outcomes"]["flagged"] == 1
    assert len(res["flagged_schemes"]) == 1
    assert res["flagged_schemes"][0]["scheme_name"] == "Test Scheme"

    mock_slack.chat_postMessage.assert_called_once()
    call_kwargs = mock_slack.chat_postMessage.call_args[1]
    assert call_kwargs["channel"] == "C123456"
    assert "Monthly Scheme Content Check Complete" in str(call_kwargs["blocks"])


def test_run_job_core_handles_slack_failure(monkeypatch):
    """run_job_core still returns success even if Slack notification throws SlackApiError."""
    mock_db = MagicMock()
    mock_store = MagicMock()

    mock_slack = MagicMock()
    mock_slack.chat_postMessage.side_effect = SlackApiError("Slack rate limited", response={"error": "ratelimited"})

    monkeypatch.setattr(
        "app.run_content_check.check_single_scheme_in_job",
        lambda doc_id, store, now: {
            "scheme_id": doc_id,
            "scheme_name": "Test Scheme",
            "outcome": "unchanged",
            "detail": None,
            "check_id": None,
        },
    )

    res = run_job_core(
        db=mock_db,
        store=mock_store,
        scheme_ids=["s1"],
        concurrency=1,
        slack_client=mock_slack,
        slack_channel="C123456",
    )

    # Job still completes successfully despite Slack error
    assert res["success"] is True
    assert res["outcomes"]["unchanged"] == 1


def test_run_job_core_posts_error_to_slack_on_failure(monkeypatch):
    """run_job_core catches top-level fatal exception and posts error alert to Slack."""
    mock_db = MagicMock()
    mock_db.collection.side_effect = RuntimeError("Fatal firestore crash")

    mock_slack = MagicMock()

    res = run_job_core(
        db=mock_db,
        scheme_ids=None,
        slack_client=mock_slack,
        slack_channel="C123456",
    )

    assert res["success"] is False
    assert "Fatal firestore crash" in res["error"]
    mock_slack.chat_postMessage.assert_called_once()
    call_kwargs = mock_slack.chat_postMessage.call_args[1]
    assert "Content Check Failed" in call_kwargs["text"]



def test_a_scheme_without_a_draft_is_tried_again_at_the_end_of_the_run(monkeypatch):
    """On 1 January 2027 a rate limit of half an hour left 15 schemes without research."""
    calls = []
    answers = {"limited": ["not_researched", "flagged"], "stuck": ["not_researched"] * 2, "fine": ["unchanged"]}

    def check(doc_id, store, now):
        calls.append(doc_id)
        return {"scheme_name": doc_id, "outcome": answers[doc_id].pop(0), "detail": "no draft", "check_id": "chk"}

    monkeypatch.setattr("app.run_content_check.check_single_scheme_in_job", check)
    slack = MagicMock()
    res = run_job_core(MagicMock(), MagicMock(), ["limited", "stuck", "fine"], 1, slack_client=slack, slack_channel="C1")

    assert sorted(calls[:3]) == ["fine", "limited", "stuck"] and sorted(calls[3:]) == ["limited", "stuck"]
    assert {k: v for k, v in res["outcomes"].items() if v} == {"unchanged": 1, "flagged": 1, "not_researched": 1}
    assert [s["doc_id"] for s in res["flagged_schemes"]] == ["limited"]
    assert [(s["doc_id"], s["outcome"]) for s in res["failed_schemes"]] == [("stuck", "not_researched")]
    assert "1 failed" in slack.chat_postMessage.call_args[1]["text"]
