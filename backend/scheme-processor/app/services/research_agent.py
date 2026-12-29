"""Research agent: one LangGraph loop that reads the provider's pages and drafts every field of a scheme.

It follows the same rules as the maintainers' research skill. The model can only read the web and the live listings;
its one output is a draft that check_draft() tests in code and a reviewer approves in Slack. When research_scheme()
returns None, the pipeline falls back to the single extraction call.
"""

import asyncio
import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Annotated, Any, Callable, Dict, List, Literal, Optional, TypedDict
from urllib.parse import urlsplit

from app.clients.onemap import PlanningAreaService
from app.services import web_reader
from app.services.extraction import is_generic_email
from app.services.research_prompt import RESEARCH_PROMPT
from app.services.web_reader import Page
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.tools import StructuredTool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from loguru import logger
from pydantic import BaseModel, Field


# The model takes tools while reasoning only on the Responses API, which needs this version or later.
API_VERSION = "2025-04-01-preview"
MODEL_TIMEOUT_SECONDS = 60
MAX_TURNS = 14
MAX_REJECTIONS = 3
WRAP_UP_SECONDS = 45  # kept back so the model can still submit when time runs short
PAGE_CHARS = 7000
SUBMITTED_PAGE_CHARS = 12000
LIVE_FIELDS = (
    "scheme", "agency", "link", "image", "address", "planning_area", "phone", "email", "description", "eligibility",
    "how_to_apply", "summary", "search_booster", "service_area", "status",
)  # fmt: skip
CONTACT_PATTERN = re.compile(r"[3689]\d{3} \d{4}|1[89]00 \d{3} \d{4}")


class PageAttack(Exception):
    """Azure's prompt shield found text on a page that tries to take over the model."""


def _is_prompt_attack(error: Exception) -> bool:
    details = f"{error} {getattr(error, 'body', '')}"
    return bool(re.search(r"""["'](?:jailbreak|indirect_attack)["']\s*:\s*\{[^}]*["']filtered["']\s*:\s*true""", details, re.I))


class SchemeDraft(BaseModel):
    """The draft listing. Leave a field empty only where the instructions allow it."""

    scheme: str
    link: str
    agency: str
    image: str = ""
    address: str = ""
    phone: str = ""
    email: str = ""
    service_area: str = ""
    summary: str
    search_booster: str
    description: str
    eligibility: str
    how_to_apply: str
    concern: Literal["none", "duplicate", "ended", "not_for_individuals", "not_a_scheme"] = "none"
    duplicate_of: str = Field(default="", description="Id of the listed scheme this duplicates")
    notes: str = ""


@dataclass
class Research:
    """State of one run. Tools add the pages they read, so a draft can be checked against them."""

    listed: Dict[str, dict]
    target_id: Optional[str] = None
    known_images: set = field(default_factory=set)  # already shown on the site, so not fetched again
    pages: Dict[str, str] = field(default_factory=dict)
    draft: Optional[SchemeDraft] = None
    problems: Dict[str, str] = field(default_factory=dict)
    planning_area: Optional[str] = None
    rejections: int = 0
    compared: bool = False
    searched: bool = False
    done: bool = False

    @property
    def text(self) -> str:
        return "\n".join(self.pages.values())


def _split(value: str) -> List[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _same_page(a: str, b: str) -> bool:
    def key(url: str) -> str:
        parts = urlsplit(url.lower())
        return parts.netloc.removeprefix("www.") + parts.path.rstrip("/")

    return key(a) == key(b)


def check_draft(draft: SchemeDraft, run: Research) -> Dict[str, str]:
    """What is wrong with a draft, keyed by field. Contacts and the link must come from pages read in this run."""
    problems: Dict[str, str] = {}
    if not run.compared:
        problems["duplicates"] = "call find_listed_schemes first"
    if web_reader.exa_enabled() and not run.searched:
        problems["status"] = "call web_search first, to check that the scheme still runs"
    for name in ("scheme", "link", "agency", "summary", "search_booster", "description", "eligibility", "how_to_apply"):
        if not getattr(draft, name).strip():
            problems[name] = "is empty"

    words = len(draft.description.split())
    if draft.description and (draft.description.lstrip().startswith("- ") or "\n\n" not in draft.description):
        problems["description"] = "needs an opening paragraph and more than one paragraph"
    elif draft.description and not 45 <= words <= 220:
        problems["description"] = f"is {words} words; aim for 80 to 150"
    if len(re.findall(r"^- ", draft.eligibility, re.MULTILINE)) > 5:
        problems["eligibility"] = "has more than five bullets"
    if len(draft.how_to_apply.split()) > 110:
        problems["how_to_apply"] = "is too long; aim for about 80 words"
    for name in ("description", "eligibility", "how_to_apply"):
        if re.search(r"[•●◦▪]|\*\*", getattr(draft, name)):
            problems[name] = 'use "- " for bullets, and no bold'

    digits = re.sub(r"(?<=\d)[\s\-().\u00a0\u2010-\u2015]+(?=\d)", "", run.text)
    phones = _split(draft.phone)
    for phone in phones:
        if not CONTACT_PATTERN.fullmatch(phone):
            problems["phone"] = f"{phone} is not written like 6251 4331 or 1800 222 0000"
        elif phone.replace(" ", "") not in digits:
            problems["phone"] = f"{phone} is not on any page you opened"
    emails = _split(draft.email)
    for email in emails:
        if email.lower() not in run.text.lower() or is_generic_email(email):
            problems["email"] = f"{email} is not on any page you opened"
    if len(phones) > 2:
        problems["phone"] = "give at most two numbers"
    if len(emails) > 2:
        problems["email"] = "give at most two addresses"

    if draft.link and not any(_same_page(draft.link, url) for url in run.pages):
        problems["link"] = "open this page first, to check that it works"
    if draft.image and draft.image not in run.known_images and (reason := web_reader.image_problem(draft.image)):
        problems["image"] = f"can't be used: {reason}"
    run.planning_area = None
    if draft.address:
        if not (postal := re.search(r"\b\d{6}\b", draft.address)):
            problems["address"] = "needs a 6-digit postal code"
        elif postal.group() not in run.text and not any(postal.group() in str(s.get("address")) for s in run.listed.values()):
            problems["address"] = f"postal code {postal.group()} is not on any page you opened"
        elif not (area := PlanningAreaService().get_planning_area(draft.address)):
            problems["address"] = "OneMap can't find it; check the postal code"
        else:
            run.planning_area = area
    if draft.concern == "duplicate" and (draft.duplicate_of not in run.listed or draft.duplicate_of == run.target_id):
        problems["duplicate_of"] = "is not the id of another listed scheme; use find_listed_schemes"
    return problems


def _tools(run: Research) -> List[StructuredTool]:
    def read_page(url: str) -> str:
        """Open a web page or PDF. Returns its text, phones, emails, addresses, logo candidates and links."""
        page = web_reader.read_page(url)
        if page.error:
            return f"Could not read {url}: {page.error}"
        run.pages[url] = run.pages[page.url] = page.text
        return web_reader.describe(page, PAGE_CHARS)

    def web_search(query: str) -> str:
        """Search the web. Describe the page you want, for example "Legal Aid Bureau means test 2026". Results are
        leads only: open a page with read_page before you use its facts."""
        run.searched = True
        try:
            return json.dumps(web_reader.exa_search(query), ensure_ascii=False)
        except Exception as e:
            logger.warning(f"Exa search failed: {e}")
            return "Search is not available. Carry on with read_page."

    def find_listed_schemes(query: str) -> str:
        """Find schemes already listed on Schemes.sg by scheme name, organisation or website."""
        run.compared = True
        needle = query.lower().strip()

        def score(scheme: dict) -> float:
            values = [str(scheme.get(k) or "").lower() for k in ("scheme", "agency", "link")]
            return max(0.95 if needle in v and v else SequenceMatcher(None, needle, v).ratio() for v in values)

        ranked = sorted(((score(s), i, s) for i, s in run.listed.items() if i != run.target_id), key=lambda x: -x[0])
        found = [
            {"id": i, **{k: s.get(k) for k in ("scheme", "agency", "link", "image", "address", "summary")}}
            for value, i, s in ranked[:10]
            if value >= 0.6
        ]
        return json.dumps(found, ensure_ascii=False, default=str) if found else "No match."

    def submit_draft(**fields: Any) -> str:
        """Submit the finished draft. Returns "Accepted", or the problems to fix before you submit again."""
        run.draft = SchemeDraft(**fields)
        run.problems = check_draft(run.draft, run)
        if not run.problems:
            run.done = True
            return "Accepted"
        run.rejections += 1
        if run.rejections >= MAX_REJECTIONS:
            run.done = True
        return "Fix these, then submit again:\n" + "\n".join(f"- {k}: {v}" for k, v in run.problems.items())

    tools: List[Callable] = [read_page, find_listed_schemes]
    if web_reader.exa_enabled():
        tools.append(web_search)
    return [StructuredTool.from_function(tool) for tool in tools] + [
        StructuredTool.from_function(submit_draft, args_schema=SchemeDraft)
    ]


class AgentState(TypedDict):
    messages: Annotated[list, add_messages]


def _turns(state: AgentState) -> int:
    return sum(isinstance(message, AIMessage) for message in state["messages"])


def build_graph(run: Research, model, wrap_up_at: float):
    """agent -> tools -> agent, until a draft is accepted or the turns run out."""
    tools = _tools(run)
    explore = model.bind_tools(tools, tool_choice="required")
    submit_only = model.bind_tools(tools, tool_choice="submit_draft")

    async def agent(state: AgentState) -> dict:
        short = _turns(state) >= MAX_TURNS - MAX_REJECTIONS or time.monotonic() >= wrap_up_at
        return {"messages": [await (submit_only if short else explore).ainvoke(state["messages"])]}

    def after_tools(state: AgentState) -> str:
        return END if run.done or _turns(state) >= MAX_TURNS else "agent"

    graph = StateGraph(AgentState)
    graph.add_node("agent", agent)
    graph.add_node("tools", ToolNode(tools))
    graph.add_edge(START, "agent")
    graph.add_edge("agent", "tools")
    graph.add_conditional_edges("tools", after_tools, ["agent", END])
    return graph.compile()


def make_model():
    from langchain_openai import AzureChatOpenAI

    return AzureChatOpenAI(
        azure_deployment=os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME", "gpt-6-luna"),
        azure_endpoint=os.environ["AZURE_OPENAI_ENDPOINT_SEA"],
        api_key=os.environ["AZURE_OPENAI_API_KEY_SEA"],
        api_version=API_VERSION,
        use_responses_api=True,
        reasoning_effort="medium",
        timeout=MODEL_TIMEOUT_SECONDS,
        max_retries=5,  # rate limits: the SDK waits as long as Azure asks, within the run's time budget
    )


def _task(scheme_name: str, scheme_url: str, scraped: dict, live: Optional[dict], request_note: str) -> str:
    today = datetime.now(timezone(timedelta(hours=8))).strftime("%d %B %Y")
    parts = [f"Today is {today}.", f"Submitted name: {scheme_name}", f"Submitted link: {scheme_url}"]
    if live:
        values = {k: live.get(k) for k in LIVE_FIELDS}
        values["description"] = live.get("llm_description") or live.get("description")
        parts.append(f"This is an update of a live listing:\n{json.dumps(values, ensure_ascii=False, default=str)}")
    if request_note:
        parts.append(f"Note with the request: {request_note[:1000]}")
    text = scraped.get("content") or ""
    if text:
        page = Page(url=scheme_url, text=text, logos=[scraped["logo_url"]] if scraped.get("logo_url") else [])
        parts.append(
            "Already opened: the submitted page and some pages it links to.\n"
            + web_reader.describe(page, SUBMITTED_PAGE_CHARS)
        )
    else:
        parts.append(f"The submitted page could not be read ({scraped.get('error') or 'no text'}).")
    return "\n\n".join(parts)


def _result(run: Research) -> Optional[Dict[str, Any]]:
    """The last draft as pipeline values. A contact, link, logo or address that failed its check is left out."""
    draft = run.draft
    if draft is None:
        return None
    unusable = {name for name in ("phone", "email", "image", "address", "link", "duplicate_of") if name in run.problems}
    value = {name: "" if name in unusable else text.strip() for name, text in draft.model_dump().items()}
    notes = [value["notes"]] if value["notes"] else []
    notes += [f"Check {name}: {problem}." for name, problem in run.problems.items()]
    return {
        "scheme_name": value["scheme"],
        "scheme_url": value["link"],
        "logo_url": value["image"] or None,
        "planning_area": run.planning_area if value["address"] else None,
        "llm_fields": {
            **{k: value[k] or None for k in ("address", "phone", "email", "summary", "eligibility", "how_to_apply")},
            **{k: value[k] or None for k in ("agency", "service_area", "search_booster")},
            "llm_description": value["description"] or None,
        },
        "link_text": next((text for url, text in run.pages.items() if _same_page(url, value["link"])), ""),
        "research": {
            "concern": draft.concern,
            "duplicate_of": value["duplicate_of"] or None,
            "duplicate_name": (run.listed.get(value["duplicate_of"]) or {}).get("scheme"),
            "notes": " ".join(notes) or None,
            "sources": list(run.pages)[:20],
        },
    }


def _listed_schemes(db) -> Dict[str, dict]:
    fields = [*LIVE_FIELDS, "llm_description"]
    return {doc.id: doc.to_dict() for doc in db.collection("schemes").select(fields).stream()} if db else {}


async def research_scheme(
    db,
    scheme_name: str,
    scheme_url: str,
    scraped: dict,
    target_scheme_id: Optional[str] = None,
    request_note: str = "",
    budget_seconds: float = 170,
) -> Optional[Dict[str, Any]]:
    """Research one scheme. Returns pipeline values, or None when there is no usable draft.

    Raises only PageAttack, so the pipeline doesn't trust the page's contacts either.
    """
    if not (os.getenv("AZURE_OPENAI_API_KEY_SEA") and os.getenv("AZURE_OPENAI_ENDPOINT_SEA")):
        logger.warning("Azure OpenAI not configured, skipping research")
        return None
    started = time.monotonic()
    run = Research(listed={}, target_id=target_scheme_id)
    turns = tokens = 0
    try:
        every = await asyncio.to_thread(_listed_schemes, db)
        live = every.get(target_scheme_id) if target_scheme_id else None
        run.known_images = {s.get("image") for s in every.values() if s.get("status") != "retired"}
        run.listed = {i: s for i, s in every.items() if s.get("status") not in ("retired", "inactive")}
        run.pages = {page["url"]: page["text"] for page in scraped.get("pages") or []}
        if scraped.get("content"):
            run.pages[scheme_url] = run.pages.get(scheme_url) or scraped["content"]
        graph = build_graph(run, make_model(), wrap_up_at=started + budget_seconds - WRAP_UP_SECONDS)
        messages = [SystemMessage(RESEARCH_PROMPT), HumanMessage(_task(scheme_name, scheme_url, scraped, live, request_note))]
        async with asyncio.timeout(budget_seconds):
            async for state in graph.astream(
                {"messages": messages}, {"recursion_limit": 2 * MAX_TURNS + 2}, stream_mode="values"
            ):
                turns = _turns(state)
                tokens = sum((m.usage_metadata or {}).get("total_tokens", 0) for m in state["messages"] if isinstance(m, AIMessage))
    except TimeoutError:
        logger.warning(f"Research ran out of time after {turns} turns")
    except Exception as e:
        logger.error(f"Research failed after {turns} turns: {e}")
        if run.draft is None and _is_prompt_attack(e):
            raise PageAttack(str(e)) from e
    logger.info(
        f"Research: {turns} turns, {len(run.pages)} pages, {tokens} tokens, {time.monotonic() - started:.0f}s, "
        f"rejections={run.rejections}, open problems={list(run.problems)}"
    )
    return _result(run)
