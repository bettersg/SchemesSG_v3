"""Search tool defined for agent use."""

from time import perf_counter
from typing import Annotated, Literal

from integrations import FirebaseManager
from langchain_core.tools import StructuredTool
from langgraph.config import get_stream_writer

# Import ToolRuntime from langgraph.prebuilt
from langgraph.prebuilt import ToolRuntime
from new_scheme.onemap import PLANNING_AREAS
from pydantic import BaseModel, Field, field_validator
from search import LLM_RESULT_LIMIT, PredictParams, QueryHandler, slim_for_llm
from utils.latency import log_elapsed
from utils.logging_setup import setup_logging


logger = setup_logging()

# The chat UI shows its own translatable wording for each action_message
# `code` (frontend/src/lib/status-step-copy.ts); these strings are the fallback.
# A new code needs an entry there.
ACTION_MESSAGE_ON_START = 'Finding the schemes that best match "{query}"'
ACTION_MESSAGE_ON_END = 'Found {result_count} schemes matching "{query}".'
SHORT_ACTION_MESSAGE_ON_START = "Searching schemes database"
SHORT_ACTION_MESSAGE_ON_END = "{result_count} schemes found"
FAMILY_SERVICE_CENTRE = "Family Service Centre"
# Almost nobody lives in these planning areas. Someone who says "Boon Lay" or "Paya Lebar" lives in the one next to it.
NOT_LIVED_IN = {
    "BOON LAY", "CENTRAL WATER CATCHMENT", "CHANGI BAY", "MARINA EAST", "MARINA SOUTH", "NORTH-EASTERN ISLANDS",
    "PAYA LEBAR", "PIONEER", "SIMPANG", "STRAITS VIEW", "TUAS", "WESTERN ISLANDS",
}  # fmt: skip
TOWNS = PLANNING_AREAS - NOT_LIVED_IN


class SchemeSearchToolInput(BaseModel):
    queries: list[str] = Field(
        ...,
        min_length=1,
        max_length=4,
        description=(
            "Natural language queries about scheme eligibility, benefits, or requirements: one short query for "
            "each separate need the user states. Problems that different services help with are separate needs, "
            "so NEVER put them in one query, e.g. 'My wife is ill, I can't pay the bills and my daughter is being "
            "bullied' -> ['help with medical costs', 'help paying household bills', 'support for a bullied "
            "child']. One need stays one query, e.g. 'I need help with household expenses'. Do NOT add a need "
            "they did not state. With several needs the search adds a Family Service Centre query itself, so do "
            "NOT send one, in this call or a second one, unless a centre is what they ask for."
        ),
    )
    requested_count: int | None = Field(
        default=None,
        ge=1,
        description=(
            "Leave this UNSET for almost every query. The search already returns all "
            "sufficiently relevant schemes, ranked best-first, on its own. ONLY set a "
            "number when the user themselves states an explicit quantity in their "
            "message, e.g. 'show me 20 healthcare schemes' -> 20, 'give me 5 options' "
            "-> 5. Do NOT set it for an ordinary request like 'I need health support' "
            "or to pick a 'reasonable' count yourself. It never pads with irrelevant "
            "results to reach the number."
        ),
    )
    # On the string and not the field, because LangChain drops a field's json_schema_extra.
    town: Annotated[str, Field(json_schema_extra={"enum": sorted(TOWNS)})] | None = Field(
        default=None,
        description=(
            "The planning area where the person this search is for says they live or want help, now or earlier in the "
            "conversation. Schemes there and islandwide ones then come first, so set it on every search for that "
            "person, also when a later message asks about another need of theirs. When the search is for someone "
            "else, use only the place given for them. For a neighbourhood, give the planning area it is in, e.g. "
            "'I live in Compassvale' -> SENGKANG. Leave it UNSET when they do not say, can travel or ask about other "
            "places, and never guess."
        ),
    )
    call_about: Literal["feelings", "family", "violence or abuse", "illness or caregiving", "addiction"] | None = (
        Field(
            default=None,
            description=(
                "Leave unset unless the user asks for a helpline or hotline, or for someone to call or talk to by phone. "
                "Then it is what they want to talk about, and services that take calls come first. Also leave unset when "
                "none of these fits, such as for money, debt, food, housing, work or legal help, even when they ask for a "
                "number to call: unrelated phone lines would come first. Also leave unset when they want to text or chat, "
                "and when they ask for the number of an organisation they name."
            ),
        )
    )
    # 1. REMOVED session_id from here so the LLM doesn't see or input it.

    # 2. Add config to allow arbitrary types so Pydantic handles ToolRuntime smoothly
    model_config = {"arbitrary_types_allowed": True}

    @field_validator("town")
    @classmethod
    def ignore_unknown_town(cls, town: str | None) -> str | None:
        return town.upper() if town and town.upper() in TOWNS else None


def _search_schemes_sync(
    queries: list[str],
    requested_count: int | None = None,
    town: str | None = None,
    call_about: str | None = None,
    runtime: ToolRuntime = None,  # 3. Added runtime parameter here
):
    logger.info("search_schemes tool invoked")
    requested_target = int(requested_count) if requested_count else None

    # 4. Extract session_id directly from the graph state via runtime
    session_id = None
    opened_scheme_id = None

    # Fallback option if session_id is stored in graph config instead of state:
    if runtime and runtime.config:
        session_id = runtime.config.get("configurable", {}).get("thread_id")
        opened_scheme_id = runtime.config.get("configurable", {}).get("opened_scheme_id")

    # A centre can look at several needs together, so it should be among the results, unless they want to call someone.
    if (
        len(queries) > 1
        and not call_about
        and not any(FAMILY_SERVICE_CENTRE.lower() in query.lower() for query in queries)
    ):
        queries = [*queries, FAMILY_SERVICE_CENTRE]
    params = PredictParams(
        queries=queries,
        requested_target=requested_target,
        session_id=session_id,  # Passes the extracted session_id here
        exclude_scheme_id=opened_scheme_id or None,
        town=town,
        by_phone=call_about is not None,
    )

    try:
        write = get_stream_writer()
        write(
            {
                "type": "action_message",
                "data": {
                    "phase": "action_message",
                    "label": SHORT_ACTION_MESSAGE_ON_START,
                    "message": ACTION_MESSAGE_ON_START.format(query=params.query_text),
                    "code": "search.start",
                    "params": {"query": params.query_text},
                },
            },
        )
    except Exception as e:
        logger.debug(f"Failed to emit search input to stream: {e}")

    started_at = perf_counter()
    model = QueryHandler(FirebaseManager())
    log_elapsed(logger, session_id, "search_setup", started_at)
    started_at = perf_counter()
    results = model.predict_for_agent(params)
    log_elapsed(logger, session_id, "search_pipeline", started_at, result_count=len(results.get("data", [])))
    try:
        writer = get_stream_writer()
        writer(
            {
                "type": "action_message",
                "data": {
                    "phase": "action_message",
                    "label": SHORT_ACTION_MESSAGE_ON_END.format(result_count=len(results.get("data", []))),
                    "message": ACTION_MESSAGE_ON_END.format(
                        result_count=len(results.get("data", [])), query=params.query_text
                    ),
                    "code": "search.end",
                    "params": {"count": len(results.get("data", [])), "query": params.query_text},
                },
            }
        )
        writer(
            {
                "type": "schemes_update",
                "data": {
                    "schemes": results.get("data", []),
                },
            }
        )
    except Exception as e:
        logger.debug(f"Failed to emit search results to stream: {e}")

    # The UI already received every relevant scheme via the schemes_update
    # stream above. The LLM only reads the top slice with minimal keys, to keep
    # the answer focused and bound per-turn token cost.
    results["data"] = slim_for_llm(results.get("data", []), LLM_RESULT_LIMIT)

    return results


search_schemes_tool = StructuredTool.from_function(
    func=_search_schemes_sync,
    name="search_schemes",
    description=("Search for schemes relevant to the user's query. "),
    args_schema=SchemeSearchToolInput,
)
