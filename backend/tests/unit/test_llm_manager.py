"""Unit tests for per-deployment request parameters.

While gpt-6-luna reasons, Chat Completions rejects function tools and any
temperature but 1, so its preset turns reasoning off; other deployments must
keep sending no reasoning_effort. Every deployment stays on Chat Completions
with tools bound: newer langchain-openai would send gpt-6 models with tools to
the Responses API, which our Azure api-version lacks.
Only the request payload is built; nothing is sent.
"""

from integrations.llm_manager import PRESET_LLM_CONFIGS, LLMManager


def search_schemes(query: str) -> str:
    """Search schemes."""
    return query


def _payload(deployment_name):
    presets = {
        deployment_name: {
            **PRESET_LLM_CONFIGS[deployment_name],
            "endpoint": "https://example.openai.azure.com",
            "api_key": "test-key",
            "api_version": "2024-12-01-preview",
        }
    }
    manager = LLMManager(deployment_name, preset_configs=presets)
    manager.modify_llm(temperature=0.7, max_tokens=1500)
    llm = manager.get_llm()
    bound = llm.bind_tools([search_schemes], parallel_tool_calls=True)
    return llm._get_request_payload([("user", "hi")], **bound.kwargs)


def test_luna_turns_reasoning_off_and_stays_on_chat_completions():
    payload = _payload("gpt-6-luna")

    assert payload["reasoning_effort"] == "none"
    assert payload["temperature"] == 0.7
    assert "messages" in payload and "input" not in payload
    assert payload["tools"][0]["function"]["name"] == "search_schemes"


def test_other_deployments_send_no_reasoning_effort():
    payload = _payload("gpt-5.4-mini")

    assert "reasoning_effort" not in payload
    assert payload["temperature"] == 0.7
    assert "messages" in payload and "input" not in payload
