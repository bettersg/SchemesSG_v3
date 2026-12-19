"""Keep a saved chat history valid for the model after a turn stopped mid-tool-call (#528)."""

from langchain_core.messages import AIMessage, ToolMessage


CANCELLED = "Cancelled: the turn stopped before this tool returned."


def answer_unanswered_tool_calls(messages: list) -> list:
    """`messages` with a cancelled result right after each tool request that never got one.

    A turn that hits the deadline, fails or is stopped after the model asked for a tool saves the
    request with no result, and Azure then rejects every later model call in that chat. Only the
    model's input is repaired; the saved history keeps what happened."""
    answered = {message.tool_call_id for message in messages if isinstance(message, ToolMessage)}
    repaired = []
    for message in messages:
        repaired.append(message)
        if isinstance(message, AIMessage):
            repaired += [
                ToolMessage(content=CANCELLED, tool_call_id=call["id"], name=call["name"])
                for call in message.tool_calls
                if call["id"] not in answered
            ]
    return repaired
