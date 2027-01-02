"""A whole chat turn with a postal code (#405): the model reads OneMap's town, and the person never sees the note.

Runs the real graph with the same stream modes as production. Only the model, OneMap and Firebase are replaced.
"""

from unittest import mock

import agent.engine as engine
from agent import postal_code
from agent.followup import FollowupSubgraph
from agent.router import RouterAgentGraph
from langchain_core.messages import AIMessage


def test_the_town_reaches_the_model_after_the_message_but_not_the_person(mocker):
    llm = mock.Mock()
    llm.invoke.return_value = AIMessage("Here are centres in Sengkang.")
    mocker.patch.object(RouterAgentGraph, "_build_llm_with_tools", return_value=llm)
    mocker.patch("agent.followup.LLMManager")
    mocker.patch.object(FollowupSubgraph, "followup_bot", lambda _self, _state: {"messages": [AIMessage("{}")]})
    mocker.patch.object(postal_code, "PlanningAreaService").return_value.get_planning_area.return_value = "SENGKANG"
    mocker.patch.object(engine, "FirebaseManager")
    mocker.patch.object(engine, "RouterAgentGraph", return_value=RouterAgentGraph())
    mocker.patch.object(engine, "restore_messages_state", return_value={"messages": []})

    events = list(engine.stream_chat_events("Where is my nearest AAC? I live at 545078", "session-1"))

    prompt = [message.content for message in llm.invoke.call_args.args[0]]
    assert prompt[1:] == ["Where is my nearest AAC? I live at 545078", "OneMap lists postal code 545078 in SENGKANG."]
    assert "".join(e["data"]["text"] for e in events if e["type"] == "text") == "Here are centres in Sengkang."
