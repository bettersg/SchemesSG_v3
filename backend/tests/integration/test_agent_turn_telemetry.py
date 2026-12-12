"""stream_chat_events emits one agent_turn record per turn, whatever the outcome.

Runs a real LangGraph graph with the same stream modes as production. Only the
LLM, the tool and Firebase are fakes, so no credentials are needed.
"""

import json

import agent.engine as engine
import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode


USAGE = {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}


@tool
def fetch_webpage(url: str) -> dict:
    """Fails the way the real tools do: the error goes back to the model as data."""
    return {"url": url, "error": "fetch_webpage timed out"}


class _AuthError(Exception):
    status_code = 401


def _graph(replies):
    """Agent node returns scripted messages (or raises); tools node runs a real ToolNode."""
    replies = iter(replies)

    def agent(state):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise RuntimeError(f"LLM invocation failed: {reply}") from reply
        return {"messages": [reply]}

    def route(state):
        return "tools" if state["messages"][-1].tool_calls else END

    builder = StateGraph(MessagesState)
    builder.add_node("agent", agent)
    builder.add_node("tools", ToolNode([fetch_webpage]))
    builder.add_edge(START, "agent")
    builder.add_conditional_edges("agent", route, {"tools": "tools", END: END})
    builder.add_edge("tools", "agent")
    return builder.compile()


@pytest.fixture
def run_turn(mocker, capsys):
    mocker.patch.object(engine, "FirebaseManager")
    mocker.patch.object(engine, "load_langfuse_client_and_handler", return_value=(None, None))
    mocker.patch.object(engine, "restore_messages_state", return_value={"messages": []})

    def run(replies, *, stop_after=None):
        mocker.patch.object(engine, "RouterAgentGraph", return_value=mocker.Mock(graph=_graph(replies)))
        events = engine.stream_chat_events("help with rent", "session-1")
        for i, _ in enumerate(events):
            if stop_after is not None and i + 1 >= stop_after:
                events.close()
                break
        records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
        turns = [r for r in records if r["gen_ai.operation.name"] == "invoke_workflow"]
        assert len(turns) == 1
        return turns[0], [r for r in records if r["gen_ai.operation.name"] == "execute_tool"]

    return run


def test_completed_turn_counts_tool_errors_the_answer_hides(run_turn):
    tool_call = {"name": "fetch_webpage", "args": {"url": "https://example.gov.sg"}, "id": "call_1"}
    turn, tools = run_turn(
        [
            AIMessage(content="", tool_calls=[tool_call], usage_metadata=USAGE),
            AIMessage(content="Here are two rental schemes.", usage_metadata=USAGE),
        ]
    )

    assert turn["schemes.turn.outcome"] == "completed"
    assert turn["severity"] == "INFO"
    assert "error.type" not in turn
    assert turn["schemes.turn.time_to_first_text_ms"] is not None
    assert (turn["schemes.turn.llm_calls"], turn["schemes.turn.tool_calls"], turn["schemes.turn.tool_errors"]) == (
        2,
        1,
        1,
    )
    assert (turn["gen_ai.usage.input_tokens"], turn["gen_ai.usage.output_tokens"]) == (200, 40)
    assert [(t["gen_ai.tool.name"], t["error.type"]) for t in tools] == [("fetch_webpage", "tool_error")]


def test_llm_auth_failure_record(mocker, capsys):
    mocker.patch.object(engine, "FirebaseManager")
    mocker.patch.object(engine, "load_langfuse_client_and_handler", return_value=(None, None))
    mocker.patch.object(engine, "restore_messages_state", return_value={"messages": []})
    mocker.patch.object(engine, "RouterAgentGraph", return_value=mocker.Mock(graph=_graph([_AuthError("401")])))

    with pytest.raises(RuntimeError):
        list(engine.stream_chat_events("help with rent", "session-1"))

    turn = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (turn["gen_ai.operation.name"], turn["schemes.turn.outcome"], turn["error.type"], turn["severity"]) == (
        "invoke_workflow",
        "error",
        "llm_auth",
        "ERROR",
    )


def test_turn_that_ends_without_an_answer_is_empty_not_completed(run_turn):
    turn, _ = run_turn([AIMessage(content="", usage_metadata=USAGE)])

    assert turn["schemes.turn.outcome"] == "empty"
    assert turn["severity"] == "ERROR"


def test_consumer_that_stops_reading_leaves_the_turn_abandoned(run_turn):
    turn, _ = run_turn([AIMessage(content="Here are two rental schemes.", usage_metadata=USAGE)], stop_after=1)

    assert turn["schemes.turn.outcome"] == "abandoned"


def test_langfuse_callbacks_get_the_session_and_a_stable_trace_name(mocker):
    from langchain_core.callbacks import BaseCallbackHandler

    class _Recorder(BaseCallbackHandler):
        def __init__(self):
            self.metadata = []

        def on_chain_start(self, serialized, inputs, *, metadata=None, **kwargs):
            self.metadata.append(metadata or {})

    recorder = _Recorder()
    mocker.patch.object(engine, "FirebaseManager")
    mocker.patch.object(engine, "load_langfuse_client_and_handler", return_value=(None, recorder))
    mocker.patch.object(engine, "restore_messages_state", return_value={"messages": []})
    mocker.patch.object(
        engine,
        "RouterAgentGraph",
        return_value=mocker.Mock(graph=_graph([AIMessage(content="Hi.", usage_metadata=USAGE)])),
    )

    list(engine.stream_chat_events("help with rent", "session-1"))

    assert recorder.metadata[0]["langfuse_session_id"] == "session-1"
    assert recorder.metadata[0]["langfuse_trace_name"] == "schemes-agent"


def test_a_failing_log_write_changes_neither_the_stream_nor_the_exception(mocker):
    mocker.patch.object(engine, "FirebaseManager")
    mocker.patch.object(engine, "load_langfuse_client_and_handler", return_value=(None, None))
    mocker.patch.object(engine, "restore_messages_state", return_value={"messages": []})
    mocker.patch("builtins.print", side_effect=BrokenPipeError)
    tool_call = {"name": "fetch_webpage", "args": {"url": "https://example.gov.sg"}, "id": "call_1"}
    replies = [AIMessage(content="", tool_calls=[tool_call], usage_metadata=USAGE), AIMessage(content="Two schemes.")]

    mocker.patch.object(engine, "RouterAgentGraph", return_value=mocker.Mock(graph=_graph(replies)))
    events = list(engine.stream_chat_events("help with rent", "session-1"))
    assert events[-1]["type"] == engine.AgentStreamEventType.DONE

    mocker.patch.object(engine, "RouterAgentGraph", return_value=mocker.Mock(graph=_graph([_AuthError("401")])))
    with pytest.raises(RuntimeError, match="LLM invocation failed"):
        list(engine.stream_chat_events("help with rent", "session-1"))
