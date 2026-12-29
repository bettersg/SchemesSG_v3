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
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Annotated, Any, Dict, List, Literal, Optional, TypedDict
from urllib.parse import urlsplit

from app.clients.onemap import PlanningAreaService
from app.services import web_reader
from app.services.extraction import extract_contacts, is_generic_email
from app.services.fact_check import (
    ASK,
    ASK_TEXT,
    BLAME,
    PROVEN_FIELDS,
    Evidence,
    about_scheme,
    amount_sentences,
    check_lines,
    claims,
    evidence_for,
    find_quote,
    keep_proven,
    line_key,
    missing_proof,
    name_provider,
    plain,
    replace_line,
    statement,
    unknown_amounts,
    usable_correction,
)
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
WRAP_UP_SECONDS = 60  # kept back so the model can still submit when time runs short
PAGE_CHARS = 7000
SUBMITTED_PAGE_CHARS = 12000
LIVE_FIELDS = (
    "scheme", "agency", "link", "image", "address", "planning_area", "phone", "email", "description", "eligibility",
    "how_to_apply", "summary", "search_booster", "service_area", "status",
)  # fmt: skip
MAX_STEPS_WORDS = 110
CLOSED = re.compile(r"\b(?:closed|ended|discontinued)\b", re.IGNORECASE)
SAYS_CLOSED = re.compile(  # about applications or the scheme, not an office that is closed on Sundays
    r"\b(?:applications?|rounds?|intakes?|windows?|period|scheme|programme|grant)\b[^.,;\n]*\b(?:closed|ended|discontinued)\b",
    re.IGNORECASE,
)
FORM_CHARS = 2900  # the Slack form cuts a longer field off
LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
PLAIN_ADDRESS = re.compile(r"https?://\S+|\b(?:[\w-]+\.)+(?:sg|com|org|net)\b(?:/\S*)?", re.IGNORECASE)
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
    evidence: List[Evidence] = Field(
        description="Proof for every line of eligibility and how_to_apply, and every sentence of description with an amount"
    )
    concern: Literal["none", "duplicate", "ended", "not_for_individuals", "not_a_scheme"] = "none"
    duplicate_of: str = Field(default="", description="Id of the listed scheme this duplicates")
    notes: str = ""


class DraftChanges(BaseModel):
    """Only the fields to change. New evidence is added to what was submitted before."""

    scheme: Optional[str] = None
    link: Optional[str] = None
    agency: Optional[str] = None
    image: Optional[str] = None
    address: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    service_area: Optional[str] = None
    summary: Optional[str] = None
    search_booster: Optional[str] = None
    description: Optional[str] = None
    eligibility: Optional[str] = None
    how_to_apply: Optional[str] = None
    evidence: Optional[List[Evidence]] = None
    concern: Optional[Literal["none", "duplicate", "ended", "not_for_individuals", "not_a_scheme"]] = None
    duplicate_of: Optional[str] = None
    notes: Optional[str] = None


@dataclass
class Research:
    """State of one run. Tools add the pages they read, so a draft can be checked against them."""

    listed: Dict[str, dict]
    name: str = ""  # as submitted; pages are searched for it
    target_id: Optional[str] = None
    known_images: set = field(default_factory=set)  # already shown on the site, so not fetched again
    pages: Dict[str, str] = field(default_factory=dict)
    opened: Dict[str, Page] = field(default_factory=dict)
    submitted_pdfs: List[str] = field(default_factory=list)  # linked or embedded in the submitted page
    draft: Optional[SchemeDraft] = None
    problems: Dict[str, str] = field(default_factory=dict)
    planning_area: Optional[str] = None
    proven: set = field(default_factory=set)  # lines that passed the second check, so they aren't checked again
    unproven: Dict[str, str] = field(default_factory=dict)  # lines of eligibility / how_to_apply to leave out
    left_out: List[str] = field(default_factory=list)  # conditions on the pages that the draft doesn't mention
    closing_removed: bool = False  # a line that says applications closed failed in this or an earlier draft
    double_checked: bool = False
    last_checked: Optional["Research"] = None  # copy of this state after the last full check
    links: set = field(default_factory=set)
    working_links: Dict[str, bool] = field(default_factory=dict)
    step_links: Dict[str, str] = field(default_factory=dict)  # link text -> address, from steps that passed the check
    rejections: int = 0
    compared: bool = False
    searched: bool = False
    done: bool = False

    @property
    def text(self) -> str:
        return "\n".join(self.pages.values())


def _plain_link(match: re.Match) -> str:
    return "](" + match[1].replace("(", "%28").replace(")", "%29") + ")"


def _split(value: str) -> List[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _same_page(a: str, b: str) -> bool:
    def key(url: str) -> str:
        parts = urlsplit(url.lower())
        return parts.netloc.removeprefix("www.") + parts.path.rstrip("/")

    return key(a) == key(b)


def _address_key(url: str) -> str:
    url = url.lower().replace("%28", "(").replace("%29", ")")
    return re.sub(r"^https?://(www\.)?", "", url).split("#")[0].rstrip("/.,)")


def _unknown_contacts(text: str, run: Research, digits: str) -> List[str]:
    """Phones and emails written in a text field that no opened page shows."""
    found = extract_contacts(LINK.sub(r"\1", text))
    unknown = [phone for phone in found.phones if phone not in digits]
    return unknown + [email for email in found.emails if email.lower() not in run.text.lower()]


def _bad_links(text: str, run: Research) -> Dict[str, str]:
    """Links in a text field that must not be shown: not found on an opened page, or not working."""
    known = {_address_key(url) for url in [*run.links, *run.pages]}
    bad = {}
    for _, url in LINK.findall(text):
        if _address_key(url) not in known:
            bad[url] = "is not a link on any page you opened"
        elif url not in run.pages and not run.working_links.setdefault(url, web_reader.link_works(url)):
            bad[url] = "does not open, or is a form that is closed or can't be checked; open it with read_page to see"
    return bad


def _link_problems(text: str, run: Research) -> List[str]:
    problems = [f"{url} {reason}" for url, reason in _bad_links(text, run).items()]
    rest = re.sub(r"[\w.+-]+@[\w.-]+", "", LINK.sub("", text))
    if plain_address := PLAIN_ADDRESS.search(rest):
        problems.append(f"{plain_address.group()} can't be clicked; write it as [name of the page](full address)")
    if re.search(r"\[(?:click )?(?:here|link|this link)\]\(", text, re.IGNORECASE):
        problems.append("name the page in the link text, not here")
    return problems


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
    if (words := len(LINK.sub(r"\1", draft.how_to_apply).split())) > MAX_STEPS_WORDS:
        problems["how_to_apply"] = f"is {words} words; aim for 80, and never over {MAX_STEPS_WORDS}. Leave out what the form explains"
    for name in ("description", *PROVEN_FIELDS):
        if len(getattr(draft, name)) > FORM_CHARS:
            problems[name] = f"is over {FORM_CHARS} characters, and the form cuts the rest off"
        elif links := _link_problems(getattr(draft, name), run):
            problems[name] = "; ".join(links)
    for name in ("description", "eligibility", "how_to_apply"):
        if re.search(r"[•●◦▪]|\*\*", getattr(draft, name)):
            problems[name] = 'use "- " for bullets, and no bold'
    if blame := BLAME.search(draft.description):
        problems["description"] = f'"{blame.group()}" blames the provider; leave the gap out, or say who to ask'

    digits = _digits(run.text)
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

    for name in ("description", *PROVEN_FIELDS):
        if unknown := _unknown_contacts(getattr(draft, name), run, digits):
            problems.setdefault(name, f"{', '.join(unknown)} is not on any page you opened")
    if amounts := unknown_amounts(f"{draft.summary}\n{draft.description}", run.pages):
        problems.setdefault("description", f"{', '.join(amounts)} is not on any page you opened")

    if draft.link and not any(_same_page(draft.link, url) for url in run.pages):
        problems["link"] = "open this page first, to check that it works"
    if draft.image and draft.image not in run.known_images and (reason := web_reader.image_problem(draft.image)):
        problems["image"] = f"can't be used: {reason}"
    run.planning_area = None
    if not draft.address:
        problems["address"] = (
            "is empty, so the scheme gets no planning area. Find the organisation's own office: look at its contact page, "
            "footer and annual report, then search the web"
        )
    else:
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


def _unopened_pdfs(run: Research) -> str:
    """The submitted page's PDFs, when none was opened. They often hold what the page leaves out."""
    if run.submitted_pdfs and not any(web_reader.PAGE_MARK.search(page.text) for page in run.opened.values()):
        return (
            f"open the ones on the submitted page that may be about this scheme: {', '.join(run.submitted_pdfs[:5])}. "
            "If none is, change nothing"
        )
    return ""


def _unlinked_form(run: Research, first_try: bool) -> str:
    """Links for a form or portal that the steps name without one. On the first try, also those that the pages behind the
    steps link to and the steps leave out."""
    steps = run.draft.how_to_apply
    linked = " ".join(f"{label} {url}" for label, url in LINK.findall(steps)).lower()
    named = [word for word in ("form", "portal", "bright") if re.search(rf"\b{word}s?\b", LINK.sub("", steps), re.I) and word not in linked]
    if not named and not first_try:
        return ""
    wanted = re.compile("|".join(named) if named else r"\bforms?\b|portal|bright", re.IGNORECASE)
    quotes = [item.quote for line in claims(steps) for item in evidence_for(line, run.draft.evidence)]
    found = {}
    for page in dict.fromkeys(run.pages.values()):
        if named or any(find_quote(plain(page), quote) for quote in quotes):
            for label, url in LINK.findall(page):
                words = re.sub(r"platform|information|perform", "", f"{label} {url}", flags=re.IGNORECASE)
                if wanted.search(words) and url.lower() not in linked:
                    found.setdefault(_address_key(url), f"[{label[:50]}]({url})")
    if not found:
        return ""
    return (
        f"pages you opened link {', '.join(list(found.values())[:8])}. Link each one that a step uses, where the step names it. "
        "If none is for this scheme, change nothing"
    )


async def _second_check(run: Research, checker, lines: List[str], first_try: bool) -> tuple:
    """Check lines against the pages. A partly right line is replaced by the checker's wording once that passes too."""
    draft = run.draft
    listing = f"{draft.description}\n\n{draft.eligibility}\n\n{draft.how_to_apply}"
    counted = about_scheme(draft.evidence, run.pages, [draft.scheme, run.name], draft.link)
    failed, left_out = await check_lines(
        checker,
        draft.scheme,
        listing,
        lines,
        counted,
        run.pages,
        unquoted_from=draft.link if first_try else "",
        was_missing=run.left_out,
    )
    run.proven |= {line_key(line) for line in lines if line not in failed}

    better = {line: usable_correction(line, check, counted, run.pages) for line, check in failed.items()}
    better = {line: text for line, text in better.items() if text}
    evidence = [
        item.model_copy(update={"line": text})
        for line, text in better.items()
        for item in evidence_for(line, counted)
    ]
    wrong, _ = await check_lines(checker, draft.scheme, listing, list(better.values()), evidence, run.pages)
    for line, text in better.items():
        if text in wrong:
            continue
        fixed = {name: replace_line(getattr(draft, name), line, text) for name in PROVEN_FIELDS}
        fixed["description"] = draft.description.replace(line, text)
        if all(value == getattr(draft, name) for name, value in fixed.items()):
            continue  # not applied, so the wrong line must stay marked
        for name, value in fixed.items():
            setattr(draft, name, value)
        draft.evidence.extend(item for item in evidence if item.line == text)
        run.proven.add(line_key(text))
        del failed[line]
    return failed, left_out


async def _prove(run: Research, checker) -> None:
    """Check every line of eligibility and how_to_apply: first that its quote is real, then what it says."""
    draft = run.draft
    first_try = run.rejections == 0
    run.unproven, run.double_checked = {}, False
    amounts = amount_sentences(draft.description)
    lines = [line for name in PROVEN_FIELDS for line in claims(getattr(draft, name))] + amounts
    run.unproven.update(
        missing_proof(lines, draft.evidence, run.pages, run.proven, [draft.scheme, run.name], draft.link, amounts)
    )
    run.unproven.update({line: "blames the provider; say who to ask instead" for line in lines if BLAME.search(line)})
    lines = [line for line in lines if line not in run.unproven and line_key(line) not in run.proven]
    try:
        failed, left_out = await _second_check(run, checker, lines, first_try)
        run.unproven.update({line: check.reason for line, check in failed.items()})
        run.left_out = left_out
        run.double_checked = True
    except Exception as e:
        logger.warning(f"Second check of eligibility and how_to_apply failed: {e}")
    run.closing_removed |= any(CLOSED.search(line) for line in run.unproven)
    fields = {name: getattr(draft, name) for name in (*PROVEN_FIELDS, "description")}
    for name, text in fields.items():
        wrong = [f'"{line}" {reason}' for line, reason in run.unproven.items() if line in text]
        if wrong:
            run.problems.setdefault(name, "; ".join(wrong))
    for name in PROVEN_FIELDS:
        if ASK.search(fields[name]) and first_try:
            run.problems.setdefault(name, "look once more: open pages on referral, admission, services, FAQ and forms, "
                                          "and any page linked as apply, join or contact. Keep each rule and step that they give for "
                                          "this scheme or one of its services. Use this text only for what none of them says")
    if run.left_out and first_try:  # asked once; after that the reviewer is told instead
        run.problems.setdefault("left out", "; ".join(run.left_out))


def _tools(run: Research, checker) -> List[StructuredTool]:
    def read_page(url: str, find: str = "") -> str:
        """Open a web page, form or PDF. Returns its text, phones, emails, addresses, logo candidates, documents and links,
        and where it names the submitted scheme, even in a drop-down or collapsed section. For a long document, give find:
        words to look for, such as "home care eligibility subsidy". Also use find for another name of the scheme."""
        page = run.opened.get(url) or web_reader.read_page(url)
        if page.error:
            run.links.update(re.findall(r"https?://[^\s)]+?(?=[.,]?(?:\s|$))", page.error))  # a closed form can name the new one
            return f"Could not read {url}: {page.error}"
        shown = web_reader.describe(page, PAGE_CHARS, find, run.name)  # can add hidden text to page.text
        run.opened[url] = page
        run.pages[url] = run.pages[page.url] = page.text
        run.links.update(target for target, _ in [*page.links, *page.documents])
        return shown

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

    async def submit_draft(**fields: Any) -> str:
        """Submit the finished draft. Returns "Accepted", or problems to fix with revise_draft."""
        return await review(SchemeDraft(**fields))

    async def revise_draft(**changes: Any) -> str:
        """Fix the submitted draft: give only the fields that change. Returns "Accepted", or what is still wrong."""
        if run.draft is None:
            return "Nothing to revise yet. Use submit_draft."
        changes = {name: value for name, value in changes.items() if value is not None}
        changes["evidence"] = [*(changes.get("evidence") or []), *run.draft.evidence]
        return await review(run.draft.model_copy(update=changes))

    async def review(draft: SchemeDraft) -> str:
        spaced = {name: re.sub(r"[ \t\u00a0]+", " ", getattr(draft, name)) for name in ("description", *PROVEN_FIELDS)}
        # Markdown also allows (<address>), which the link checks and Slack don't read
        spaced = {name: re.sub(r"\]\(<([^>\s]+)>\)", _plain_link, text) for name, text in spaced.items()}
        named = {name: name_provider(spaced[name], draft.agency, draft.scheme) for name in PROVEN_FIELDS}
        run.draft = draft = draft.model_copy(update={**spaced, **named})
        run.problems = check_draft(run.draft, run)
        first_try = run.rejections == 0
        await _prove(run, checker)
        bad = _bad_links(draft.how_to_apply, run)
        passed = [line for line in draft.how_to_apply.splitlines() if line_key(statement(line)) in run.proven]
        run.step_links.update({label: url for label, url in LINK.findall("\n".join(passed)) if url not in bad})
        if run.double_checked:
            run.last_checked = replace(run, problems=dict(run.problems), last_checked=None)
        if first_try and (advice := _unopened_pdfs(run)):
            run.problems["documents"] = advice
        if run.rejections < 2 and (advice := _unlinked_form(run, first_try)):
            run.problems["form link"] = advice
        if not run.problems:
            run.done = True
            return "Accepted"
        run.rejections += 1
        if run.rejections >= MAX_REJECTIONS:
            run.done = True
        return "Fix these with revise_draft:\n" + "\n".join(f"- {k}: {v}" for k, v in run.problems.items())

    tools = [read_page, find_listed_schemes]
    if web_reader.exa_enabled():
        tools.append(web_search)
    return [StructuredTool.from_function(tool) for tool in tools] + [
        StructuredTool.from_function(coroutine=submit_draft, args_schema=SchemeDraft),
        StructuredTool.from_function(coroutine=revise_draft, args_schema=DraftChanges),
    ]


class AgentState(TypedDict):
    messages: Annotated[list, add_messages]


def _turns(state: AgentState) -> int:
    return sum(isinstance(message, AIMessage) for message in state["messages"])


def build_graph(run: Research, model, wrap_up_at: float):
    """agent -> tools -> agent, until a draft is accepted or the turns run out."""
    tools = _tools(run, model)
    explore = model.bind_tools(tools, tool_choice="required")
    submit_only = {name: model.bind_tools(tools, tool_choice=name) for name in ("submit_draft", "revise_draft")}

    async def agent(state: AgentState) -> dict:
        short = _turns(state) >= MAX_TURNS - MAX_REJECTIONS or time.monotonic() >= wrap_up_at
        last = submit_only["revise_draft" if run.draft else "submit_draft"]
        return {"messages": [await (last if short else explore).ainvoke(state["messages"])]}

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
        page = web_reader.parse_scraped(text, scheme_url)
        page.logos = [scraped["logo_url"]] if scraped.get("logo_url") else page.logos
        parts.append(
            "Already opened: the submitted page and some pages it links to.\n"
            + web_reader.describe(page, SUBMITTED_PAGE_CHARS)
        )
    else:
        parts.append(f"The submitted page could not be read ({scraped.get('error') or 'no text'}).")
    return "\n\n".join(parts)


def _digits(text: str) -> str:
    """Text with separators between digits removed, so +65 6294-2350 contains 62942350."""
    return re.sub(r"(?<=\d)[\s\-().\u00a0\u2010-\u2015]+(?=\d)", "", text)


def _toll_free(match: re.Match) -> str:
    digits = re.sub(r"\D", "", match.group(1))
    return f"1800 {digits[:3]} {digits[3:]}"


def _source(text: str, run: Research) -> Optional[str]:
    """The page that most lines of a field are quoted from, so the reviewer can check it with one click. For a PDF, the
    link opens at the right page."""
    pages = []
    for item in run.draft.evidence:
        if item.line.strip("-0123456789. ") not in text:
            continue
        for url, page in run.pages.items():
            if found := find_quote(plain(page), item.quote):
                number = web_reader.pdf_page(plain(page), found.start())
                pages.append(f"{url}#page={number}" if number else url)
                break
    return max(set(pages), key=pages.count) if pages else None


def _relink(text: str, links: Dict[str, str]) -> str:
    """Put back a checked link that a later rewrite of the same words dropped."""
    for label, url in links.items():
        if url not in text and f"[{label}](" not in text:
            parts = re.split(r"(\[[^\]]+\]\([^)]+\))", text)  # odd items are links already
            for i in range(0, len(parts), 2):
                parts[i], done = re.subn(rf"(?<!\w){re.escape(label)}(?!\w)", lambda _: f"[{label}]({url})", parts[i], count=1)
                if done:
                    break
            text = "".join(parts)
    return text


def _result(run: Research) -> Optional[Dict[str, Any]]:
    """The last draft as pipeline values. A contact, link, logo or address that failed its check is left out."""
    draft = run.draft
    if draft is None:
        return None
    unusable = {name for name in ("phone", "email", "image", "address", "link", "duplicate_of") if name in run.problems}
    value = {name: "" if name in unusable else text.strip() for name, text in draft.model_dump(exclude={"evidence"}).items()}
    sources = {}
    provider = value["agency"] if 2 <= len(value["agency"]) <= 90 else "the provider"
    for name in PROVEN_FIELDS:
        # An unknown contact can sit on the enquiries line, which has no quote of its own
        lines = value[name].splitlines()
        if name in run.problems:
            bad = _unknown_contacts(value[name], run, _digits(run.text))
            lines = [line for line in lines if not any(contact in line.replace(" ", "") for contact in bad)]
            for url in _bad_links(value[name], run):
                lines = [re.sub(rf"\[([^\]]+)\]\({re.escape(url)}\)", r"\1", line) for line in lines]
        value[name] = keep_proven("\n".join(lines), run.unproven, ASK_TEXT[name].format(provider))
        if name == "how_to_apply":
            value[name] = _relink(value[name], run.step_links)
        if name == "how_to_apply" and "nquir" not in value[name] and (contacts := value["phone"] or value["email"]):
            value[name] += f"\n\nEnquiries: {contacts}"
        sources[name] = _source(value[name], run)
    value["how_to_apply"] = re.sub(r"\b1800((?:[\s-]?\d){7})\b", _toll_free, value["how_to_apply"])
    notes = [value["notes"]] if value["notes"] else []
    hidden = (*PROVEN_FIELDS, "documents", "form link", "left out")
    notes += [f"Check {name}: {problem}." for name, problem in run.problems.items() if name not in hidden]
    if (words := len(LINK.sub(r"\1", value["how_to_apply"]).split())) > MAX_STEPS_WORDS + 10:  # a few come from our own edits
        notes.append(f"How to apply is long ({words} words); shorten it.")
    notes += [f'Removed "{line}": {reason}.' for line, reason in run.unproven.items() if line not in value["description"]]
    if run.left_out:
        notes.append(f"Pages also say: {'; '.join(run.left_out)}.")
    to_check = [
        f"{name.replace('_', ' ')} {'is only partly known' if claims(value[name]) else 'could not be confirmed'}"
        for name in PROVEN_FIELDS
        if ASK.search(value[name])
    ]
    if run.closing_removed and not SAYS_CLOSED.search(f"{value['description']}\n{value['how_to_apply']}"):
        to_check.append("a line that says applications closed or the scheme ended was removed")
    if not run.double_checked:
        to_check.append("eligibility and how to apply were not double-checked")
    elif any(line in value["description"] for line in run.unproven):
        to_check.append("an amount in the description is not confirmed")
    if not (value["address"] and run.planning_area):
        to_check.append("no confirmed address, so no planning area")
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
            "to_check": to_check,
            "field_sources": sources,
            "evidence": [item.model_dump() for item in draft.evidence],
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
    budget_seconds: float = 200,
) -> Optional[Dict[str, Any]]:
    """Research one scheme. Returns pipeline values, or None when there is no usable draft.

    Raises only PageAttack, so the pipeline doesn't trust the page's contacts either.
    """
    if not (os.getenv("AZURE_OPENAI_API_KEY_SEA") and os.getenv("AZURE_OPENAI_ENDPOINT_SEA")):
        logger.warning("Azure OpenAI not configured, skipping research")
        return None
    started = time.monotonic()
    run = Research(listed={}, name=scheme_name, target_id=target_scheme_id)
    turns = tokens = 0
    try:
        every = await asyncio.to_thread(_listed_schemes, db)
        live = every.get(target_scheme_id) if target_scheme_id else None
        run.known_images = {s.get("image") for s in every.values() if s.get("status") != "retired"}
        run.listed = {i: s for i, s in every.items() if s.get("status") not in ("retired", "inactive")}
        for url, text in [
            *((page["url"], page["text"]) for page in scraped.get("pages") or []),
            (scheme_url, scraped.get("content") or ""),
        ]:
            if text and url not in run.pages:
                page = web_reader.parse_scraped(text, url)
                run.pages[url] = page.text
                run.links.update(target for target, _ in [*page.links, *page.documents])
                if url == scheme_url or not run.submitted_pdfs:
                    run.submitted_pdfs = [target for target, _ in page.documents]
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
        if not run.double_checked and run.last_checked:  # stopped in the middle of a check: use the draft that passed one
            run = run.last_checked
    except Exception as e:
        logger.error(f"Research failed after {turns} turns: {e}")
        if run.draft is None and _is_prompt_attack(e):
            raise PageAttack(str(e)) from e
    logger.info(
        f"Research: {turns} turns, {len(run.pages)} pages, {tokens} tokens, {time.monotonic() - started:.0f}s, "
        f"rejections={run.rejections}, open problems={list(run.problems)}"
    )
    return _result(run)
