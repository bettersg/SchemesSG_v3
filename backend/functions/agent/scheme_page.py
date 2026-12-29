"""Tell the agent which scheme's page a message was sent from."""

from uuid import uuid4

from integrations import FirebaseManager
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from loguru import logger
from search import fetch_schemes_by_ids, without_citations
from utils.json_utils import safe_json_dumps


def scheme_page_messages(firebase_manager: FirebaseManager, scheme_id: str) -> list[BaseMessage]:
    """
    The scheme's public record, as a lookup the agent already made, to put before
    the user's message. "Similar to this" then has a "this", in later turns too.

    The browser names only the id, so what the model reads is our own record. A tool
    result, not a system message, because that record holds text from agency websites.
    Empty when there is no such listed scheme or it can't be read: the turn goes on.
    """
    # A slash would address another collection's documents.
    if not scheme_id or "/" in scheme_id:
        return []
    try:
        schemes, _ = fetch_schemes_by_ids(firebase_manager, [scheme_id])
    except Exception:
        logger.exception("Unable to read the scheme a chat message was sent from")
        return []
    if not schemes:
        return []

    # analytics/schemes_analytics/export.py knows these calls by "page_", and does not count them as the agent's.
    call = {"name": "retrieve_schemes_by_ids", "args": {"scheme_ids": [scheme_id]}, "id": f"page_{uuid4().hex}"}
    result = {"opened_from_scheme_page": True, "schemes": without_citations(schemes)}
    return [
        AIMessage(content="", tool_calls=[call]),
        ToolMessage(safe_json_dumps(result, ensure_ascii=False), tool_call_id=call["id"], name=call["name"]),
    ]
