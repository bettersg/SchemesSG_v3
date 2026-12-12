import json
from datetime import datetime, timezone

import pytest
from batch_jobs import agent_quality_sync as sync


class _Response:
    def __init__(self, body):
        self._body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self._body


class _Session:
    """Serves Scores API v3 pages in order and records each request."""

    def __init__(self, pages):
        self._pages = iter(pages)
        self.calls = []
        self.auth = None

    def get(self, url, params, timeout):
        self.calls.append((url, params))
        return _Response(next(self._pages))


@pytest.fixture
def langfuse_env(monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com/")
    monkeypatch.setenv("FB_PROJECT_ID", "schemessg")


def test_previous_hour_is_the_last_full_utc_hour():
    start, end = sync.previous_hour(datetime(2026, 12, 12, 10, 5, 30, tzinfo=timezone.utc))

    assert (start.isoformat(), end.isoformat()) == ("2026-12-12T09:00:00+00:00", "2026-12-12T10:00:00+00:00")


def test_environment_follows_the_firebase_project(monkeypatch):
    monkeypatch.setenv("FB_PROJECT_ID", "schemessg")
    assert sync.langfuse_environment() == "production"
    monkeypatch.setenv("FB_PROJECT_ID", "schemessg-v3-dev")
    assert sync.langfuse_environment() == "development"


def test_sync_pages_through_production_verdicts_and_prints_one_record_each(langfuse_env, capsys):
    session = _Session(
        [
            {"data": [{"value": True, "subject": {"kind": "trace", "id": "t1"}}], "meta": {"cursor": "next"}},
            {"data": [{"value": False, "subject": {"kind": "trace", "id": "t2"}}], "meta": {}},
        ]
    )

    count = sync.sync_previous_hour(now=datetime(2026, 12, 12, 10, 5, tzinfo=timezone.utc), session=session)

    assert count == 2
    assert session.auth == ("pk", "sk")
    url, first = session.calls[0]
    assert url == "https://cloud.langfuse.com/api/public/v3/scores"
    assert first["name"] == "grounded"
    assert (first["source"], first["dataType"], first["environment"]) == ("EVAL", "BOOLEAN", "production")
    assert (first["fromTimestamp"], first["toTimestamp"]) == ("2026-12-12T09:00:00+00:00", "2026-12-12T10:00:00+00:00")
    assert "cursor" not in first
    assert session.calls[1][1]["cursor"] == "next"

    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [
        (r["gen_ai.evaluation.name"], r["gen_ai.evaluation.score.label"], r["schemes.evaluation.trace_id"])
        for r in records
    ] == [("grounded", "pass", "t1"), ("grounded", "fail", "t2")]
    assert [r["severity"] for r in records] == ["INFO", "WARNING"]


def test_sync_with_no_verdicts_prints_nothing(langfuse_env, capsys):
    session = _Session([{"data": [], "meta": {}}])

    assert sync.sync_previous_hour(now=datetime(2026, 12, 12, 10, 5, tzinfo=timezone.utc), session=session) == 0
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    ("value", "label"), [(True, "pass"), (1, "pass"), (1.0, "pass"), (False, "fail"), (0, "fail"), (None, "fail")]
)
def test_verdict_label_accepts_boolean_and_numeric_scores(value, label, capsys):
    sync.emit_verdict({"value": value, "subject": {"kind": "trace", "id": "t1"}})

    assert json.loads(capsys.readouterr().out)["gen_ai.evaluation.score.label"] == label
