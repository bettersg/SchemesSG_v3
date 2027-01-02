from time import perf_counter
from typing import Any, Iterator

from integrations import FirebaseManager
from langchain_core.messages import AIMessage, HumanMessage
from loguru import logger
from utils.latency import log_elapsed

from . import telemetry
from .event_type import AgentStreamEventType
from .phone_numbers import needs_number_check
from .postal_code import postal_code_note
from .router import CRISIS_FILTER_REPLY, MODEL_NAME, RouterAgentGraph, _crisis_skill_loaded_this_turn
from .scheme_page import scheme_page_messages


_FIRST_TURN = True
# The function times out at 60s and Cloud Run then cuts the stream with no record.
# Give up first, so the turn is recorded as error.type timeout.
TURN_DEADLINE_S = 50
# Once the answer has started, it gets until just before that cut, so an answer the user is
# reading is not thrown away at 50s (#528). Past it with the answer done, follow-ups are skipped.
ANSWER_DEADLINE_S = 57


def _finishes_the_answer(chunk: Any) -> bool:
    """Whether a node just returned the answer: an AI message with text and no tool calls."""
    if not (isinstance(chunk, dict) and chunk.get("type") == "updates"):
        return False
    for update in (chunk.get("data") or {}).values():
        messages = update.get("messages") if isinstance(update, dict) else None
        if any(isinstance(m, AIMessage) and m.content and not m.tool_calls for m in messages or []):
            return True
    return False


def restore_messages_state(graph: Any, thread_id: str) -> dict[str, Any]:
    """Restore persisted messages for the thread."""

    snapshot = graph.get_state(config={"configurable": {"thread_id": thread_id}})
    values = getattr(snapshot, "values", {}) if snapshot is not None else {}
    values = values if isinstance(values, dict) else {}

    messages = values.get("messages", [])
    if not isinstance(messages, list):
        messages = []

    return {
        "messages": messages,
    }


def process_streaming_chunk(chunk: dict) -> dict:
    if isinstance(chunk, dict) and chunk.get("type") == "messages":
        data = chunk.get("data")

        if not isinstance(data, tuple) or not data:
            return {}
        metadata = data[1]
        if metadata.get("langgraph_node") == "tools":
            return {}
        message = data[0]
        content = getattr(message, "content", "")
        if isinstance(content, list):
            parts: list[str] = []
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    parts.append(part["text"])
                elif isinstance(part, str):
                    parts.append(part)
            content = "\n".join(parts)

        if content:
            return {"type": AgentStreamEventType.TEXT, "data": {"text": content}}

    return {}


def stream_chat_events(input_text: str, session_id: str, scheme_id: str = "") -> Iterator[dict[str, Any]]:
    """Sync generator that streams events from the graph.

    `scheme_id` is the scheme whose page the message was sent from, if any.

    Yields dicts shaped like: {"type": "text", "data": {...}} or {"type": "custom", "data": ...}
    """
    global _FIRST_TURN

    turn_started_at = perf_counter()
    # Recorded before any work, so the SLO counts turns that die without an end record.
    telemetry.emit_turn_start(session_id=session_id, model=MODEL_NAME)
    first_turn = _FIRST_TURN
    _FIRST_TURN = False
    completed = False
    turn: dict[str, Any] = {
        "outcome": "abandoned",
        "error_type": None,
        "ttft_ms": None,
        "llm_calls": 0,
        "tool_calls": 0,
        "tool_errors": 0,
        "input_tokens": 0,
        "output_tokens": 0,
    }
    reply_parts: list[str] = []
    crisis_turn = False
    try:
        started_at = perf_counter()
        firebase_manager = FirebaseManager()
        main_agent_graph = RouterAgentGraph(firestore_client=firebase_manager.firestore_client)
        graph = main_agent_graph.graph
        log_elapsed(logger, session_id, "request_setup", started_at, first_turn_in_process=first_turn)

        started_at = perf_counter()
        demo_state = restore_messages_state(graph, session_id)
        log_elapsed(logger, session_id, "checkpoint_restore", started_at)
        demo_state["messages"] += scheme_page_messages(firebase_manager, scheme_id)
        demo_state["messages"].append(HumanMessage(content=input_text))
        demo_state["messages"] += postal_code_note(input_text)
        answered = False
        for chunk in graph.stream(
            demo_state,
            config={"configurable": {"thread_id": session_id, "opened_scheme_id": scheme_id}},
            stream_mode=["messages", "custom", "updates"],
            version="v2",
        ):
            # shortcut: checked between chunks, so one LLM or tool call that blocks past 60s still escapes.
            answered = answered or _finishes_the_answer(chunk)
            elapsed = perf_counter() - turn_started_at
            if elapsed > TURN_DEADLINE_S and (turn["ttft_ms"] is None or elapsed > ANSWER_DEADLINE_S):
                if answered:
                    break  # keep the finished answer; skip the follow-ups still running
                raise TimeoutError(f"turn exceeded {TURN_DEADLINE_S}s")
            # Process message chunks into text events
            if isinstance(chunk, dict) and chunk.get("type") == "messages":
                result = process_streaming_chunk(chunk)
                if result:
                    if turn["ttft_ms"] is None:
                        turn["ttft_ms"] = round((perf_counter() - turn_started_at) * 1000)
                    reply_parts.append(result["data"]["text"])
                    yield result
                continue

            # Yield custom chunks raw for handler parsing
            if isinstance(chunk, dict) and chunk.get("type") == "custom":
                yield chunk.get("data", {})
                continue

            # Node outputs carry the full messages: tool results and token usage
            if isinstance(chunk, dict) and chunk.get("type") == "updates":
                telemetry.record_updates(turn, chunk.get("data"), session_id)
                for update in (chunk.get("data") or {}).values():
                    if isinstance(update, dict) and _crisis_skill_loaded_this_turn(update.get("messages") or []):
                        crisis_turn = True
                continue
        completed = True
        # A turn that ends without a word of answer failed the user, even with no exception.
        turn["outcome"] = "completed" if turn["ttft_ms"] is not None else "empty"
    except Exception as err:
        turn["outcome"] = "error"
        turn["error_type"] = telemetry.error_type(err)
        raise
    finally:
        if turn["outcome"] == "abandoned":
            # GeneratorExit: the stream closed early. No answer after 10s is a stall the user
            # gave up on; otherwise the user chose to leave.
            waited_s = perf_counter() - turn_started_at
            turn["outcome"] = "stalled" if turn["ttft_ms"] is None and waited_s > 10 else "left"
        log_elapsed(logger, session_id, "turn_complete", turn_started_at, completed=completed)
        telemetry.emit_turn(
            turn,
            session_id=session_id,
            model=MODEL_NAME,
            duration_ms=round((perf_counter() - turn_started_at) * 1000),
        )

    # A reply that gives a phone number asks the user to check it, except crisis lines in a crisis
    # turn: the crisis skill or the content-filter fallback gave them (#514). The fallback can
    # follow a few words the agent said before the filtered call, so it is found, not matched.
    reply = "".join(reply_parts)
    if needs_number_check(reply, crisis_turn=crisis_turn or CRISIS_FILTER_REPLY.strip() in reply):
        yield {"type": AgentStreamEventType.CHECK_NUMBERS, "data": {}}
    # final state fetch (optional) - yield a DONE marker
    yield {"type": AgentStreamEventType.DONE, "data": {}}


test = (
    "Do you know any schemes for hawkers in Singapore?"
    "If so, can you find me some that are still open for application?"
    "If not, can you search the web and find some for me?"
)

if __name__ == "__main__":
    # simple CLI runner for debugging: prints events from the async generator
    # search and filter out the mental health supposrt schemes that is for female"
    def _run_debug(
        input_text: str = "search AND filter mental health support for older adults",
        session_id: str = "000newdebugsession01",
    ):
        for ev in stream_chat_events(input_text, session_id):
            print(ev)

    _run_debug()
