"""What one research run works on: the draft, the state of the run, and the values it hands to the pipeline."""

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Literal, Optional
from urllib.parse import urlsplit

from app.services import web_reader
from app.services.extraction import extract_contacts
from app.services.fact_check import (
    ASK,
    ASK_TEXT,
    PROVEN_FIELDS,
    Evidence,
    amount_sentences,
    claims,
    find_quote,
    keep_proven,
    plain,
)
from app.services.web_reader import Page
from pydantic import BaseModel, Field


MAX_REJECTIONS = 3
MAX_STEPS_WORDS = 110
CLOSED = re.compile(r"\b(?:closed|ended|discontinued)\b", re.IGNORECASE)
SAYS_CLOSED = re.compile(  # about applications or the scheme, not an office that is closed on Sundays
    r"\b(?:applications?|rounds?|intakes?|windows?|period|scheme|programme|grant)\b[^.,;\n]*\b(?:closed|ended|discontinued)\b",
    re.IGNORECASE,
)
LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")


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
    """State of one run, passed to every tool and hook as the agent's context. Tools add the pages they read, so a draft can
    be checked against them."""

    listed: Dict[str, dict] = field(default_factory=dict)
    name: str = ""  # as submitted; pages are searched for it
    target_id: Optional[str] = None
    known_images: set = field(default_factory=set)  # already shown on the site, so not fetched again
    pages: Dict[str, str] = field(default_factory=dict)
    opened: Dict[str, Page] = field(default_factory=dict)
    submitted_pdfs: List[str] = field(default_factory=list)  # linked or embedded in the submitted page
    draft: Optional[SchemeDraft] = None
    checker: Any = None  # the model that the second reader uses
    wrap_up_at: float = float("inf")  # when only submitting is still allowed
    problems: Dict[str, str] = field(default_factory=dict)
    planning_area: Optional[str] = None
    proven: set = field(default_factory=set)  # lines that passed the second check, so they aren't checked again
    unproven: Dict[str, str] = field(default_factory=dict)  # lines of eligibility / how_to_apply to leave out
    left_out: List[str] = field(default_factory=list)  # conditions on the pages that the draft doesn't mention
    shared_steps: str = ""  # other listings with the same steps or application form
    closing_removed: bool = False  # a line that says applications closed failed in this or an earlier draft
    double_checked: bool = False
    last_checked: Optional["Research"] = None  # copy of this state after the last full check
    links: set = field(default_factory=set)
    working_links: Dict[str, bool] = field(default_factory=dict)
    step_links: Dict[str, str] = field(default_factory=dict)  # link text -> address, from steps that passed the check
    rejections: int = 0
    compared: bool = False
    searched: bool = False
    search_failed: bool = False
    done: bool = False

    @property
    def text(self) -> str:
        return "\n".join(self.pages.values())

    @property
    def first_try(self) -> bool:
        return self.rejections == 0


def same_page(a: str, b: str) -> bool:
    def key(url: str) -> str:
        parts = urlsplit(url.lower())
        return parts.netloc.removeprefix("www.") + parts.path.rstrip("/")

    return key(a) == key(b)


def is_address(url: str) -> bool:
    """Whether the text parses as a web address, so later checks can take it apart."""
    try:
        return bool(urlsplit(url).hostname)
    except ValueError:
        return False


def same_site(a: str, b: str) -> bool:
    return (urlsplit(a).hostname or "").removeprefix("www.") == (urlsplit(b).hostname or "").removeprefix("www.")


def address_key(url: str) -> str:
    url = url.lower().replace("%28", "(").replace("%29", ")")
    return re.sub(r"^https?://(www\.)?", "", url).split("#")[0].rstrip("/.,)")


def on_page(number: str, text: str) -> bool:
    """Whether a page shows this phone number, however it is spaced, and not only as part of a longer number or an ID."""
    digits = r"[\s\-().\u00a0\u2010-\u2015]*".join(re.sub(r"\D", "", number))
    return bool(re.search(rf"(?<![\w-])(?:\+?65[\s-]*)?\(?{digits}(?!-?\w)", text))


def unknown_contacts(text: str, run: Research) -> List[str]:
    """Phones and emails written in a text field that no opened page shows."""
    found = extract_contacts(LINK.sub(r"\1", text))
    unknown = [phone for phone in found.phones if not on_page(phone, run.text)]
    return unknown + [email for email in found.emails if email.lower() not in run.text.lower()]


def bad_links(text: str, run: Research) -> Dict[str, str]:
    """Links in a text field that must not be shown: not found on an opened page, or not working."""
    written = re.findall(r"https?://[^\s)\]<>\"]+", run.text)  # a page's link list is cut short, its text is not
    known = {address_key(url) for url in [*run.links, *run.pages, *written]}
    bad = {}
    for _, url in LINK.findall(text):
        if address_key(url) not in known:
            bad[url] = "is not a link on any page you opened"
        elif url not in run.pages and not run.working_links.setdefault(url, web_reader.link_works(url)):
            bad[url] = "does not open, or is a form that is closed or can't be checked; open it with read_page to see"
    return bad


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


def result(run: Research) -> Optional[Dict[str, Any]]:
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
            bad = unknown_contacts(value[name], run)
            lines = [line for line in lines if not any(contact in line.replace(" ", "") for contact in bad)]
            for url in bad_links(value[name], run):
                lines = [re.sub(rf"\[([^\]]+)\]\({re.escape(url)}\)", r"\1", line) for line in lines]
        value[name] = keep_proven("\n".join(lines), run.unproven, ASK_TEXT[name].format(provider))
        if name == "how_to_apply":
            value[name] = _relink(value[name], run.step_links)
        if name == "how_to_apply" and "nquir" not in value[name] and (contacts := value["phone"] or value["email"]):
            value[name] += f"\n\nEnquiries: {contacts}"
        sources[name] = _source(value[name], run)
    for sentence in {*amount_sentences(value["description"])} & {*run.unproven}:  # whole sentences only
        value["description"] = re.sub(rf"(?m)^- {re.escape(sentence)}\n?|{re.escape(sentence)} ?", "", value["description"])
    value["description"] = re.sub(r"[ \t]+$", "", re.sub(r"\n{3,}", "\n\n", value["description"]), flags=re.MULTILINE).strip()
    value["how_to_apply"] = re.sub(r"\b1800((?:[\s-]?\d){7})\b", _toll_free, value["how_to_apply"])
    notes = [value["notes"]] if value["notes"] else []
    hidden = (*PROVEN_FIELDS, "documents", "form link", "left out", "shared steps", "dates")
    notes += [f"Check {name}: {problem}." for name, problem in run.problems.items() if name not in hidden]
    if (words := len(LINK.sub(r"\1", value["how_to_apply"]).split())) > MAX_STEPS_WORDS + 10:  # a few come from our own edits
        notes.append(f"How to apply is long ({words} words); shorten it.")
    notes += [f'Removed "{line}": {reason}.' for line, reason in run.unproven.items() if line not in value["description"]]
    if run.shared_steps:
        notes.append(f"Also used by {run.shared_steps}: check that each step is for this scheme.")
    if run.left_out:
        notes.append(f"Pages also say: {'; '.join(run.left_out)}.")
    to_check = [
        f"{name.replace('_', ' ')} {'is only partly known' if claims(value[name]) else 'could not be confirmed'}"
        for name in PROVEN_FIELDS
        if ASK.search(value[name])
    ]
    if run.closing_removed and not SAYS_CLOSED.search(f"{value['description']}\n{value['how_to_apply']}"):
        to_check.append("a line that says applications closed or the scheme ended was removed")
    if run.search_failed:
        to_check.append("web search was not available, so check that the scheme still runs")
    if not run.double_checked:
        to_check.append("eligibility and how to apply were not double-checked")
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
        "link_text": next((text for url, text in run.pages.items() if same_page(url, value["link"])), ""),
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
