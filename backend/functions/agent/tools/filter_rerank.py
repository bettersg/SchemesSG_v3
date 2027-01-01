"""Tool to reorder/filter an existing schemes list using LLM-provided indices."""

import json
from datetime import datetime, timezone
from typing import Any

from integrations import FirebaseManager, LLMManager
from langchain_core.messages import HumanMessage
from langchain_core.tools import StructuredTool
from langgraph.config import get_stream_writer
from langgraph.prebuilt import ToolRuntime
from pydantic import BaseModel, Field
from utils.logging_setup import setup_logging


logger = setup_logging()
# To be used as a fallback message if LLM doesn't provide an action_message in the tool call input.
# The chat UI shows its own translatable wording for each action_message
# `code` (frontend/src/lib/status-step-copy.ts); these strings are the fallback.
# A new code needs an entry there.
ACTION_MESSAGE_ON_START = "Filtering and re-ranking existing schemes.\n Instructions are: \n {directive}"
ACTION_MESSAGE_ON_END = "Filtered and re-ranked schemes list to {num_items} items."
SHORT_ACTION_MESSAGE_ON_START = "Filtering schemes"
SHORT_ACTION_MESSAGE_ON_END = "Schemes filtered"
MINIMAL_LLM_KEYS = {"scheme", "agency", "summary"}

QUERY_COLLECTION_NAME = "llmQuery"
MODEL_NAME = "gpt-6-luna"
RERANKER_COLLECTION_NAME = "filterRerankResults"


class FilterRerankInput(BaseModel):
    doc_id: str = Field(
        ...,
        description=(
            "ID of the saved schemes list to filter/rerank, from an earlier tool result. To narrow or re-rank a shortlist, "
            "use its filtered_reranked_doc_id. A shortlist holds only the schemes it kept, so when the user wants more or "
            "other schemes, such as the best 5 after the best 3, use the ID of the search it came from."
        ),
    )
    directive: str = Field(
        ...,
        description="Instructions for how to filter/rerank the schemes list. Be specific about criteria and desired outcome.",
    )


RERANKER_TEMPLATE = """
You are provided a list of schemes, one per line. Each line starts with the scheme's number, then its record in JSON.
{numbered_schemes}
Your task is to filter and rerank this list based on the following directive:
{directive}
Return only a JSON array with the numbers of the schemes that best fulfill the directive, in the new order. Copy each number from the start of that scheme's line.
Only include numbers of schemes that meet the criteria, and order them according to the directive. Do not include the number of any scheme that should be excluded based on the directive.
"""


def _searched_in_current_turn(runtime: ToolRuntime | None) -> bool:
    messages = getattr(runtime, "state", {}).get("messages", []) if runtime else []
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            break
        tool_calls = getattr(message, "tool_calls", [])
        if any(call.get("name") == "search_schemes" for call in tool_calls):
            return True
    return False


def _retrieve_search_results_by_doc_id(doc_id: str) -> str:
    """Fetch the schemes list JSON string from the database using the provided document ID."""
    try:
        firebase_manager = FirebaseManager()
        print(f"Retrieving schemes context for doc_id: {doc_id}")
        # The ID is a search's, or an earlier shortlist's when the user narrows again.
        for collection_name in (QUERY_COLLECTION_NAME, RERANKER_COLLECTION_NAME):
            doc = firebase_manager.firestore_client.collection(collection_name).document(doc_id).get()
            if doc.exists:
                return doc.to_dict().get("schemes_response", [])
        logger.warning(f"No document found for doc_id: {doc_id}")
        return ""
    except Exception as e:
        logger.error(f"Error retrieving schemes list for doc_id {doc_id}: {e}")
        return ""


def _filter_rerank(
    schemes_dict: str,
    directive: str,
) -> dict[str, Any]:
    llm_manager = LLMManager(MODEL_NAME)
    llm_manager.modify_llm(
        **{
            "temperature": 0.0,
            "max_tokens": 500,
        }
    )
    llm = llm_manager.get_llm()
    numbered_schemes = "\n".join(f"{number}: {json.dumps(scheme)}" for number, scheme in enumerate(schemes_dict))
    llm_response = llm.invoke(RERANKER_TEMPLATE.format(numbered_schemes=numbered_schemes, directive=directive))
    llm_text = llm_response.content if hasattr(llm_response, "content") else str(llm_response)

    try:
        indices = json.loads(llm_text.strip())
        if not isinstance(indices, list) or not all(isinstance(i, int) for i in indices):
            raise ValueError("LLM response is not a list of integers.")
    except Exception as e:
        logger.error(f"Error parsing LLM response for filter_rerank: {e}")
        return {"error": f"Failed to parse LLM response: {e}", "llm_response": llm_text}
    return {"indices": indices, "llm_response": llm_text}


def _sort_json_array_by_indices(schemes_dict: list, indices: list[int]) -> str:
    try:
        data = schemes_dict
        if not isinstance(data, list):
            raise ValueError("Input JSON is not an array.")
        sorted_data = [data[i] for i in dict.fromkeys(indices) if 0 <= i < len(data)]
        return sorted_data
    except Exception as e:
        logger.error(f"Error sorting JSON array by indices: {e}")
        return []


def _save_filtered_reranked_schemes(doc_id: str, schemes: list) -> None:
    """Save the filtered and reranked schemes list back to the database under the same document ID."""
    try:
        firebase_manager = FirebaseManager()
        _, doc_ref = firebase_manager.firestore_client.collection(RERANKER_COLLECTION_NAME).add(
            {
                "llmquery_doc_id": doc_id,
                "schemes_response": schemes,
                "filter_rerank_timestamp": datetime.now(tz=timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT"),
            }
        )
        logger.info(
            f"Successfully saved filtered/reranked schemes for doc_id {doc_id} to Firestore with new doc_id {doc_ref.id}"
        )
        return doc_ref.id
    except Exception as e:
        logger.error(f"Error saving filtered/reranked schemes for doc_id {doc_id} to Firestore: {e}")
        return None


def filter_rerank_by_directive(
    doc_id: str,
    directive: str,
    runtime: ToolRuntime = None,
) -> dict[str, Any]:
    if _searched_in_current_turn(runtime):
        logger.info("Skipping filter/rerank after a fresh search in the same turn")
        return {"error": "Fresh search results cannot be filtered in the same turn."}

    try:
        writer = get_stream_writer()
        writer(
            {
                "type": "action_message",
                "data": {
                    "phase": "action_message",
                    "label": SHORT_ACTION_MESSAGE_ON_START,
                    "message": ACTION_MESSAGE_ON_START.format(directive=directive),
                    "code": "filter.start",
                    "params": {"directive": directive},
                },
            }
        )
    except Exception as e:
        logger.debug(f"Failed to emit filter/rerank start message to stream: {e}")
    schemes_dict = _retrieve_search_results_by_doc_id(doc_id)
    if not schemes_dict:
        return {"error": "No schemes context found for the provided doc_id."}

    result = _filter_rerank(schemes_dict, directive)
    if result.get("error"):
        return {"error": result["error"], "llm_response": result.get("llm_response", "")}
    indices = result.get("indices", [])
    sorted_schemes = _sort_json_array_by_indices(schemes_dict, indices)
    try:
        writer = get_stream_writer()
        writer(
            {
                "type": "action_message",
                "data": {
                    "phase": "action_message",
                    "label": SHORT_ACTION_MESSAGE_ON_END,
                    "message": ACTION_MESSAGE_ON_END.format(num_items=len(sorted_schemes)),
                    "code": "filter.end",
                    "params": {"count": len(sorted_schemes)},
                },
            }
        )
        writer(
            {
                "type": "schemes_update",
                "data": {
                    "schemes": sorted_schemes,
                },
            }
        )
    except Exception as e:
        logger.debug(f"Failed to emit filter/rerank completion message to stream: {e}")
    new_doc_id = _save_filtered_reranked_schemes(doc_id, sorted_schemes)
    sorted_schemes_dicts = []
    for scheme in sorted_schemes:
        sorted_schemes_dicts.append({k: v for k, v in scheme.items() if k in MINIMAL_LLM_KEYS})
    return {
        "filtered_reranked_doc_id": new_doc_id,
        "schemes": sorted_schemes_dicts,
        "note": "The cards now show these schemes, in this order. Recommend only these, in the same order.",
        "llm_response": result.get("llm_response", ""),
    }


filter_rerank_by_directive_tool = StructuredTool.from_function(
    func=filter_rerank_by_directive,
    name="filter_rerank_by_directive",
    description=(
        "Filter and reorder an existing schemes list based on a natural language directive. "
        "The tool retrieves the current schemes list using the provided document ID, then uses the directive to determine how to filter and reorder the schemes. "
        "The directive should clearly specify the criteria for filtering and the desired order of the schemes."
    ),
    args_schema=FilterRerankInput,
)
