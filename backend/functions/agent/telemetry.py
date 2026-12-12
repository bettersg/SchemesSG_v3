"""Structured telemetry for agent turns and tool calls.

Each turn prints one single-line JSON record to stdout, and so does each tool call.
Cloud Run parses these into `jsonPayload`, and the log-based metrics and SLOs in
schemessg-infra count them. HTTP status can't do this job: the streaming endpoint
returns 200 before the agent runs.

Keys follow the OpenTelemetry GenAI semantic conventions (`invoke_workflow` for a
LangGraph turn, `execute_tool` for a tool call). Keys under `schemes.` are ours,
because no convention says whether a turn gave the user an answer.

Never put message text here. Users describe their health, money and family.
"""

from __future__ import annotations

import json
from typing import Any


AGENT_NAME = "schemes-agent"
PROVIDER_NAME = "azure.ai.openai"


def emit(message: str, attributes: dict[str, Any], severity: str = "INFO") -> None:
    """Best effort: a failed write must never change the chat stream or hide the agent's own exception."""
    try:
        print(json.dumps({"severity": severity, "message": message, **attributes}, default=str), flush=True)
    except (OSError, ValueError):
        pass


def error_type(err: BaseException) -> str:
    """Low-cardinality `error.type` for a failed turn, read from the exception chain."""
    seen: set[int] = set()
    current: BaseException | None = err
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        status = getattr(current, "status_code", None)
        if isinstance(status, int):
            if status in (401, 403):
                return "llm_auth"
            if status == 429:
                return "llm_rate_limit"
            if status == 400:
                return "llm_bad_request"
            if status >= 500:
                return "llm_server"
        if isinstance(current, TimeoutError) or type(current).__name__ == "APITimeoutError":
            return "timeout"
        current = current.__cause__ or current.__context__
    return "_OTHER"


def tool_outcome(message: Any) -> str:
    """'error' when a tool raised or returned an {"error": ...} payload, else 'ok'.

    Our tools catch their own failures and return the error to the model, so the
    turn still completes. This is the only place those failures become visible.
    """
    if getattr(message, "status", None) == "error":
        return "error"
    content = getattr(message, "content", "")
    try:
        parsed = json.loads(content) if isinstance(content, str) else content
    except ValueError:
        return "ok"
    return "error" if isinstance(parsed, dict) and "error" in parsed else "ok"


def record_updates(turn: dict[str, Any], updates: Any, session_id: str) -> None:
    """Fold one LangGraph `updates` chunk into the turn summary; emit one record per tool call."""
    if not isinstance(updates, dict):
        return
    for node, update in updates.items():
        messages = update.get("messages", []) if isinstance(update, dict) else []
        for message in messages:
            if node == "agent":
                turn["llm_calls"] += 1
                # shortcut: counts router LLM calls only, not filter_rerank or follow-ups; add a callback handler if cost per turn needs them.
                usage = getattr(message, "usage_metadata", None) or {}
                turn["input_tokens"] += usage.get("input_tokens", 0)
                turn["output_tokens"] += usage.get("output_tokens", 0)
            elif node == "tools":
                # shortcut: a tool that raises (not returns {"error"}) gets no record here; the turn still records
                # outcome error. Move tool records to an on_tool_end/on_tool_error callback if the per-tool chart needs them.
                tool = getattr(message, "name", None) or "unknown"
                outcome = tool_outcome(message)
                turn["tool_calls"] += 1
                turn["tool_errors"] += outcome == "error"
                attributes = {
                    "gen_ai.operation.name": "execute_tool",
                    "gen_ai.tool.name": tool,
                    "gen_ai.conversation.id": session_id,
                    "schemes.tool.outcome": outcome,
                }
                if outcome == "error":
                    attributes["error.type"] = "tool_error"
                emit(f"execute_tool {tool}", attributes, "WARNING" if outcome == "error" else "INFO")


def _turn_attributes(session_id: str, model: str, phase: str) -> dict[str, Any]:
    return {
        "gen_ai.operation.name": "invoke_workflow",
        "gen_ai.agent.name": AGENT_NAME,
        "gen_ai.provider.name": PROVIDER_NAME,
        "gen_ai.request.model": model,
        "gen_ai.conversation.id": session_id,
        "schemes.turn.phase": phase,
    }


def emit_turn_start(*, session_id: str, model: str) -> None:
    """One `start` record per turn, so turns that never write an `end` record still count."""
    emit(f"invoke_workflow {AGENT_NAME} start", _turn_attributes(session_id, model, "start"))


def emit_turn(turn: dict[str, Any], *, session_id: str, model: str, duration_ms: int) -> None:
    """One `end` record per turn. outcome: completed, empty, error, stalled (closed with no answer
    after 10s) or left (closed after the answer started, or within 10s)."""
    attributes = {
        **_turn_attributes(session_id, model, "end"),
        "gen_ai.usage.input_tokens": turn["input_tokens"],
        "gen_ai.usage.output_tokens": turn["output_tokens"],
        "schemes.turn.outcome": turn["outcome"],
        "schemes.turn.duration_ms": duration_ms,
        "schemes.turn.time_to_first_text_ms": turn["ttft_ms"],
        "schemes.turn.llm_calls": turn["llm_calls"],
        "schemes.turn.tool_calls": turn["tool_calls"],
        "schemes.turn.tool_errors": turn["tool_errors"],
    }
    if turn["error_type"]:
        attributes["error.type"] = turn["error_type"]
    emit(f"invoke_workflow {AGENT_NAME}", attributes, "INFO" if turn["outcome"] == "completed" else "ERROR")
