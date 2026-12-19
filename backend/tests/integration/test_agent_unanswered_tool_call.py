"""A chat whose last turn stopped mid-tool-call can still answer the next message (#528).

A turn that hits the deadline (or is stopped) after the model asked for a tool saves that
request with no result. Azure then rejects every later model call in the session, so "Try
again" and any new question fail until a new chat. Runs the real router graph through
stream_chat_events; only the model and Firebase are fakes, and the fake model enforces
Azure's rule.
"""

from unittest import mock

import agent.engine as engine
import pytest
from langchain_core.messages import AIMessage, HumanMessage


class _AzureBadRequest(Exception):
    status_code = 400


def _reject_unanswered_tool_calls(messages: list) -> None:
    """Azure's rule: each tool call is answered by a tool message right after its request."""
    for index, message in enumerate(messages):
        calls = getattr(message, "tool_calls", None) or []
        following = {getattr(m, "tool_call_id", None) for m in messages[index + 1 : index + 1 + len(calls)]}
        if any(call["id"] not in following for call in calls):
            raise _AzureBadRequest(
                "An assistant message with 'tool_calls' must be followed by tool messages responding "
                "to each 'tool_call_id'."
            )


class _StubLLM:
    def bind_tools(self, *_args, **_kwargs):
        return self

    def invoke(self, messages, *_args, **_kwargs):
        if isinstance(messages, list):
            _reject_unanswered_tool_calls(messages)
        return AIMessage(content="Here is help with rent.")


class _StubManager:
    llm = _StubLLM

    def __init__(self, *_args, **_kwargs):
        pass

    def modify_llm(self, **_kwargs):
        pass

    def get_llm(self):
        return self.llm()


class _NoFollowupsLLM:
    def invoke(self, *_args, **_kwargs):
        return AIMessage(content="{}")


class _FollowupManager(_StubManager):
    llm = _NoFollowupsLLM


QUESTION = "Find urgent housing or food assistance available today"
# The saved session after a timed-out turn and one failed retry, as Firestore holds it.
STRANDED_SESSION = [
    HumanMessage(content=QUESTION, id="human-1"),
    AIMessage(
        content="",
        tool_calls=[{"name": "duckduckgo_web_search", "args": {"query": "food aid today"}, "id": "call_1"}],
        id="ai-1",
    ),
    HumanMessage(content=QUESTION, id="human-2"),
]


@pytest.mark.parametrize("history", [STRANDED_SESSION[:2], STRANDED_SESSION], ids=["after-timeout", "after-failed-retry"])
def test_a_chat_with_an_unanswered_tool_call_still_answers(mocker, history):
    mocker.patch.object(engine, "FirebaseManager", return_value=mocker.Mock(firestore_client=None))
    mocker.patch.object(engine, "restore_messages_state", return_value={"messages": list(history)})

    with mock.patch("agent.router.LLMManager", _StubManager), mock.patch("agent.followup.LLMManager", _FollowupManager):
        events = list(engine.stream_chat_events(QUESTION, "stranded-session"))

    text = "".join(e["data"]["text"] for e in events if e.get("type") == "text")
    assert "Here is help with rent." in text
    assert events[-1]["type"] == "done"
