"""Unit tests for the reminder that helps chat narrow the schemes it found instead of searching again (#558).

Behaviour under test: the model gets it last, when it picks a tool for a message sent after a search. Model calls are
replaced; only what the model receives is checked.
"""

from unittest import mock

from agent.prompts.router import FOLLOW_UP_REMINDER
from agent.router import RouterAgentGraph
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage


def _call(name, call_id):
    return AIMessage("", tool_calls=[{"name": name, "args": {}, "id": call_id}])


SEARCHED = [
    HumanMessage("I need help with childcare fees."),
    _call("search_schemes", "1"),
    ToolMessage("36 schemes", tool_call_id="1", name="search_schemes"),
    AIMessage("Here are some schemes."),
]


def _notes(messages):
    """The instructions the model gets after the conversation."""
    graph = RouterAgentGraph.__new__(RouterAgentGraph)
    llm = mock.Mock()
    llm.invoke.return_value = AIMessage("reply")
    graph._build_llm_with_tools = lambda: llm
    graph.call_chat_llm({"messages": messages})
    return [m.content for m in llm.invoke.call_args.args[0][1:] if isinstance(m, SystemMessage)]


def test_a_message_after_a_search_gets_the_reminder_however_late_it_is():
    later = [
        *SEARCHED,
        HumanMessage("Is there a deadline?"),
        AIMessage("No."),
        HumanMessage("Only for children below 3"),
    ]

    assert _notes(later) == [FOLLOW_UP_REMINDER]


def test_the_language_instruction_still_comes_last():
    notes = _notes([*SEARCHED, HumanMessage("只要给三岁以下孩子的")])

    assert notes[0] == FOLLOW_UP_REMINDER
    assert "entire reply in Chinese" in notes[-1]


def test_a_first_message_and_the_answer_after_a_tool_get_no_reminder():
    answering = [
        *SEARCHED,
        HumanMessage("Only for children below 3"),
        _call("filter_rerank_by_directive", "2"),
        ToolMessage("2 schemes", tool_call_id="2", name="filter_rerank_by_directive"),
    ]

    assert _notes([HumanMessage("I need help with childcare fees.")]) == []
    assert _notes(answering) == []


def _after_a_guide(message, skill):
    return [
        *SEARCHED,
        HumanMessage(message),
        _call("load_skills", "2"),
        ToolMessage(f'{{"skill": "{skill}"}}', tool_call_id="2", name="load_skills"),
    ]


def test_the_crisis_guide_keeps_the_reminder_until_chat_has_searched():
    # Someone stressed who wanted to talk got helplines, but still saw the food schemes they asked about before.
    guided = _after_a_guide("I'm so stressed, I need to talk to someone", "crisis_support")
    searched = [*guided, _call("search_schemes", "3"), ToolMessage("9", tool_call_id="3", name="search_schemes")]

    assert _notes(guided) == [FOLLOW_UP_REMINDER]
    assert _notes(searched) == []


def test_writing_an_email_gets_no_reminder():
    # With it, chat narrowed the list to the one scheme the email was for.
    assert _notes(_after_a_guide("Help me write to the first one", "draft_email")) == []
