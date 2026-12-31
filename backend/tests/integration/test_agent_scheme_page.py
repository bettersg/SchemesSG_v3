"""A message sent from a scheme's page reaches the model with that scheme's record.

"Similar to this but higher subsidies" says nothing on its own. Runs the real router graph
over the fake Firestore; only the models and the vector search are stubs.
"""

import json
from datetime import datetime, timezone

import agent.engine as engine
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from tests.fakes import FakeFirestore


QUESTION = "similar to this but higher subsidies"
TAXI = {
    "scheme": "Taxi Subsidy Scheme",
    "agency": "SG Enable",
    "description": "Means-tested subsidies for taxi travel.",
    "eligibility": 'Income of $3,600 and below [1](https://enablingguide.sg/tss "Taxi Subsidy Scheme")',
    "last_scraped_update": datetime(2025, 9, 1, tzinfo=timezone.utc),
    "approved_by": "reviewer@example.com",
}


@pytest.fixture
def chat(mocker):
    """`chat.send(...)` runs one turn. `chat.prompts` is what the model received on each call."""
    firestore = FakeFirestore()
    firestore.seed("schemes", "taxi", TAXI)
    firestore.seed("schemes", "closed", {"scheme": "Closed Scheme", "status": "inactive"})
    mocker.patch.object(engine, "FirebaseManager", return_value=mocker.Mock(firestore_client=firestore))

    class Chat:
        def __init__(self):
            self.firestore, self.prompts, self.replies = firestore, [], []

        def send(self, text, **kwargs):
            return list(engine.stream_chat_events(text, "session-1", **kwargs))

    chat = Chat()

    def invoke(prompt, *_args, **_kwargs):
        chat.prompts.append(prompt[1:])  # without the system prompt
        return chat.replies.pop(0) if chat.replies else AIMessage(content="Here are some.")

    router_llm = mocker.Mock()
    router_llm.bind_tools.return_value.invoke.side_effect = invoke
    mocker.patch("agent.router.LLMManager").return_value.get_llm.return_value = router_llm
    followup_llm = mocker.Mock()
    followup_llm.invoke.return_value = AIMessage(content="{}")
    mocker.patch("agent.followup.LLMManager").return_value.get_llm.return_value = followup_llm
    return chat


def test_the_model_reads_the_schemes_public_record_before_the_message(chat):
    events = chat.send(QUESTION, scheme_id="taxi")

    lookup, record, message = chat.prompts[0]
    assert isinstance(message, HumanMessage) and message.content == QUESTION
    assert isinstance(record, ToolMessage) and record.tool_call_id == lookup.tool_calls[0]["id"]
    content = json.loads(record.content)
    assert content["opened_from_scheme_page"] is True
    assert content["schemes"][0]["scheme"] == "Taxi Subsidy Scheme"
    assert content["schemes"][0]["eligibility"] == "Income of $3,600 and below"
    assert "reviewer@example.com" not in record.content
    # The record is for the model. The visitor sees only the answer.
    assert [event["data"]["text"] for event in events if event["type"] == "text"] == ["Here are some."]


def test_later_turns_still_know_the_scheme(chat):
    chat.send(QUESTION, scheme_id="taxi")
    chat.send("which of them is easiest to get?")

    assert any(
        isinstance(message, ToolMessage) and "Taxi Subsidy Scheme" in message.content for message in chat.prompts[-1]
    )
    assert chat.prompts[-1][-1].content == "which of them is easiest to get?"


def test_the_search_leaves_out_the_scheme_the_visitor_came_from_for_that_turn_only(chat, mocker):
    mocker.patch("agent.tools.search.FirebaseManager")
    search = mocker.patch("agent.tools.search.QueryHandler").return_value.predict_for_agent
    search.return_value = {"data": []}

    def ask_to_search(call_id):
        return AIMessage(
            content="", tool_calls=[{"name": "search_schemes", "args": {"queries": ["transport"]}, "id": call_id}]
        )

    chat.replies[:] = [ask_to_search("call-1"), AIMessage(content="Here."), ask_to_search("call-2")]
    chat.send(QUESTION, scheme_id="taxi")
    chat.send("show me all transport schemes")

    assert [call.args[0].exclude_scheme_id for call in search.call_args_list] == ["taxi", None]


@pytest.mark.parametrize("scheme_id", ["", "unknown", "closed", "taxi/private/notes"])
def test_a_scheme_that_cannot_be_named_leaves_the_message_as_it_is(chat, scheme_id):
    chat.firestore.seed("schemes/taxi/private", "notes", {"scheme": "Not public"})

    events = chat.send(QUESTION, scheme_id=scheme_id)

    assert [message.content for message in chat.prompts[0]] == [QUESTION]
    assert events[-1]["type"] == "done"


def test_a_failed_read_does_not_fail_the_turn(chat, mocker):
    mocker.patch("agent.scheme_page.fetch_schemes_by_ids", side_effect=RuntimeError("Firestore is down"))

    events = chat.send(QUESTION, scheme_id="taxi")

    assert [message.content for message in chat.prompts[0]] == [QUESTION]
    assert events[-1]["type"] == "done"
