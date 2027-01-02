"""What one research run works on: the draft, the state of the run, and the values it hands to the pipeline."""

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Literal, Optional
from urllib.parse import urlsplit

from app.clients.centres import Centre
from app.services import web_reader
from app.services.extraction import extract_contacts
from app.services.fact_check import (
    CHECKED_ON,
    Evidence,
    amount_sentences,
    find_quote,
    line_key,
    plain,
    sentences,
    statement,
    today,
)
from app.services.web_reader import Page
from pydantic import BaseModel, Field


MAX_REJECTIONS = 3
MAX_STEPS_WORDS = 110
MAX_ROUTES_WORDS = 200  # with several ways to apply or kinds of applicant, each in its own labelled bullet
NOT_ON_ONEMAP = "OneMap can't find it; check the postal code"
FORM_CHARS = 2900  # the Slack form cuts a longer field off
CLOSED = re.compile(r"\b(?:closed|ended|discontinued)\b", re.IGNORECASE)
SAYS_CLOSED = re.compile(  # about applications or the scheme, not an office that is closed on Sundays
    r"\b(?:applications?|rounds?|intakes?|windows?|period|scheme|programme|grant)\b[^.,;\n]*\b(?:closed|ended|discontinued)\b",
    re.IGNORECASE,
)
ROUND_CLOSED = re.compile(
    r"\bcannot apply now\b|\b(?:applications?|submissions?|rounds?|cycles?|intakes?|windows?|(?:grant|open) calls?|registrations?|enrolments?)\b"
    r"[^.;\n]*\b(?<!\bnot )(?<!\bnot yet )(?:closed|ended)\b|\b(?:now|currently|already) closed\b|\bclosed now\b",
    re.IGNORECASE,
)
NEXT_ROUND = re.compile(  # what a future date must be about. "Payments will be made in January" says nothing about applying
    r"\b(?:re-?)?open(?:s|ed|ing)?\b|\bnext (?:\w+ )?(?:one|round|intake|window|applications?)\b|\bdeadlines?\b|\bclosing dates?\b"
    r"|\bappl(?:y|ications?)\b[^.\n]*\b(?:from|by|before|until)\b"
    r"|\b(?:applications?|submissions?|rounds?|cycles?|intakes?|windows?|registrations?|enrolments?)\b[^.\n]*\b(?:starts?|begins?|runs?)\b",
    re.IGNORECASE,
)
ALL_YEAR = re.compile(
    r"\b(?:appl|accept|admi|enrol|regist|join|submi|transfer)\w*\b[^.\n]*\b(?:all year|year[- ]round|throughout the year|any ?time|rolling basis)\b",
    re.IGNORECASE,
)
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
MONTH_YEAR = re.compile(rf"\b(?:(\d{{1,2}}) )?({'|'.join(MONTHS)})[a-z]* (20\d\d)\b")
OPENERS = {
    "A", "All", "An", "Applications", "It", "Its", "New", "No", "Our", "Referrals", "Services", "The", "There", "These", "This",
}  # fmt: skip
STALE = re.compile(  # true when written, wrong once a round opens or closes
    r"\b(?:cannot|can't) (?:apply|join) now\b|\bnot (?:open yet|yet open)\b|\b(?:open|closed|suspended|paused) (?:right )?now\b|\bnow (?:open|closed)\b"
    r"|\bcurrently (?:open|closed|suspended|paused|not)\b|\bfor now\b|\bat the moment\b|\bthe next (?:window|round|intake) is\b"
    r"|\bopen(?:s|ing)? (?:soon|next (?:week|month|year))\b|\bapplications are open(?! (?:from|between|until|all year))\b",
    re.IGNORECASE,
)
SAYS_PAUSED = re.compile(
    r"suspend|cancel|\bpaus|(?:not|currently not) (?:currently )?(?:running|available|offered|operating|open)|unavailable|on hold|hiatus|temporarily closed"
    r"|\b(?:not|no longer|stopped|cannot|can't) (?:currently )?(?:be )?(?:accept|tak)|\bno new\b|fully (?:booked|subscribed)|"
    + web_reader.NOTICE.pattern,  # a notice copied as it is must count
    re.IGNORECASE,
)
PAUSE_WORDS = re.compile(r"suspend|cancel|paus|hiatus|halt|ceas|stop|hold|clos|available|running|offered|booked|subscribed|accept|taking", re.IGNORECASE)
SENTENCE_END = re.compile(r"(?<=[.!?])(?<!\bSt\.)(?<!\bDr\.)(?<!\bMr\.)(?<!\bMrs\.)(?<!\bNo\.)\s+")
LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")


class OtherCentre(BaseModel):
    address: str = Field(description="With its 6-digit postal code")
    phone: str = Field(default="", description="This centre's own number. Empty when the provider gives none")
    email: str = Field(default="", description="This centre's own email. Empty when the provider gives none")


class SchemeDraft(BaseModel):
    """The draft listing. Leave a field empty only where the instructions allow it."""

    scheme: str
    link: str
    agency: str
    image: str = ""
    address: str = ""
    phone: str = ""
    email: str = ""
    more_centres: List[OtherCentre] = Field(
        default_factory=list, description="When the scheme runs from several centres: all but the first, which goes in address, "
        "phone and email"
    )
    centres_left_out: str = Field(
        default="", description="Only for an update: why centres of the live listing are not in this draft, such as closed, not "
        "for this scheme, or private"
    )
    service_area: str = ""
    summary: str
    search_booster: str
    description: str
    eligibility: str
    how_to_apply: str
    evidence: List[Evidence] = Field(
        description="Proof for every line of eligibility and how_to_apply, and for every sentence of description with an amount "
        "or with a fact from a page other than link"
    )
    concern: Literal["none", "duplicate", "ended", "not_for_individuals", "not_a_scheme"] = "none"
    duplicate_of: str = Field(default="", description="Id of the listed scheme this duplicates")
    paused_notice: str = Field(
        default="", description="Only when this scheme isn't running now, or takes no new people until further notice: the "
        "notice, copied exactly. Empty when it runs, when only an application round has closed, and when the notice is about "
        "one group of applicants, such as non-citizens"
    )
    paused_url: str = Field(default="", description="The page with that notice")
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
    more_centres: Optional[List[OtherCentre]] = None
    centres_left_out: Optional[str] = None
    service_area: Optional[str] = None
    summary: Optional[str] = None
    search_booster: Optional[str] = None
    description: Optional[str] = None
    eligibility: Optional[str] = None
    how_to_apply: Optional[str] = None
    evidence: Optional[List[Evidence]] = None
    concern: Optional[Literal["none", "duplicate", "ended", "not_for_individuals", "not_a_scheme"]] = None
    duplicate_of: Optional[str] = None
    paused_notice: Optional[str] = None
    paused_url: Optional[str] = None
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
    areas: Dict[str, Optional[str]] = field(default_factory=dict)  # address -> planning area, so each is looked up once
    centres: List[Centre] = field(default_factory=list)  # the draft's more_centres that passed the check
    live_centres: List[Centre] = field(default_factory=list)
    live: Dict[str, Any] = field(default_factory=dict)  # the listing that an update is for
    proven: set = field(default_factory=set)  # lines that passed the second check, so they aren't checked again
    unproven: Dict[str, str] = field(default_factory=dict)  # lines of eligibility / how_to_apply to leave out
    left_out: List[str] = field(default_factory=list)  # conditions on the pages that the draft doesn't mention
    disagree: Dict[str, str] = field(default_factory=dict)  # line -> what another page says instead
    pause_agrees: Optional[bool] = None  # whether the second reader says that this scheme is paused; None when not checked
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


def is_test_site(url: str) -> bool:
    """A provider's own test copy of its site, such as dev.charity.sg. It can prove a draft, but readers are never sent there."""
    return bool(re.match(r"https?://(?:dev|staging|uat|test)\.", url, re.IGNORECASE))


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


def other_emails(run: Research) -> str:
    """Emails of another organisation given as the provider's own, when the provider's pages show one of its own."""
    draft = run.draft
    site = (urlsplit(draft.link).hostname or "").removeprefix("www.")

    def own(email: str) -> bool:
        domain = email.split("@")[1].lower()
        return f".{domain}".endswith(f".{site}") or f".{site}".endswith(f".{domain}")

    lines = [line for line in draft.how_to_apply.splitlines() if statement(line).lower().startswith("enquir")]
    given = extract_contacts("\n".join([draft.email, *lines])).emails
    others = list(dict.fromkeys(email for email in given if not own(email)))
    shown = {email for url, page in run.pages.items() if same_site(url, draft.link) for email in extract_contacts(page).emails}
    mine = sorted(filter(own, shown))
    if not (site and others and mine):
        return ""
    return f"{', '.join(others)} may belong to another organisation; {draft.agency}'s own pages show {', '.join(mine[:3])}"


def paused(run: Research) -> Optional[Dict[str, Any]]:
    """The notice that this scheme is paused and the page that has it, or None when no opened page does."""
    notice = run.draft.paused_notice.strip()
    for url in sorted(run.pages, key=lambda page: page != run.draft.paused_url) if notice else []:
        if find_quote(plain(run.pages[url]), notice, least=2):
            return {"notice": notice, "url": url}
    return None


def undated(text: str) -> str:
    """Without "As of December 2026," at the start. dated() adds it back at the end, so the model can't get the month wrong."""
    text = re.sub(rf"^{CHECKED_ON.pattern},?\s*", "", text, flags=re.IGNORECASE)
    return text[:1].upper() + text[1:]


def dated(text: str) -> str:
    """A pause with the month we checked. Nobody updates the page on the day that the scheme restarts."""
    if not SAYS_PAUSED.search(SENTENCE_END.split(text)[0]):
        return text
    text = undated(text)
    if text.split()[0] in OPENERS:  # any other first word may be a name
        text = text[0].lower() + text[1:]
    return f"As of {today():%B %Y}, {text}"


def quoted_elsewhere(draft: SchemeDraft) -> Dict[str, set]:
    """Sentences of the description with proof from pages other than the listing's own, and those pages. Each gets a citation, so
    each is checked. Only an entry for this very sentence counts: a borrowed one could put a number behind words that nobody
    compared."""
    pages: Dict[str, set] = {}
    for item in draft.evidence:
        if not same_page(item.url, draft.link):
            pages.setdefault(line_key(undated(statement(item.line))), set()).add(address_key(item.url))
    found = {each: pages.get(line_key(undated(statement(each)))) for each in sentences(draft.description)}
    return {sentence: urls for sentence, urls in found.items() if urls}


def checked_sentences(draft: SchemeDraft) -> List[str]:
    """Sentences of the description that need proof, as every line of eligibility and how_to_apply does."""
    return list(dict.fromkeys([*amount_sentences(draft.description), *quoted_elsewhere(draft)]))


def stale(draft: SchemeDraft, will_be_dated: bool = False) -> List[str]:
    """Phrases that will be wrong when someone reads them later, such as "not open yet". `will_be_dated`: dated() is still to
    come, and covers the first sentence of all but eligibility."""
    found = []
    for name in ("summary", "description", "eligibility", "how_to_apply"):
        sentences = re.split(r"(?<=[.!?])\s+|\n", getattr(draft, name))
        if will_be_dated and name != "eligibility":
            sentences = sentences[1:]
        found += [match.group() for each in sentences if (match := STALE.search(each)) and not CHECKED_ON.search(each)]
    return list(dict.fromkeys(found))


def round_closed(draft: SchemeDraft) -> bool:
    """Whether the draft says that applications have closed, and not when people can apply next. It goes by common wording, so it
    can be wrong: never drop or block a draft on it."""
    steps, description = (re.split(r"(?<=[.!?])\s+|\n", CHECKED_ON.sub("", LINK.sub(r"\1", text))) for text in (draft.how_to_apply, draft.description))
    if any(re.search(r"\bwhen\b.*\bopen", sentence, re.I) for sentence in steps):  # these steps don't read as if it is open now
        said_in = steps
    else:
        said_in = [*steps, *description]
    said = any(
        (found := ROUND_CLOSED.search(sentence)) and not re.search(r"\b(?:if|when|once|until|unless)\b", sentence[: found.start()], re.I)
        for sentence in said_in
    )
    checked = today()
    coming = any(
        ALL_YEAR.search(sentence)
        or NEXT_ROUND.search(sentence)
        and any(
            (int(year), MONTHS.index(month) + 1, int(day or 31)) > (checked.year, checked.month, checked.day)
            for day, month, year in MONTH_YEAR.findall(sentence)
        )
        for sentence in [*steps, *description]
    )
    return said and not coming


def steps_after_closing(draft: SchemeDraft) -> bool:
    """A draft that says that applications are closed, and still tells people how to apply step by step."""
    return round_closed(draft) and bool(re.search(r"(?m)^[ \t]*\d+[.)] ", draft.how_to_apply))


def local_format(phone: str) -> str:
    """6294 2350 or 1800 858 5885, however the page spaces it. Anything else stays as it is, for the check to reject."""
    digits = re.sub(r"[\s-]|^\+?65(?=[\s-]?\d{4}[\s-]?\d{4}$)", "", phone)
    if re.fullmatch(r"[3689]\d{7}", digits):
        return f"{digits[:4]} {digits[4:]}"
    return f"{digits[:4]} {digits[4:7]} {digits[7:]}" if re.fullmatch(r"1[89]00\d{7}", digits) else phone


def most_steps_words(steps: str) -> int:
    """How long how_to_apply may be. Labelled bullets, such as "- Schools: use Corppass", show that it differs by route or person."""
    return MAX_ROUTES_WORDS if len(re.findall(r"(?m)^- [^:\n]{2,60}: ", steps)) > 1 else MAX_STEPS_WORDS


def pause_kind(text: str) -> set:
    """How the text words a pause. A service that takes no new referrals isn't "suspended"."""
    return {word.lower().replace("taking", "accept") for word in PAUSE_WORDS.findall(text)}


def unread_notices(run: Research) -> str:
    """Notices on the pages behind a draft that reads as if the scheme is running."""
    if run.draft.paused_notice.strip():
        return ""
    found = {
        notice: url for url, page in run.pages.items() if same_site(url, run.draft.link) for notice in web_reader.notices(page)
    }
    return "; ".join(f'"{notice}" ({url})' for notice, url in list(found.items())[:3])


def bad_links(text: str, run: Research) -> Dict[str, str]:
    """Links in a text field that must not be shown: not found on an opened page, or not working."""
    written = re.findall(r"https?://[^\s)\]<>\"]+", run.text)  # a page's link list is cut short, its text is not
    known = {address_key(url) for url in [*run.links, *run.pages, *written]}
    bad = {}
    for _, url in LINK.findall(text):
        if is_test_site(url):
            bad[url] = "is on a test copy of the provider's site; link the live site"
        elif address_key(url) not in known:
            bad[url] = "is not a link on any page you opened"
        elif url not in run.pages and not run.working_links.setdefault(url, web_reader.link_works(url)):
            bad[url] = "does not open, or is a form that is closed or can't be checked; open it with read_page to see"
    return bad
