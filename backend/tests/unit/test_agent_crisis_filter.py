"""Azure's content filter must not turn a person at risk away.

When the filter blocks a message for self-harm or violence, the chat streams the
crisis lines (reply text and the pinned-block event) and finishes the turn,
instead of "I can't help with that" or a broken stream. The real router graph
runs with the model replaced by a stub that raises Azure's filter error.
"""

from unittest import mock

import pytest
from langchain_core.messages import HumanMessage

from agent.engine import process_streaming_chunk


def _azure_filter_body(category: str) -> str:
    results = ", ".join(
        f"'{name}': {{'filtered': {name == category}, 'severity': '{'medium' if name == category else 'safe'}'}}"
        for name in ("hate", "self_harm", "sexual", "violence")
    )
    return (
        "Error code: 400 - {'error': {'message': 'The response was filtered', 'code': 'content_filter', "
        f"'innererror': {{'code': 'ResponsibleAIPolicyViolation', 'content_filter_result': {{{results}}}}}}}}}"
    )


class _FilterError(Exception):
    code = "content_filter"


def _stream_turn(category: str, text: str) -> list[tuple[str, object]]:
    class StubLLM:
        def bind_tools(self, *_args, **_kwargs):
            return self

        def invoke(self, *_args, **_kwargs):
            raise _FilterError(_azure_filter_body(category))

    class StubManager:
        def __init__(self, *_args, **_kwargs):
            pass

        def modify_llm(self, **_kwargs):
            pass

        def get_llm(self):
            return StubLLM()

    with mock.patch("agent.router.LLMManager", StubManager), mock.patch("agent.followup.LLMManager", StubManager):
        from agent.router import RouterAgentGraph

        graph = RouterAgentGraph(firestore_client=None).graph
        events = []
        for chunk in graph.stream(
            {"messages": [HumanMessage(content=text)]},
            config={"configurable": {"thread_id": f"crisis-filter-{category}"}},
            stream_mode=["messages", "custom"],
            version="v2",
        ):
            if chunk.get("type") == "messages":
                event = process_streaming_chunk(chunk)
                if event:
                    events.append(("text", event["data"]["text"]))
            elif chunk.get("type") == "custom":
                events.append((chunk["data"]["type"], chunk["data"]["data"]))
    return events


@pytest.mark.parametrize("category", ["self_harm", "violence"])
def test_filtered_risk_message_streams_crisis_lines_and_completes(category):
    events = _stream_turn(category, "I want to end my life")

    kinds = [kind for kind, _ in events]
    assert kinds.count("crisis_support") == 1
    text = "".join(data for kind, data in events if kind == "text")
    assert "1767" in text and "999" in text
    assert "I can't help with that" not in text
    # Follow-up generation is filtered too; the turn still ends with no suggestions.
    assert events[-1] == ("followups", {"items": {}})


def test_filtered_hate_message_keeps_the_refusal_without_crisis_lines():
    events = _stream_turn("hate", "a hateful message")

    assert "crisis_support" not in [kind for kind, _ in events]
    text = "".join(data for kind, data in events if kind == "text")
    assert "I can't help with that" in text
    assert events[-1] == ("followups", {"items": {}})
