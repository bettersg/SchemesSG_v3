import importlib.util
import json
import sys
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, ToolMessage


def _load_telemetry_module():
    module_path = Path(__file__).resolve().parents[2] / "functions" / "agent" / "telemetry.py"
    spec = importlib.util.spec_from_file_location("agent_telemetry_under_test", module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


telemetry = _load_telemetry_module()


class _ApiError(Exception):
    def __init__(self, status_code):
        super().__init__(f"Error code: {status_code}")
        self.status_code = status_code


def _wrapped(inner):
    """Mirror router.call_chat_llm, which re-raises LLM errors as RuntimeError."""
    try:
        raise inner
    except Exception as err:
        try:
            raise RuntimeError(f"LLM invocation failed: {err}") from err
        except RuntimeError as wrapped:
            return wrapped


@pytest.mark.parametrize(
    ("status", "expected"),
    [(401, "llm_auth"), (403, "llm_auth"), (429, "llm_rate_limit"), (400, "llm_bad_request"), (503, "llm_server")],
)
def test_error_type_reads_status_through_the_runtime_error_wrapper(status, expected):
    assert telemetry.error_type(_wrapped(_ApiError(status))) == expected


def test_error_type_falls_back_to_otel_other_and_timeout():
    assert telemetry.error_type(ValueError("boom")) == "_OTHER"
    assert telemetry.error_type(TimeoutError()) == "timeout"


def test_tool_outcome_flags_error_payloads_and_error_status():
    assert telemetry.tool_outcome(ToolMessage(content='{"error": "timed out"}', tool_call_id="1")) == "error"
    assert telemetry.tool_outcome(ToolMessage(content="boom", tool_call_id="1", status="error")) == "error"
    assert telemetry.tool_outcome(ToolMessage(content='{"results": []}', tool_call_id="1")) == "ok"
    assert telemetry.tool_outcome(ToolMessage(content="plain text", tool_call_id="1")) == "ok"


def test_record_updates_counts_llm_calls_tokens_and_tool_errors(capsys):
    turn = {"llm_calls": 0, "tool_calls": 0, "tool_errors": 0, "input_tokens": 0, "output_tokens": 0}
    agent_message = AIMessage(
        content="", usage_metadata={"input_tokens": 120, "output_tokens": 30, "total_tokens": 150}
    )
    tool_messages = [
        ToolMessage(content='{"results": []}', tool_call_id="1", name="search_schemes"),
        ToolMessage(content='{"error": "fetch_webpage timed out"}', tool_call_id="2", name="fetch_webpage"),
    ]

    telemetry.record_updates(turn, {"agent": {"messages": [agent_message]}}, "s1")
    telemetry.record_updates(turn, {"tools": {"messages": tool_messages}}, "s1")
    telemetry.record_updates(turn, {"followup_subgraph": {"followup_result": {}}}, "s1")
    telemetry.record_updates(turn, None, "s1")

    assert turn == {"llm_calls": 1, "tool_calls": 2, "tool_errors": 1, "input_tokens": 120, "output_tokens": 30}
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert records == [
        {
            "severity": "INFO",
            "message": "execute_tool search_schemes",
            "gen_ai.operation.name": "execute_tool",
            "gen_ai.tool.name": "search_schemes",
            "gen_ai.conversation.id": "s1",
            "schemes.tool.outcome": "ok",
        },
        {
            "severity": "WARNING",
            "message": "execute_tool fetch_webpage",
            "gen_ai.operation.name": "execute_tool",
            "gen_ai.tool.name": "fetch_webpage",
            "gen_ai.conversation.id": "s1",
            "schemes.tool.outcome": "error",
            "error.type": "tool_error",
        },
    ]


def test_emit_prints_one_json_line_cloud_logging_can_parse(capsys):
    telemetry.emit("invoke_workflow schemes-agent", {"error.type": "llm_auth"}, "ERROR")

    out = capsys.readouterr().out
    assert out.count("\n") == 1
    assert json.loads(out) == {
        "severity": "ERROR",
        "message": "invoke_workflow schemes-agent",
        "error.type": "llm_auth",
    }


def test_emit_turn_uses_otel_genai_keys_and_omits_error_type_on_success(capsys):
    turn = {
        "outcome": "completed",
        "error_type": None,
        "ttft_ms": 900,
        "llm_calls": 2,
        "tool_calls": 1,
        "tool_errors": 0,
        "input_tokens": 200,
        "output_tokens": 40,
    }

    telemetry.emit_turn(turn, session_id="s1", model="gpt-6-luna", duration_ms=4200)

    assert json.loads(capsys.readouterr().out) == {
        "severity": "INFO",
        "message": "invoke_workflow schemes-agent",
        "gen_ai.operation.name": "invoke_workflow",
        "gen_ai.agent.name": "schemes-agent",
        "gen_ai.provider.name": "azure.ai.openai",
        "gen_ai.request.model": "gpt-6-luna",
        "gen_ai.conversation.id": "s1",
        "schemes.turn.phase": "end",
        "gen_ai.usage.input_tokens": 200,
        "gen_ai.usage.output_tokens": 40,
        "schemes.turn.outcome": "completed",
        "schemes.turn.duration_ms": 4200,
        "schemes.turn.time_to_first_text_ms": 900,
        "schemes.turn.llm_calls": 2,
        "schemes.turn.tool_calls": 1,
        "schemes.turn.tool_errors": 0,
    }


def test_emit_turn_start_writes_a_start_record_with_no_outcome(capsys):
    telemetry.emit_turn_start(session_id="s1", model="gpt-6-luna")

    assert json.loads(capsys.readouterr().out) == {
        "severity": "INFO",
        "message": "invoke_workflow schemes-agent start",
        "gen_ai.operation.name": "invoke_workflow",
        "gen_ai.agent.name": "schemes-agent",
        "gen_ai.provider.name": "azure.ai.openai",
        "gen_ai.request.model": "gpt-6-luna",
        "gen_ai.conversation.id": "s1",
        "schemes.turn.phase": "start",
    }
