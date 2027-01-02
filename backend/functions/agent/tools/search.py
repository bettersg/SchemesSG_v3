"""Search tool defined for agent use."""

from time import perf_counter
from typing import Annotated, Literal

from agent.crisis_lines import LINES_TO_TALK
from agent.postal_code import POSTAL_CODE, town_of
from integrations import FirebaseManager
from langchain_core.tools import StructuredTool
from langgraph.config import get_stream_writer

# Import ToolRuntime from langgraph.prebuilt
from langgraph.prebuilt import ToolRuntime
from new_scheme.centres import NO_AREA, read_centres
from new_scheme.onemap import PLANNING_AREAS
from pydantic import BaseModel, Field, field_validator
from search import LLM_RESULT_LIMIT, PredictParams, QueryHandler, place_for, slim_for_llm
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
# What `town_of` asks OneMap, so that people can see where the town came from.
LOOKUP_ON_START = "Looking up postal code {postal_code} on OneMap: its location, then its town"
LOOKUP_ON_END = "OneMap: {postal_code} is in {town}."
LOOKUP_ON_FAIL = "OneMap did not give a town for {postal_code}."
FAMILY_SERVICE_CENTRE = "Family Service Centre"
CALL_TO_TALK = "call about feelings, family, violence, health or addiction"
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
            "person, also when a later message asks about another need of theirs. A town belongs to the person it was "
            "given for, and to everyone who lives with them, as in 'we live in Bedok'. A baby or young child lives with "
            "the user. Keep that town while the messages are still about them. When the latest message is about another "
            "person, such as a parent or other relative, friend, neighbour, colleague or client, do NOT copy the town of "
            "the earlier search, even for a message as short as 'and for my cousin?' or 'my grandmother needs help "
            "too'. Leave it UNSET, because they may live elsewhere, unless the user gives a place for them. In the same "
            "way, a town given for a relative is not the user's own. For a neighbourhood, give the planning area it is "
            "in, e.g. 'I live in Compassvale' -> SENGKANG. Leave it UNSET when they do not say, can travel or ask about "
            "other "
            "places, and never guess."
        ),
    )
    postal_code: str | None = Field(
        default=None,
        description=(
            "The six-digit postal code of where the person this search is for lives or wants help, when the "
            "user gave one. The search looks up its town, so leave town UNSET unless they also name it. Keep places out of the queries. A case, reference or application "
            "number or an amount of money is not a postal code."
        ),
    )
    whole_town: bool = Field(
        default=False,
        description=(
            "True only when the user asks what there is in a town or around a postal code and no message says what "
            "they need help with, e.g. 'what schemes are there in Bedok?'. The search then lists the schemes in that "
            "town instead of matching a need. False as soon as they name a need, such as food, work or an illness, or "
            "who needs help, such as a senior."
        ),
    )
    # Every case has its own answer here, because with a yes or no the model also said yes to a hotline about rent.
    contact: Literal[
        "not said", "text or chat", "call a named organisation", "call about practical help", CALL_TO_TALK
    ] = Field(
        default="not said",
        description=(
            "How the user asks to reach help. Practical help is money, debt, food, housing, work, legal or similar. "
            "When they ask for a helpline, hotline or someone to talk to by phone about feelings, family, violence, "
            "health or addiction, phone lines come first. For practical help, write each query in English and name only "
            "the need, such as help paying bills. Words such as hotline or phone bring up unrelated phone lines."
        ),
    )
    # 1. REMOVED session_id from here so the LLM doesn't see or input it.

    # 2. Add config to allow arbitrary types so Pydantic handles ToolRuntime smoothly
    model_config = {"arbitrary_types_allowed": True}

    @field_validator("town")
    @classmethod
    def ignore_unknown_town(cls, town: str | None) -> str | None:
        town = (town or "").upper()
        if town.startswith("ANG MO "):  # in Chinese chats the model often writes "ANG MO KEO" or "ANG MO KONG"
            return "ANG MO KIO"
        return town if town in TOWNS else None

    @field_validator("postal_code")
    @classmethod
    def ignore_what_is_not_a_postal_code(cls, postal_code: str | None) -> str | None:
        found = POSTAL_CODE.search(postal_code or "")
        return found.group() if found else None


def _with_places(schemes: list[dict], town: str | None) -> list[dict]:
    """What the model reads of each scheme: also its address and phone number and, for someone in `town`, if it is there.

    What an address means for them stands right after it, because chat left it out when it was a mark (#405).
    """
    read = []
    for scheme, slim in zip(schemes, slim_for_llm(schemes, len(schemes))):
        centres = read_centres(scheme, scheme.get("planning_area"))
        there = [
            c for c in centres if town and place_for(town, {"planning_area": c.area, "address": c.address}) == "in"
        ]
        place = town and place_for(town, scheme)
        where = []
        for c in (there or centres)[:2]:
            note = ""
            if place == "anywhere" and c.address:
                note = "(they can call or apply before going there)"
            elif place in ("serves", "elsewhere", "for others") and not there:
                known = c.area.lower() not in ("", "none", NO_AREA.lower())
                note = f"(in {c.area.upper()}, not in {town})" if known else f"(not known if it is in {town})"
            where.append(" ".join(filter(None, (c.address, c.phone, note))))
        where = [text for text in where if text] or ([scheme["link"]] if there and scheme.get("link") else [])
        marks = ({f"in {town}": True} if there else {}) | ({f"serves {town}": True} if place == "serves" else {})
        read.append(slim | ({"where": where} if where else {}) | marks)
    return read


def _show_step(code: str, label: str, message: str, **params) -> None:
    """Show a step of the search in the chat."""
    try:
        data = {"phase": "action_message", "label": label, "message": message, "code": code, "params": params}
        get_stream_writer()({"type": "action_message", "data": data})
    except Exception as e:
        logger.debug(f"Failed to emit {code} to stream: {e}")


def _search_schemes_sync(
    queries: list[str],
    requested_count: int | None = None,
    town: str | None = None,
    contact: str = "not said",
    postal_code: str | None = None,
    whole_town: bool = False,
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

    looked_up = postal_code if not town else None  # a town they name comes first
    if looked_up:
        _show_step(
            "postal.start",
            "Looking up postal code",
            LOOKUP_ON_START.format(postal_code=looked_up),
            postal_code=looked_up,
        )
        found = town_of(looked_up)
        town = found if found in TOWNS else None
        if found:
            message = LOOKUP_ON_END.format(postal_code=looked_up, town=found.title())
            _show_step("postal.end", "Town found", message, postal_code=looked_up, town=found)
        else:
            message = LOOKUP_ON_FAIL.format(postal_code=looked_up)
            _show_step("postal.fail", "Town not found", message, postal_code=looked_up)

    if whole_town:  # chat often sends no words then, and people see them
        queries = [f"help in {town.title() if town else 'Singapore'}"]

    # A centre can look at several needs together, so it should be among the results, unless they want to call someone.
    if (
        len(queries) > 1
        and contact != CALL_TO_TALK
        and not any(FAMILY_SERVICE_CENTRE.lower() in query.lower() for query in queries)
    ):
        queries = [*queries, FAMILY_SERVICE_CENTRE]
    params = PredictParams(
        queries=queries,
        requested_target=requested_target,
        session_id=session_id,  # Passes the extracted session_id here
        exclude_scheme_id=opened_scheme_id or None,
        town=town,
        by_phone=contact == CALL_TO_TALK,
        whole_town=whole_town,
    )
    _show_step(
        "search.start",
        SHORT_ACTION_MESSAGE_ON_START,
        ACTION_MESSAGE_ON_START.format(query=params.query_text),
        query=params.query_text,
    )

    started_at = perf_counter()
    model = QueryHandler(FirebaseManager())
    log_elapsed(logger, session_id, "search_setup", started_at)
    started_at = perf_counter()
    results = model.predict_for_agent(params)
    log_elapsed(logger, session_id, "search_pipeline", started_at, result_count=len(results.get("data", [])))
    count = len(results.get("data", []))
    _show_step(
        "search.end",
        SHORT_ACTION_MESSAGE_ON_END.format(result_count=count),
        ACTION_MESSAGE_ON_END.format(result_count=count, query=params.query_text),
        count=count,
        query=params.query_text,
    )
    try:
        writer = get_stream_writer()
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
    found_there = town and any(place_for(town, scheme) == "in" for scheme in results.get("data", []))
    read = results.get("data", [])[:LLM_RESULT_LIMIT]
    if town and not whole_town and contact != CALL_TO_TALK:  # then the phone lines stay first
        # The best matches for the need first. In the order of the cards, chat gave day care in another town the address of
        # an activity centre in theirs (#405).
        read.sort(key=lambda scheme: -scheme.get("vec_similarity_score", 0))
    results["data"] = _with_places(read, town)
    if looked_up:
        results["town_of_postal_code"] = (
            f"{town}, from OneMap. Say that you used it, so that they can correct it."
            if town
            else f"OneMap gave {found}, where almost nobody lives. Ask which town they live in."
            if found
            else "OneMap gave none. Do not guess it: ask for it."
        )
    elif postal_code:  # or chat said that the code is in the town they named
        results["town_of_postal_code"] = "Not looked up, because they named a town."
    if whole_town and town:
        results["about_these_results"] = (
            f"The schemes in {town}, then those elsewhere that serve it. Name three that help different people, each by "
            "its own name, and ask what they need."
            if found_there
            else f"We list nothing in {town}. Say so first. Then name help that serves it or that nobody has to travel to, "
            "and ask what they need."
        )
    if town:
        # Not that they expect it to be in their town: then chat named one there that wasn't right.
        results["about_where"] = f"When `where` says that an address is not in {town}, say so in your answer."
    if contact == CALL_TO_TALK:
        # Most listed lines close at night, and chat didn't say so (#405).
        results["if_they_want_to_talk_about_stress_or_feelings"] = (
            f"Also name one of these, which answer day and night, with its number:\n{LINES_TO_TALK}"
        )
    # Here and not only in the main instructions, where it lost: chat gave just a map, or asked for the town first (#405).
    results["if_they_asked_where_to_go"] = (
        "Name up to three of these that fit best, with what `where` says. A map alone is not an answer. "
        "But someone waiting on an application or a case needs the office that handles it: look it up if it is not here. "
        + (
            f'Only those marked "in {town}" are there. If none of them gives what they need, say first that you found none in '
            f"{town}. Then name others."
            if town
            else "People can travel, so name them before you ask for their town."
        )
    )

    return results


search_schemes_tool = StructuredTool.from_function(
    func=_search_schemes_sync,
    name="search_schemes",
    description=("Search for schemes relevant to the user's query. "),
    args_schema=SchemeSearchToolInput,
)
