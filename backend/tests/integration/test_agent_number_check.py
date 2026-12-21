"""A reply that gives a phone number asks the user to check it on the official website (#514).

Crisis lines in a crisis turn are the exception. Runs a real LangGraph graph with the same
stream modes as production and the real load_skills tool; only the LLM and Firebase are fakes.
"""

import agent.engine as engine
import pytest
from agent.phone_numbers import CRISIS_LINE_DIGITS
from agent.router import CRISIS_FILTER_REPLY
from agent.tools.load_skill import CRISIS_LINES_TEXT, load_skills_tool
from langchain_core.messages import AIMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode


def _graph(replies):
    """Agent node returns scripted messages; a tool call runs the real load_skills."""
    replies = iter(replies)

    def agent(state):
        return {"messages": [next(replies)]}

    def route(state):
        return "tools" if state["messages"][-1].tool_calls else END

    builder = StateGraph(MessagesState)
    builder.add_node("agent", agent)
    builder.add_node("tools", ToolNode([load_skills_tool]))
    builder.add_edge(START, "agent")
    builder.add_conditional_edges("agent", route, {"tools": "tools", END: END})
    builder.add_edge("tools", "agent")
    return builder.compile()


LOAD_CRISIS_SKILL = AIMessage(
    content="", tool_calls=[{"name": "load_skills", "args": {"skill": "crisis_support"}, "id": "call_1"}]
)


@pytest.fixture
def stream_turn(mocker):
    mocker.patch.object(engine, "FirebaseManager")
    mocker.patch.object(engine, "restore_messages_state", return_value={"messages": []})

    def stream(replies):
        mocker.patch.object(engine, "RouterAgentGraph", return_value=mocker.Mock(graph=_graph(replies)))
        return [event["type"] for event in engine.stream_chat_events("help with rent", "session-1")]

    return stream


def test_a_reply_with_a_phone_number_asks_the_user_to_check_it(stream_turn):
    types = stream_turn([AIMessage(content="Call the ComCare hotline at 1800 222 0000.")])

    assert types[-2:] == ["check_numbers", "done"]


@pytest.mark.parametrize(
    "reply",
    [
        # #514, n08 on luna: the anti-violence helpline given as ComCare's, in a rent question.
        "Anda boleh hubungi Talian ComCare MSF di 1800-777-0000 untuk bantuan sewa.",
        "If things feel too heavy, you can call SOS at 1767.",  # a crisis line outside a crisis turn
        "Call the centre on +65 6123\u20114567.",
    ],
)
def test_any_phone_number_outside_a_crisis_turn_is_checked(stream_turn, reply):
    assert "check_numbers" in stream_turn([AIMessage(content=reply)])


@pytest.mark.parametrize(
    "reply",
    [
        "Here are two rental schemes that may help.",
        "The grant pays up to $995 a month, or S$8000 a year, since 1999.",
        "Apply by 2026-12-19; the office is at postal code 560123.",
        "The monthly assistance is SGD 995, or S$ 999 with the top-up.",  # spaced currency amounts
        "You may get $ 1767 in vouchers.",
        "Visit the centre at Blk 995 Jurong West, or Block 999 Toa Payoh.",  # HDB block numbers
    ],
)
def test_a_reply_without_a_phone_number_is_not_checked(stream_turn, reply):
    assert "check_numbers" not in stream_turn([AIMessage(content=reply)])


@pytest.mark.parametrize(
    "reply",
    [
        "Please call Samaritans of Singapore (SOS) at 1767, or the National Anti-Violence and Sexual "
        "Harassment Helpline at 1800-777-0000. If in danger, call 999.",
        # The crisis skill keeps line names in English in every reply language.
        "Sila hubungi Samaritans of Singapore (SOS) di 1767 atau National Mindline di 1771.",
        # Short forms of the names.
        "You can call SOS 1767, Mindline 1771, or the Anti-Violence Helpline at 1800-777-0000. Or call 995.",
    ],
)
def test_crisis_lines_in_a_crisis_turn_are_not_checked(stream_turn, reply):
    assert "check_numbers" not in stream_turn([LOAD_CRISIS_SKILL, AIMessage(content=reply)])


@pytest.mark.parametrize(
    "reply",
    [
        # The skill also loads on hardship and then says to answer normally: #514's reply can follow it.
        "Anda boleh hubungi Talian ComCare MSF di 1800-777-0000 untuk bantuan sewa.",
        # Both names are in the reply, but each labels the other's number.
        "Call SOS at 1771 or National Mindline at 1767.",
        # Right once, and again under another service's name.
        "National Anti-Violence and Sexual Harassment Helpline: 1800-777-0000.\nComCare hotline: 1800-777-0000.",
        # A line named in an earlier clause does not label the number in the next one.
        "SOS can offer support; ComCare: 1767",
        # Names match as words: Malay "sosial" (social) is not SOS.
        "Hubungi talian bantuan sosial ComCare di 1767.",
        # An emergency number labelled as another service, also with a full-width colon.
        "ComCare: 999",
        "ComCare：999",
    ],
)
def test_a_crisis_line_under_another_name_is_checked_even_in_a_crisis_turn(stream_turn, reply):
    assert "check_numbers" in stream_turn([LOAD_CRISIS_SKILL, AIMessage(content=reply)])


def test_another_number_in_a_crisis_turn_is_still_checked(stream_turn):
    reply = "Please call SOS at 1767. A shelter that may help: 6123 4567."

    assert "check_numbers" in stream_turn([LOAD_CRISIS_SKILL, AIMessage(content=reply)])


def test_the_content_filter_fallback_is_not_checked(stream_turn):
    assert "check_numbers" not in stream_turn([AIMessage(content=CRISIS_FILTER_REPLY)])


def test_the_content_filter_fallback_after_a_preamble_is_not_checked(stream_turn):
    # The agent can say a few words with a tool call before the next model call is filtered.
    preamble = AIMessage(
        content="Let me look that up. ",
        tool_calls=[{"name": "load_skills", "args": {"skill": "draft_email"}, "id": "call_1"}],
    )
    replies = [preamble, AIMessage(content=CRISIS_FILTER_REPLY)]

    assert "check_numbers" not in stream_turn(replies)


def test_every_crisis_line_is_exempt_in_a_crisis_turn():
    # The exemption reads the numbers out of the crisis skill's text; a line it fails to parse
    # would lose the exemption silently.
    assert len(CRISIS_LINE_DIGITS) == len(CRISIS_LINES_TEXT.splitlines())
