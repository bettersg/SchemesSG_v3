"""Whole chat turns with a postal code (#405): the model reads OneMap's town, and the person never sees the note.

Runs the real graph with the same stream modes as production. Only the model, OneMap and the saved chat are replaced.
"""

from unittest import mock

import agent.engine as engine
import pytest
from agent import postal_code
from agent.followup import FollowupSubgraph
from agent.router import RouterAgentGraph
from langchain_core.messages import AIMessage


TOWNS = {"545078": "SENGKANG", "469662": "BEDOK"}


@pytest.fixture
def say(mocker):
    """Send a message in one chat. Returns what the model read after its instructions, and the text the person got."""
    llm, saved = mock.Mock(), {"messages": []}
    llm.invoke.return_value = AIMessage("Here are some centres.")
    mocker.patch("agent.followup.LLMManager")
    mocker.patch.object(RouterAgentGraph, "_build_llm_with_tools", return_value=llm)
    mocker.patch.object(FollowupSubgraph, "followup_bot", lambda _self, _state: {"messages": [AIMessage("{}")]})
    mocker.patch.object(postal_code, "PlanningAreaService").return_value.get_planning_area.side_effect = TOWNS.get
    mocker.patch.object(engine, "FirebaseManager")
    mocker.patch.object(engine, "RouterAgentGraph", return_value=RouterAgentGraph())
    mocker.patch.object(engine, "restore_messages_state", lambda _graph, _session: {"messages": [*saved["messages"]]})

    def send(message):
        events = list(engine.stream_chat_events(message, "session-1"))
        read = llm.invoke.call_args.args[0][1:]
        saved["messages"] = [*read, llm.invoke.return_value]
        return [m.content for m in read], "".join(e["data"]["text"] for e in events if e["type"] == "text")

    return send


def test_the_town_reaches_the_model_after_the_message_but_not_the_person(say):
    read, seen = say("Where is my nearest AAC? I live at 545078")

    assert read == [
        "Where is my nearest AAC? I live at 545078",
        "If 545078 is a postal code, it is in SENGKANG (from OneMap).",
    ]
    assert seen == "Here are some centres."


def test_a_later_message_still_has_the_town_and_a_new_postal_code_gets_its_own(say):
    say("I live at 545078")
    later, _ = say("And free tuition for my grandson?")
    moved, _ = say("I moved to 469662")

    assert "If 545078 is a postal code, it is in SENGKANG (from OneMap)." in later
    assert moved[-2:] == ["I moved to 469662", "If 469662 is a postal code, it is in BEDOK (from OneMap)."]
