import json
import re
from time import perf_counter
from typing import Annotated, Any, TypedDict

from integrations import LLMManager, is_content_filter_error
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from langgraph.types import CachePolicy
from utils.latency import log_elapsed
from utils.logging_setup import setup_logging

from .cache import InMemoryCacheWithMaxsize
from .firestore_saver import FirestoreChatSaver
from .followup import FollowupSubgraph, latest_user_message, written_language
from .postal_code import postal_code_note
from .prompts.router import FOLLOW_UP_REMINDER, REPLY_LANGUAGE_REMINDER, ROUTER_AGENT_SYSTEM_TEMPLATE
from .tools import (
    duckduckgo_web_search_tool,
    fetch_webpage_tool,
    filter_rerank_by_directive_tool,
    load_skills_tool,
    retrieve_schemes_by_ids_tool,
    search_schemes_tool,
)
from .tools.load_skill import CRISIS_LINES_TEXT
from .unanswered_tool_calls import answer_unanswered_tool_calls


logger = setup_logging()
MODEL_NAME = "gpt-6-luna"
DEFAULT_TEMPERATURE = 0.7
DEFAULT_MAX_COMPLETION_TOKENS = 1500

# Shown when Azure OpenAI's content filter blocks the prompt or the response
# (hate, sexual, violence, self-harm). Kept calm and redirecting, not preachy.
CONTENT_FILTER_REFUSAL = (
    "I can't help with that, but I'm here to help you find support schemes. "
    "What kind of assistance are you looking for?"
)

# Shown instead of the refusal when the filter blocked self-harm or violence:
# the person may be at risk, so they get crisis lines, not "I can't help".
CRISIS_FILTER_REPLY = (
    "It sounds like you may be going through something very hard, and you don't have to face it "
    "alone. Please reach out to one of these lines:\n"
    + CRISIS_LINES_TEXT
    + "\n\nIf you or someone else is in immediate danger, call 999 or 995 now. "
    "I'm also here to help you find support schemes whenever you're ready."
)
# Azure reports per-category results in the error body, e.g.
# 'self_harm': {'filtered': True, 'severity': 'medium'}. Older openai clients put the body in the
# message; newer ones (the deployed requirements.txt) only on err.body, so search both.
_CRISIS_FILTER_PATTERN = re.compile(
    r"""["'](?:self_harm|violence)["']\s*:\s*\{[^}]*["']filtered["']\s*:\s*true""",
    re.IGNORECASE,
)


def _crisis_skill_loaded_this_turn(messages: list) -> bool:
    """Whether load_skills returned crisis_support since the user's latest message."""
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            return False
        if getattr(message, "name", None) == "load_skills" and "crisis_support" in str(message.content):
            return True
    return False


def _chooses_after_a_search(messages: list) -> bool:
    """Whether the next step picks a tool for a message sent after a search. Loading the crisis guide doesn't end that."""
    latest = max((i for i, message in enumerate(messages) if isinstance(message, HumanMessage)), default=0)
    used = {message.name for message in messages[latest:] if message.type == "tool"}
    return any(message.name == "search_schemes" for message in messages[:latest]) and (
        not used or (used == {"load_skills"} and _crisis_skill_loaded_this_turn(messages))
    )


class RouterAgentState(TypedDict):
    messages: Annotated[list[AIMessage | HumanMessage | SystemMessage], add_messages]


class RouterAgentGraph:
    """Main agent graph that encapsulates the full agent loop with tools and follow-up logic."""

    def __init__(self, *, firestore_client: Any | None = None, cache_maxsize: int = 1000):
        self._tools = [
            search_schemes_tool,
            filter_rerank_by_directive_tool,
            retrieve_schemes_by_ids_tool,
            duckduckgo_web_search_tool,
            fetch_webpage_tool,
            load_skills_tool,
        ]
        self._checkpointer = FirestoreChatSaver(client=firestore_client) if firestore_client is not None else None
        self._cache = InMemoryCacheWithMaxsize(maxsize=cache_maxsize)
        self.graph = self._build_graph()

    @staticmethod
    def initial_state() -> RouterAgentState:
        return {
            "messages": [],
        }

    def _build_llm_with_tools(self):
        llm_loader = LLMManager(MODEL_NAME)
        llm_loader.modify_llm(
            **{
                "temperature": DEFAULT_TEMPERATURE,
                "max_tokens": DEFAULT_MAX_COMPLETION_TOKENS,
            }
        )
        llm = llm_loader.get_llm()
        return llm.bind_tools(self._tools, parallel_tool_calls=True)

    def call_chat_llm(self, state: RouterAgentState, config: RunnableConfig | None = None) -> dict[str, Any]:
        llm_with_tools = self._build_llm_with_tools()
        all_messages = answer_unanswered_tool_calls(state.get("messages", []))
        trace_id = (config or {}).get("configurable", {}).get("thread_id")
        stage = "routing_model_call"
        for message in reversed(all_messages):
            if isinstance(message, HumanMessage):
                break
            if getattr(message, "type", "") == "tool":
                stage = "answer_model_call"
                break
        prompt = [SystemMessage(ROUTER_AGENT_SYSTEM_TEMPLATE)] + all_messages
        if _chooses_after_a_search(all_messages):
            # Late in a chat the instructions above lost to the history: narrowing ran a new search (#558).
            prompt.append(SystemMessage(FOLLOW_UP_REMINDER))
        language = written_language(latest_user_message(state))
        if language:
            # Last in the prompt so it outweighs the history and tool results,
            # whose scheme data is often in another language.
            prompt.append(SystemMessage(REPLY_LANGUAGE_REMINDER.format(language=language)))
        started_at = perf_counter()
        try:
            response = llm_with_tools.invoke(prompt)
        except Exception as err:
            # Azure OpenAI blocks disallowed prompts/responses (hate, sexual,
            # etc.) with a content_filter error. Turn that into a calm refusal
            # so the stream ends cleanly instead of hanging on an exception.
            if is_content_filter_error(err):
                # A blocked message about self-harm or violence, or a blocked answer on a turn
                # already in crisis mode (Azure then names no category).
                blocked = f"{err} {getattr(err, 'body', '')}"
                if _CRISIS_FILTER_PATTERN.search(blocked) or _crisis_skill_loaded_this_turn(all_messages):
                    logger.info("Content filter blocked self-harm or violence; returning crisis lines")
                    return {"messages": [AIMessage(content=CRISIS_FILTER_REPLY)]}
                logger.info("Content filter triggered; returning safe refusal")
                return {"messages": [AIMessage(content=CONTENT_FILTER_REFUSAL)]}
            raise RuntimeError(f"LLM invocation failed: {err}") from err
        finally:
            log_elapsed(logger, trace_id, stage, started_at)

        return {"messages": [response]}

    @staticmethod
    def _route_after_agent(state: RouterAgentState) -> str:
        last = state.get("messages", [])[-1] if state.get("messages") else None
        tool_calls = getattr(last, "tool_calls", None)
        if isinstance(tool_calls, list) and tool_calls:
            return "tools"
        return "followup_subgraph"

    def _build_graph(self):
        from langgraph.config import get_stream_writer

        followup_subgraph = FollowupSubgraph().get_subgraph()

        def run_followup(state, config: RunnableConfig | None = None) -> dict[str, Any]:
            started_at = perf_counter()
            result = followup_subgraph.invoke(state)
            trace_id = (config or {}).get("configurable", {}).get("thread_id")
            log_elapsed(logger, trace_id, "followup_generation", started_at)
            try:
                writer = get_stream_writer()
                writer(
                    {
                        "type": "followups",
                        "data": {
                            "items": json.loads(result["messages"][-1].content) if result.get("messages") else {}
                        },
                    },
                )
            except RuntimeError:
                # Some execution paths run outside a stream-writer context.
                pass
            followup_message = result["messages"][-1] if isinstance(result, dict) and result.get("messages") else None
            if followup_message is None:
                return {"followup_result": {"messages": []}}
            return {"followup_result": {"messages": [followup_message]}}

        builder = StateGraph(RouterAgentState)
        builder.add_node("postal_code", lambda state: {"messages": postal_code_note(latest_user_message(state))})
        builder.add_node("agent", self.call_chat_llm, cache_policy=CachePolicy())
        builder.add_node("tools", ToolNode(self._tools))
        builder.add_node("followup_subgraph", run_followup)

        builder.add_edge(START, "postal_code")
        builder.add_edge("postal_code", "agent")
        builder.add_conditional_edges(
            "agent",
            self._route_after_agent,
            {
                "tools": "tools",
                "followup_subgraph": "followup_subgraph",
            },
        )
        builder.add_edge("tools", "agent")
        builder.add_edge("followup_subgraph", END)
        return builder.compile(checkpointer=self._checkpointer, cache=self._cache)
