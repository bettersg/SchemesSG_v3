"""Hourly bridge from Langfuse judge verdicts to Cloud Monitoring.

Langfuse's LLM-as-judge scores each agent trace with a boolean `grounded` score. The
judge prompt is backend/scripts/grounded_judge_prompt.md, and
backend/scripts/setup_grounded_evaluator.py registers it. This job reads the verdicts
written in the previous full hour and prints one OpenTelemetry `gen_ai.evaluation.result`
record per verdict. A log-based metric in schemessg-infra counts them toward the
quality SLO.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from typing import Any

import requests
from firebase_functions import options, scheduler_fn
from loguru import logger
from utils.runtime_secrets import RUNTIME_SECRETS


EVALUATION_NAME = "grounded"
PAGE_LIMIT = 100  # the Scores API v3 maximum


def langfuse_environment() -> str:
    """Same mapping as agent/tracing.py: dev and prod share one Langfuse project."""
    return "production" if os.getenv("FB_PROJECT_ID") == "schemessg" else "development"


def previous_hour(now: datetime) -> tuple[datetime, datetime]:
    end = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    return end - timedelta(hours=1), end


def fetch_verdicts(
    session: Any, base_url: str, start: datetime, end: datetime, environment: str
) -> Iterator[dict[str, Any]]:
    params: dict[str, Any] = {
        "name": EVALUATION_NAME,
        "source": "EVAL",
        "dataType": "BOOLEAN",
        "environment": environment,
        "fromTimestamp": start.isoformat(),  # inclusive
        "toTimestamp": end.isoformat(),  # exclusive, so back-to-back hours never overlap
        "fields": "subject",
        "limit": PAGE_LIMIT,
    }
    while True:
        response = session.get(f"{base_url}/api/public/v3/scores", params=dict(params), timeout=30)
        response.raise_for_status()
        body = response.json()
        yield from body.get("data", [])
        cursor = (body.get("meta") or {}).get("cursor")
        if not cursor:
            return
        params["cursor"] = cursor


def emit_verdict(score: dict[str, Any]) -> None:
    passed = score.get("value") == 1  # v3 returns true/false; older APIs returned 1/0. Both compare equal to 1.
    subject = score.get("subject") or {}
    record = {
        "severity": "INFO" if passed else "WARNING",
        "message": f"gen_ai.evaluation.result {EVALUATION_NAME}",
        "gen_ai.evaluation.name": EVALUATION_NAME,
        "gen_ai.evaluation.score.label": "pass" if passed else "fail",
        "gen_ai.evaluation.score.value": 1.0 if passed else 0.0,
        "schemes.evaluation.trace_id": subject.get("traceId") or subject.get("id"),
    }
    print(json.dumps(record), flush=True)


def sync_previous_hour(now: datetime | None = None, session: Any | None = None) -> int:
    start, end = previous_hour(now or datetime.now(timezone.utc))
    session = session or requests.Session()
    session.auth = (os.environ["LANGFUSE_PUBLIC_KEY"], os.environ["LANGFUSE_SECRET_KEY"])
    base_url = os.environ.get("LANGFUSE_BASE_URL", "https://cloud.langfuse.com").rstrip("/")
    count = 0
    for score in fetch_verdicts(session, base_url, start, end, langfuse_environment()):
        emit_verdict(score)
        count += 1
    logger.info(f"agent quality sync: {count} {EVALUATION_NAME} verdicts for {start.isoformat()} to {end.isoformat()}")
    return count


@scheduler_fn.on_schedule(
    schedule="5 * * * *",  # 5 past every hour, for the previous full hour
    region="asia-southeast1",
    memory=options.MemoryOption.MB_256,
    timeout_sec=120,
    # shortcut: no retry, so a failed run drops that hour instead of double-counting it; dedupe by score id if gaps show in the SLO.
    retry_count=0,
    secrets=RUNTIME_SECRETS,
)
def scheduled_agent_quality_sync(event: scheduler_fn.ScheduledEvent) -> None:
    sync_previous_hour()
