"""The turn deadline does not throw away an answer the user is already reading (#528).

On dev, a turn's answer and follow-ups finished at 50.37s and the 50s check on the next chunk
still failed the turn. Runs a real LangGraph graph with the same stream modes as production;
the deadlines are shortened, and a slow follow-up step stands in for slow model calls.
"""

import time

import agent.engine as engine
import pytest
from langchain_core.messages import AIMessage
from langgraph.graph import END, START, MessagesState, StateGraph


def _graph(answer: AIMessage, followup_seconds: float):
    def agent(state):
        return {"messages": [answer]}

    def followups(state):
        time.sleep(followup_seconds)
        return {"messages": []}

    builder = StateGraph(MessagesState)
    builder.add_node("agent", agent)
    builder.add_node("followups", followups)
    builder.add_edge(START, "agent")
    builder.add_edge("agent", "followups")
    builder.add_edge("followups", END)
    return builder.compile()


@pytest.fixture
def stream_turn(mocker):
    mocker.patch.object(engine, "FirebaseManager")
    mocker.patch.object(engine, "restore_messages_state", return_value={"messages": []})
    mocker.patch.object(engine, "TURN_DEADLINE_S", 0.2)
    mocker.patch.object(engine, "ANSWER_DEADLINE_S", 0.6)

    def stream(answer, followup_seconds):
        mocker.patch.object(engine, "RouterAgentGraph", return_value=mocker.Mock(graph=_graph(answer, followup_seconds)))
        return list(engine.stream_chat_events("help with rent", "session-1"))

    return stream


ANSWER = AIMessage(content="Here is help with rent.")


def test_an_answer_that_finishes_just_past_the_deadline_is_kept(stream_turn):
    events = stream_turn(ANSWER, followup_seconds=0.3)  # past 0.2s, inside the 0.6s answer deadline

    assert [e["type"] for e in events][-1] == "done"
    assert "Here is help with rent." in "".join(e["data"]["text"] for e in events if e["type"] == "text")


def test_slow_followups_after_a_finished_answer_end_the_turn_without_them(stream_turn):
    events = stream_turn(ANSWER, followup_seconds=0.8)  # past both deadlines, answer already finished

    assert [e["type"] for e in events][-1] == "done"
    assert "Here is help with rent." in "".join(e["data"]["text"] for e in events if e["type"] == "text")


def test_a_turn_with_no_answer_by_the_deadline_still_times_out(stream_turn):
    # Still working on tools at the deadline: nothing for the user yet.
    tool_request = AIMessage(content="", tool_calls=[{"name": "search_schemes", "args": {}, "id": "call_1"}])

    with pytest.raises(TimeoutError):
        stream_turn(tool_request, followup_seconds=0.3)
