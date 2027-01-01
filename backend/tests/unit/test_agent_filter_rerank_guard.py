from types import SimpleNamespace

import pytest
from agent.tools.filter_rerank import filter_rerank_by_directive
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage


def _tool_call(name: str, call_id: str) -> dict:
    return {"name": name, "args": {}, "id": call_id, "type": "tool_call"}


def test_filter_is_blocked_after_search_in_the_same_turn(mocker):
    retrieve = mocker.patch("agent.tools.filter_rerank._retrieve_search_results_by_doc_id")
    runtime = SimpleNamespace(
        state={
            "messages": [
                HumanMessage(content="Find family support; only show the top 10"),
                AIMessage(
                    content="",
                    tool_calls=[
                        _tool_call("search_schemes", "search-1"),
                        _tool_call("filter_rerank_by_directive", "filter-1"),
                    ],
                ),
            ]
        }
    )

    result = filter_rerank_by_directive("doc-1", "Keep the top 10", runtime=runtime)

    assert result == {"error": "Fresh search results cannot be filtered in the same turn."}
    retrieve.assert_not_called()


def test_filter_is_allowed_for_a_later_user_refinement(mocker):
    schemes = [{"scheme": f"Scheme {index}"} for index in range(20)]
    mocker.patch("agent.tools.filter_rerank._retrieve_search_results_by_doc_id", return_value=schemes)
    mocker.patch(
        "agent.tools.filter_rerank._filter_rerank",
        return_value={"indices": list(range(10)), "llm_response": "[0,1,2,3,4,5,6,7,8,9]"},
    )
    mocker.patch("agent.tools.filter_rerank._save_filtered_reranked_schemes", return_value="filtered-1")
    writer = mocker.patch("agent.tools.filter_rerank.get_stream_writer").return_value
    runtime = SimpleNamespace(
        state={
            "messages": [
                HumanMessage(content="Find family support"),
                AIMessage(content="", tool_calls=[_tool_call("search_schemes", "search-1")]),
                ToolMessage(content="results", tool_call_id="search-1"),
                HumanMessage(content="I only want the top 10"),
                AIMessage(content="", tool_calls=[_tool_call("filter_rerank_by_directive", "filter-1")]),
            ]
        }
    )

    result = filter_rerank_by_directive("doc-1", "Keep the top 10", runtime=runtime)

    assert len(result["schemes"]) == 10
    assert any(call.args[0].get("type") == "schemes_update" for call in writer.call_args_list)


@pytest.fixture
def narrow(fake_firestore, fake_firebase_manager, mocker):
    """Narrow a saved list. The model's pick is given; its prompt and the cards the chat shows come back."""
    fake_firestore.seed(
        "llmQuery", "search-1", {"schemes_response": [{"scheme": name} for name in ("Food", "Rent", "Care", "School")]}
    )
    events = []
    mocker.patch("agent.tools.filter_rerank.FirebaseManager", return_value=fake_firebase_manager)
    mocker.patch("agent.tools.filter_rerank.get_stream_writer", return_value=events.append)
    llm = mocker.patch("agent.tools.filter_rerank.LLMManager").return_value.get_llm.return_value

    def narrow(doc_id, picked):
        events.clear()
        llm.invoke.return_value = AIMessage(content=picked)
        result = filter_rerank_by_directive(doc_id, "Keep the best")
        cards = [s["scheme"] for e in events if e["type"] == "schemes_update" for s in e["data"]["schemes"]]
        return result, llm.invoke.call_args.args[0], cards

    return narrow


def test_a_shortlist_can_be_narrowed_again(narrow):
    shortlist, _, cards = narrow("search-1", "[3, 1, 2]")
    assert cards == ["School", "Rent", "Care"]

    again, _, cards = narrow(shortlist["filtered_reranked_doc_id"], "[2, 0]")
    assert cards == ["Care", "School"]
    assert [scheme["scheme"] for scheme in again["schemes"]] == cards


def test_the_model_sees_each_scheme_with_the_number_that_picks_it(narrow):
    _, prompt, _ = narrow("search-1", "[0]")

    for number, name in enumerate(("Food", "Rent", "Care", "School")):
        assert f'{number}: {{"scheme": "{name}"}}' in prompt.splitlines()
        assert narrow("search-1", f"[{number}]")[2] == [name]


def test_a_scheme_picked_twice_gets_one_card(narrow):
    _, _, cards = narrow("search-1", "[2, 2, 0]")
    assert cards == ["Care", "Food"]
