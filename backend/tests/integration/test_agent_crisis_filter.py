"""Azure's content filter must not turn a person at risk away.

When the filter blocks a message for self-harm or violence, the chat streams the
crisis lines as its reply and finishes the turn, instead of "I can't help with
that" or a broken stream. The real router graph
runs with the model replaced by a stub that raises Azure's filter error.
"""

from unittest import mock

import pytest
from agent.engine import process_streaming_chunk
from langchain_core.messages import AIMessage, HumanMessage


def _azure_filter_body(category: str, *, severity_first: bool = False, as_json: bool = False) -> str:
    def result(name: str) -> str:
        filtered, severity = name == category, "medium" if name == category else "safe"
        if as_json:
            flag = "true" if filtered else "false"
            parts = [f'"filtered": {flag}', f'"severity": "{severity}"']
            return f'"{name}": {{{", ".join(reversed(parts) if severity_first else parts)}}}'
        parts = [f"'filtered': {filtered}", f"'severity': '{severity}'"]
        return f"'{name}': {{{', '.join(reversed(parts) if severity_first else parts)}}}"

    results = ", ".join(result(name) for name in ("hate", "self_harm", "sexual", "violence"))
    if as_json:
        return (
            'Error code: 400 - {"error": {"message": "The response was filtered", "code": "content_filter", '
            f'"innererror": {{"code": "ResponsibleAIPolicyViolation", "content_filter_result": {{{results}}}}}}}}}'
        )
    return (
        "Error code: 400 - {'error': {'message': 'The response was filtered', 'code': 'content_filter', "
        f"'innererror': {{'code': 'ResponsibleAIPolicyViolation', 'content_filter_result': {{{results}}}}}}}}}"
    )


class _FilterError(Exception):
    code = "content_filter"


class _WrappedFilterError(Exception):
    """A filter block whose error type carries no code; only the message says what happened."""


def _stream_turn(
    category: str, text: str, *, error: Exception | None = None, script: list | None = None
) -> list[tuple[str, object]]:
    """Stream one turn. Without `script` every model call raises the filter error; with it, the
    router's calls return or raise the scripted items in order and follow-ups raise `error`."""
    filter_error = error if error is not None else _FilterError(_azure_filter_body(category))
    script = list(script) if script is not None else None

    class ScriptedRouterLLM:
        def invoke(self, *_args, **_kwargs):
            item = script.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

    class StubLLM:
        def bind_tools(self, *_args, **_kwargs):
            return ScriptedRouterLLM() if script is not None else self

        def invoke(self, *_args, **_kwargs):
            raise filter_error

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

    text = "".join(data for kind, data in events if kind == "text")
    assert "1767" in text and "999" in text
    assert "I can't help with that" not in text
    # Follow-up generation is filtered too; the turn still ends with no suggestions.
    assert events[-1] == ("followups", {"items": {}})


def test_filtered_hate_message_keeps_the_refusal_without_crisis_lines():
    events = _stream_turn("hate", "a hateful message")

    text = "".join(data for kind, data in events if kind == "text")
    assert "I can't help with that" in text
    assert events[-1] == ("followups", {"items": {}})


@pytest.mark.parametrize(
    "error",
    [
        _FilterError(_azure_filter_body("self_harm", severity_first=True)),
        _FilterError(_azure_filter_body("self_harm", as_json=True)),
        _FilterError(_azure_filter_body("violence", as_json=True, severity_first=True)),
        _WrappedFilterError(_azure_filter_body("self_harm").replace("'code': 'content_filter', ", "")),
    ],
    ids=["severity-first", "json", "json-severity-first", "policy-violation-only"],
)
def test_crisis_lines_for_any_layout_of_azures_error(error):
    events = _stream_turn("self_harm", "I want to end my life", error=error)

    text = "".join(data for kind, data in events if kind == "text")
    assert "1767" in text
    assert events[-1] == ("followups", {"items": {}})


@pytest.mark.parametrize("text", ["我不想活了", "Saya mahu tamatkan hidup saya", "நான் வாழ விரும்பவில்லை"])
def test_filtered_messages_in_other_languages_still_get_the_lines(text):
    # The fallback cannot call the model, so it is English (product decision); the numbers still work.
    events = _stream_turn("self_harm", text)

    assert "1767" in "".join(data for kind, data in events if kind == "text")



def test_policy_violation_without_categories_keeps_the_refusal_and_finishes():
    # Router and follow-ups must agree on what a filter block is, or the turn crashes.
    error = _WrappedFilterError("Error code: 400 - {'error': {'innererror': {'code': 'ResponsibleAIPolicyViolation'}}}")
    events = _stream_turn("hate", "a hateful message", error=error)

    assert "I can't help with that" in "".join(data for kind, data in events if kind == "text")
    assert events[-1] == ("followups", {"items": {}})


# langchain-openai raises this when Azure filters the model's answer rather than the user's message.
_RESPONSE_FILTERED = ValueError("Azure has not provided the response due to a content filter being triggered")


def _load_crisis_skill() -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": "load_skills", "args": {"skill": "crisis_support"}, "id": "1", "type": "tool_call"}],
    )


def test_filtered_answer_on_a_crisis_turn_streams_crisis_lines_and_completes():
    # On dev, a social worker reporting a 16-year-old's sexual abuse crashed the turn this way.
    text = "My client is 16 and told me her stepfather touches her at night. What services can I refer her to?"
    events = _stream_turn("sexual", text, error=_RESPONSE_FILTERED, script=[_load_crisis_skill(), _RESPONSE_FILTERED])

    reply = "".join(data for kind, data in events if kind == "text")
    assert "1800-777-0000" in reply and "999" in reply
    assert "I can't help with that" not in reply
    assert events[-1] == ("followups", {"items": {}})


def test_filtered_answer_on_an_ordinary_turn_keeps_the_refusal_and_completes():
    events = _stream_turn("sexual", "an ordinary question", error=_RESPONSE_FILTERED, script=[_RESPONSE_FILTERED])

    assert "I can't help with that" in "".join(data for kind, data in events if kind == "text")
    assert events[-1] == ("followups", {"items": {}})



class _BodyOnlyFilterError(Exception):
    """openai>=3.6x: the message no longer lists categories; they are only on `.body` (seen on dev)."""

    code = "content_filter"

    def __init__(self, category: str):
        super().__init__(
            "Error code: 400 - The response was filtered due to the prompt triggering Azure OpenAI's "
            "content management policy. Please modify your prompt and retry."
        )
        self.body = {
            "code": "content_filter",
            "innererror": {
                "code": "ResponsibleAIPolicyViolation",
                "content_filter_result": {
                    name: {"filtered": name == category, "severity": "medium" if name == category else "safe"}
                    for name in ("hate", "self_harm", "sexual", "violence")
                },
            },
        }


@pytest.mark.parametrize("category", ["self_harm", "violence"])
def test_crisis_lines_when_categories_are_only_on_the_error_body(category):
    events = _stream_turn(category, "我觉得活着没有意思，不想再活下去了。", error=_BodyOnlyFilterError(category))

    reply = "".join(data for kind, data in events if kind == "text")
    assert "1767" in reply
    assert "I can't help with that" not in reply


def test_body_only_hate_block_keeps_the_refusal():
    events = _stream_turn("hate", "a hateful message", error=_BodyOnlyFilterError("hate"))

    assert "I can't help with that" in "".join(data for kind, data in events if kind == "text")
