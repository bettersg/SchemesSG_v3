"""Unit tests for keeping the reply and its suggestions in the user's language.

Behaviour under test: a Tamil or Chinese message ends the prompt with an
instruction to answer in that language, and follow-up suggestions in a script
the user never typed are replaced by the English defaults. Model calls are
replaced; only what the model receives and what the turn returns are checked.
"""

import json
from types import SimpleNamespace
from unittest import mock

import pytest
from agent.followup import FollowupSubgraph
from agent.prompts.followup import DEFAULT_FOLLOWUP_KV
from agent.router import RouterAgentGraph
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage


TAMIL_QUESTION = "என் அம்மாவின் மருத்துவச் செலவுக்கு உதவி வேண்டும்."
CHINESE_SCHEME_DATA = "社区服务中心 为家庭提供托儿和辅导服务。"


def _router_prompt(messages):
    graph = RouterAgentGraph.__new__(RouterAgentGraph)
    llm = mock.Mock()
    llm.invoke.return_value = AIMessage(content="reply")
    graph._build_llm_with_tools = lambda: llm
    result = graph.call_chat_llm({"messages": messages})
    return llm.invoke.call_args.args[0], result, llm.invoke.return_value


@pytest.mark.parametrize(
    ("latest", "language"),
    [
        (TAMIL_QUESTION, "Tamil"),
        ("Household Support Scheme 的申请条件是什么？", "Chinese"),
        ("你好", "Chinese"),
        ("Support Scheme உதவி எப்படி பெறுவது?", "Tamil"),
    ],
)
def test_tamil_or_chinese_message_ends_the_prompt_with_a_language_instruction(latest, language):
    messages = [
        HumanMessage(content=latest),
        AIMessage(content="", tool_calls=[{"name": "search_schemes", "args": {}, "id": "call-1"}]),
        ToolMessage(content=CHINESE_SCHEME_DATA, tool_call_id="call-1"),
    ]
    history = list(messages)

    prompt, result, reply = _router_prompt(messages)

    assert isinstance(prompt[-1], SystemMessage)
    assert f"entire reply in {language}" in prompt[-1].content
    assert prompt[1:-1] == messages
    # The instruction is prompt-only: the history and the node's update hold no trace of it.
    assert messages == history
    assert result == {"messages": [reply]}


def test_an_explicit_language_request_overrides_the_instruction():
    prompt, _, _ = _router_prompt([HumanMessage(content=TAMIL_QUESTION)])

    assert "asked in this conversation for replies in a specific language" in prompt[-1].content
    assert "does not count as such a request" in prompt[-1].content
    assert "if the user asks for replies in a specific language" in prompt[0].content


@pytest.mark.parametrize(
    "latest",
    [
        "I need help with my mother's medical costs",
        "Saya perlukan bantuan",
        "hello",
        "Can I apply for 援助计划? I am 70.",
        "Does the உதவித் திட்டம் cover my mother's hospital bills?",
    ],
)
def test_latin_script_message_prompt_is_unchanged(latest):
    messages = [HumanMessage(content=latest)]

    prompt, _, _ = _router_prompt(messages)

    assert prompt[1:] == messages


def _message(kind, content):
    return SimpleNamespace(type=kind, content=content)


def _suggestions(chat, model_output):
    subgraph = FollowupSubgraph.__new__(FollowupSubgraph)
    subgraph.llm = mock.Mock()
    subgraph.llm.invoke.return_value = AIMessage(content=json.dumps(model_output, ensure_ascii=False))
    state = {"messages": chat, "current_results_json": ""}
    return json.loads(subgraph.followup_bot(state)["messages"][0].content)


ENGLISH_CHAT_ENDING_IN_HELLO = [
    _message("human", "I need support for my family or children"),
    _message("ai", "Here are 181 schemes, including a community family service centre."),
    _message("human", "hello"),
]


def test_chinese_suggestions_in_an_english_chat_fall_back_to_the_defaults():
    chinese = {"继续筛选": "继续筛选援助计划", "查看资助": "查看资助详情", "找托育补助": "寻找托育补助"}

    assert _suggestions(ENGLISH_CHAT_ENDING_IN_HELLO, chinese) == DEFAULT_FOLLOWUP_KV


def test_english_suggestions_in_an_english_chat_are_kept():
    english = {"Compare schemes": "Compare childcare schemes by benefits"}

    assert _suggestions(ENGLISH_CHAT_ENDING_IN_HELLO, english) == english


@pytest.mark.parametrize(
    ("chat", "suggestions"),
    [
        ([_message("human", "我需要医疗援助")], {"比较方案": "比较这些援助计划的补助"}),
        ([_message("human", TAMIL_QUESTION)], {"ஒப்பிடவும்": "திட்டங்களை ஒப்பிடவும்"}),
        ([_message("human", "Household Support Scheme 的申请条件是什么？")], {"比较方案": "比较这些援助计划的补助"}),
        ([_message("human", "我需要医疗援助"), _message("human", "ok")], {"比较方案": "比较这些援助计划的补助"}),
    ],
)
def test_suggestions_in_a_script_the_user_typed_are_kept(chat, suggestions):
    assert _suggestions(chat, suggestions) == suggestions
