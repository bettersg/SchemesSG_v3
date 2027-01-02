"""
Monthly content-change check (issue #407).

For one scheme:
1. Skip it when the weekly link check marked the link suspect or inactive.
2. Scrape the scheme link. A failed scrape adds 1 to ``content_check_fail_streak``; nothing else
changes and the AI is not called.
A "page not found" or maintenance page counts as a failed scrape (``error_page``). When a site refuses our
browser, Exa reads the page instead, if it can.
3. Fingerprint each page: a SHA-256 hash of its main text (crawl4ai's pruning filter drops menus,
sidebars and footers), normalised to lowercase words and numbers. The phones/emails on the
full page text are kept too, because footers often hold them.
4. No hashes stored yet, the scheme's link changed since, or the stored page was an error page: save
them as the baseline (no AI). Whoever changed the link has read the new page.
5. Otherwise a page is changed when its hash differs or its URL is new. Only changed pages go to
the AI reviewer, as word diffs (added and unchanged text as the page writes it, so suggested
values keep their capitals and punctuation), with the stored fields; it says which fields are now out of
date. Phone/email are checked by regex on every run, even when no hash changed.
6. When a field is out of date, or a contact that the listing shows left the page, the research agent, the
one that new schemes get, reads the scheme's pages, forms and PDFs (#606) and drafts the whole listing. Every
field where its draft differs from the live listing is suggested, with its sources (#637). The reviewer's own
values are never used. Without a draft nothing is written, and the monthly job tries the scheme again at the end.
7. Not flagged: the new hashes and contacts are saved. Flagged: the old ones stay, so the change
is found again until a volunteer acts, and a ``contentChecks`` record holds the
suggestions and what the volunteer should know about them (``review_notes``).

Firestore:
- ``schemes/<id>``: content_pages ([{url, hash, contacts}]), last_content_checked,
content_check_fail_streak (only while failing). Normalized text is stored separately in ``schemeContent/<id>``.
``scraped_text`` and ``last_scraped_update`` are never touched.
- ``contentChecks/<id>``: one record per flag.

Prompt, filters and contact check were chosen in the trial (Notion "#407 AI reviewer test");
the prompt was adapted from reading a diff to reading whole changed pages.
"""

import asyncio
import difflib
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app import taxonomy
from app.clients.centres import NO_AREA, Centre, read_centres, same_place, to_fields
from app.services.citations import strip
from app.services.extraction import extract_contacts
from app.services.fact_check import keep_live_rules
from app.services.llm_extractor import tag_taxonomy
from app.services.research_agent import PageAttack, is_prompt_attack, research_scheme
from app.services.research_result import CLOSING_REMOVED
from app.services.web_reader import MIN_TEXT_CHARS, exa_page_text
from loguru import logger


SCHEMES = "schemes"
CHECKS = "contentChecks"
CONTENT_TEXTS = "schemeContent"
MAX_SNAPSHOT_BYTES = 900_000
DIFF_TRUNCATION_MARKER = "\n\n... [diff truncated to stay within Firestore 1MB limit]"
SNAPSHOT_TRUNCATION_MARKER = "\n\n... [text truncated to stay within Firestore 1MB limit]"

SKIP_STATUSES = ("inactive", "retired")

REVIEW_MODEL = "gpt-5.4-mini"
PROMPT_VERSION = "v6-cased-diff"
# Fields the reviewer sees and may update: the extractor's content fields plus regex phone/email.
CONTENT_FIELDS = (
    "llm_description",
    "summary",
    "eligibility",
    "how_to_apply",
    "agency",
    "address",
    "phone",
    "email",
    "who_is_it_for",
    "what_it_gives",
    "scheme_type",
    "service_area",
    "search_booster",
)
REGEX_FIELDS = ("phone", "email")

# The agent words these differently on every run, so on their own they are no reason for a row
SIDE_FIELDS = {"search_booster", *taxonomy.FIELDS}
RESEARCH_SECONDS = 400  # nobody is waiting, as they are for a submission

CONCERNS = {
    "duplicate": "Looks like a duplicate",
    "ended": "This scheme seems to have ended",
    "not_a_scheme": "Doesn't look like a scheme",
}
PAGE_ATTACK = (
    "A page has text that tries to control AI tools, so no new values are suggested. "
    "Check the site and its contacts yourself."
)

TRACKER_PATTERNS = ("pixel.wp.com",)  # tracking pixels change on every load
TRACKING_PARAMS = re.compile(r"^(utm_|fbclid$|gclid$)")
HTML_TAG = re.compile(r"<[a-zA-Z][^>]*>")
URLS = re.compile(r"\]\([^)]*\)|<https?://[^>]*>|https?://\S+")
MARKDOWN_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
IMAGES = re.compile(r"!\[[^\]]*\]\([^)]*\)")
WORDS = re.compile(r"\$?[^\W_]+(?:[.,][0-9]+)*")  # words and numbers; keeps $3,500 / 1.50 intact
SOURCES = re.compile(r"\]\((https?://[^\s)]+)")
LAST_SPACE = re.compile(r"\s(?=\S*$)")  # last whitespace in a searched span
# What a website shows in place of the scheme, as normalized words. Each one was found in a stored page (#637).
ERROR_PAGE = re.compile(
    r"\b(?:page not found|404 not found|page you (?:requested|(?:are|were|re) looking for)|website firewall"
    r"|access denied|request could not be satisfied|might be a robot|website is under maintenance)\b"
)
ERROR_PAGE_CHARS = 1200  # a longer page has the scheme on it too
REFUSED = ("website firewall", "access denied", "request could not be satisfied", "might be a robot")
EXA = "exa"
CONTACT_JUNK = re.compile(r"sentry|wixpress|example\.", re.I)  # tracking-code "emails", placeholders

REVIEW_SYSTEM = """You review the source web pages of a Singapore social service scheme listed on SchemesSG.

The user message gives the scheme's currently stored fields and word diffs of changed source pages. Each page starts with "Page: <URL>". Lines beginning with + are newly added text; lines beginning with - were removed. Unmarked context is unchanged. Quotes must come from added (+) text; remove the diff marker when quoting. Removed (-) text is normalized to lowercase words and numbers. Added and unchanged text is as the page writes it, without links or line breaks: copy updated values from it with their capitals and punctuation.

Decide which stored fields are now out of date because of what the pages say. For each one, give the updated value, a short quote from the page text that shows the change, and the URL of the page it came from. If no stored field needs updating, return an empty list.

Only suggest a change to a field when the page text shows that a stored fact about this scheme is no longer true, or when the page gives important information about this scheme that the stored field lacks. Do not suggest changes for rewording or formatting, or for information about other programmes or the organisation in general.

When suggesting a change, keep the stored field's structure and wording and change only what is needed. If the stored field is empty, use your own structure.

Do not suggest changes to phone or email; those are checked separately.

The quote must be copied from the page text and must show the change.

Field definitions:
{field_defs}

Return only a JSON object, no other text:
{{"changes": [{{"field": "<field name>", "new_value": <updated value>, "quote": "<short quote>", "page_url": "<page URL>"}}]}}"""

REVIEW_USER = """Scheme: {name} ({agency})

Stored fields:
{fields}

Changed page diffs (with surrounding context):
{pages}"""


class ReviewError(Exception):
    """The AI reviewer gave no usable answer (API error, bad JSON, input too large)."""


#### Pages and hashes


def norm_url(url: str) -> str:
    """Make URLs comparable: lowercase host, drop #fragment, tracking params and trailing slash."""
    parts = urlsplit(url or "")
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if not TRACKING_PARAMS.match(k)])
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), query, ""))


def clean_text(text: str) -> str:
    """Page text as checked month to month. HTML (Pydoll fallback) is converted to words first,
    the same way the extractor does; tracker lines are dropped."""
    if HTML_TAG.search(text or ""):
        from app.services.llm_extractor import _html_to_text

        text = _html_to_text(text)
    return "\n".join(line for line in (text or "").splitlines() if not any(t in line for t in TRACKER_PATTERNS))


def _words(value: Any) -> str:
    """Lowercase words and numbers only: no links, punctuation, spacing or line breaks."""
    text = ", ".join(map(str, value)) if isinstance(value, list) else str(value or "")
    return " ".join(WORDS.findall(URLS.sub(" ", text).lower()))


def page_hash(text: str) -> str:
    """Hash the exact canonical string persisted in schemeContent."""
    return hashlib.sha256(_words(text).encode("utf-8")).hexdigest()


class MainContentExtractionError(Exception):
    """An HTML page did not yield a usable main-content fingerprint."""


class SiteRefused(MainContentExtractionError):
    """The site didn't let our browser in, so the page may be fine. A page that is gone is not this."""


def error_page(normalized: str) -> Optional[str]:
    """What a firewall, missing or maintenance page says in place of the scheme, or None."""
    found = ERROR_PAGE.search(normalized) if len(normalized) < ERROR_PAGE_CHARS else None
    return found and found.group()


def scraped_pages(scrape_result: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Build canonical hashes from main text, falling back to full page text."""
    pages: Dict[str, Dict[str, Any]] = {}
    for page in scrape_result.get("pages") or []:
        url = page.get("url") or ""
        text = clean_text(page.get("text") or "")
        main = clean_text(page.get("main_text") or "")
        is_pdf = urlsplit(url).path.lower().endswith(".pdf")
        if not text.strip():
            raise MainContentExtractionError(f"Empty page text: {url}")
        # Not 403: a bot check answers with it, and then shows the real page
        if (status := page.get("status") or 200) in (404, 410) or status >= 500:
            raise MainContentExtractionError(f"HTTP {status}: {url}")
        if is_pdf:
            main = text
        if not _words(main):
            # Keep content elsewhere on the page when semantic/pruned extraction fails.
            # clean_text converts HTML (including the Pydoll path) to readable text.
            main = text
            logger.warning(f"Missing main content for {url}; hashing normalized full-page text")
        if says := error_page(_words(main)):
            kind = SiteRefused if says in REFUSED else MainContentExtractionError
            raise kind(f'The website shows "{says}" in place of the scheme: {url}')
        # A tiny semantic extraction compared with the full page may be a widget.
        # Log the anomaly, but do not reject legitimate short scheme pages.
        ratio = len(main) / max(len(text), 1)
        logger.info(
            f"Content extraction {url}: method={page.get('extraction_method', 'unknown')} "
            f"full={len(text)} main={len(main)} ratio={ratio:.2f}"
        )
        if ratio < 0.05:
            logger.warning(f"Suspiciously small main extraction: {url} ({ratio:.2%})")
        key = norm_url(url)
        if key not in pages or len(text) > len(pages[key]["text"]):
            normalized = _words(main)
            pages[key] = {
                "url": url,
                "text": text,
                "main_text": main,
                "normalized_text": normalized,
                "hash": page_hash(normalized),
                "reader": EXA if page.get("extraction_method") == EXA else None,
            }
    return pages


async def read_again(link: str, reader: Callable[[str], str]) -> Dict[str, Any]:
    """The page from Exa, in the form of a scrape. Raises when Exa can't read it either."""
    text = await asyncio.to_thread(reader, link)
    if len(text) < MIN_TEXT_CHARS:
        raise MainContentExtractionError("Exa could not read it either")
    page = {"url": link, "text": text, "main_text": text, "extraction_method": EXA}
    return {"content": text, "logo_url": None, "error": None, "pages": [page]}


def stored_pages(scheme: Dict[str, Any]) -> Optional[Dict[str, Dict[str, Any]]]:
    """{normalised URL: {url, hash, contacts}} from the scheme, or None before the baseline."""
    entries = scheme.get("content_pages")
    if not isinstance(entries, list):
        return None
    return {norm_url(e["url"]): e for e in entries if isinstance(e, dict) and e.get("url")}


def changed_pages(old: Dict[str, Dict[str, Any]], new: Dict[str, Dict[str, Any]]) -> List[Dict[str, str]]:
    """Pages whose hash differs ("changed") or whose URL is new ("added"). Pages no longer
    crawled are left out: there is no text to review."""
    return [
        {"url": new[k]["url"], "change": "added" if k not in old else "changed"}
        for k in sorted(new)
        if k not in old or old[k].get("hash") != new[k]["hash"]
    ]


def _page_words(text: str, words: List[str]) -> List[str]:
    """Each of the normalized words as the page writes it, with the punctuation it touches
    ("Payoh," "#05" "+65"); links are reduced to their text. Text before the first word and after
    the last is kept. Falls back to the normalized words when the two don't line up."""
    text = URLS.sub(" ", MARKDOWN_LINK.sub(r"\1", text))
    found = list(WORDS.finditer(text))
    if [m.group().lower() for m in found] != words:
        logger.warning("Page text doesn't line up with its normalized words; the AI gets normalized words")
        return [w + " " for w in words]
    if not found:
        return []
    # Split each gap between words at its last whitespace, so a prefix such as "#" or "+"
    # stays with the value it belongs to even when a diff line starts there.
    cuts = [
        space.start() if (space := LAST_SPACE.search(text, a.end(), b.start())) else b.start()
        for a, b in zip(found, found[1:])
    ]
    bounds = [0, *cuts, len(text)]
    return [text[a:b] for a, b in zip(bounds, bounds[1:])]


def _one_line(parts: List[str]) -> str:
    return " ".join("".join(parts).split())


def normalized_diff(old_text: str, new_text: str, new_page_text: str, context_words: int = 35) -> str:
    """Compact word-level diff with unchanged surrounding words for the AI reviewer. Words are
    compared normalized. Removed words can only be shown normalized (that is all that is stored);
    added and unchanged words are shown as new_page_text writes them."""
    old_words, new_words = old_text.split(), new_text.split()
    shown = _page_words(new_page_text, new_words)
    matcher = difflib.SequenceMatcher(None, old_words, new_words, autojunk=False)
    chunks = []
    for group in matcher.get_grouped_opcodes(context_words):
        lines = []
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal" and i1 != i2:
                lines.append(" " + _one_line(shown[j1:j2]))
            elif tag in ("delete", "replace") and i1 != i2:
                lines.append("-" + " ".join(old_words[i1:i2]))
            if tag in ("insert", "replace") and j1 != j2:
                lines.append("+" + _one_line(shown[j1:j2]))
        chunks.append("\n".join(lines))
    return "\n...\n".join(chunks)


def format_pages(urls: List[str], new: Dict[str, Dict[str, Any]], previous: Optional[Dict[str, str]] = None) -> str:
    """Word diffs with surrounding context, not full page text. Added and unchanged text is shown as
    the page writes it, so the AI's suggested values keep their capitals and punctuation (#497)."""
    previous = previous or {}
    sections = []
    for url in urls:
        key = norm_url(url)
        current, page_text = new[key]["normalized_text"], new[key]["main_text"]
        prior = previous.get(key)
        if prior is None:
            added = _one_line(_page_words(page_text, current.split()))
            sections.append(f"Page: {url}\nNew page (no previous snapshot):\n+{added}")
        else:
            sections.append(f"Page: {url}\n{normalized_diff(prior, current, page_text)}")
    output = "\n\n".join(sections)
    return output


#### Regex contact check


def phone_key(phone: str) -> str:
    """Digits used to compare phones, so +65 6123 4567 and 6123-4567 match. 1800/1900 numbers stay
    whole. Only a 10-digit number has a country code: 6512 3456 is a local number."""
    digits = re.sub(r"\D", "", phone)
    return digits[2:] if len(digits) == 10 and digits.startswith("65") else digits


def page_contacts(text: str) -> Dict[str, str]:
    """{comparison form: form to show} for a page's contacts. Emails are lowercase in both; phones
    compare by phone_key and show as the page writes them."""
    # Links and image URLs out first: IDs like .../487c6111-2149-.../ otherwise read as phone numbers.
    found = extract_contacts(URLS.sub(" ", IMAGES.sub(" ", text)), max_text_length=10**7)
    shown = {e.lower(): e.lower() for e in found.emails if not CONTACT_JUNK.search(e)}
    for phone in found.phones_as_written:
        shown.setdefault(phone_key(phone), phone)
    return shown


def contacts(text: str) -> List[str]:
    """Emails (lowercase) and phones (phone_key) on a page, sorted."""
    return sorted(page_contacts(text))


def contact_check(old: Dict[str, Dict[str, Any]], new: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Flag an email/phone that was on a page crawled both times and is gone from the whole new
    scrape. Added contacts don't flag (extra crawled pages add many), but contacts new on the same
    page are offered as replacements, as the page writes them. Not between our browser and Exa, which leaves out footers."""
    new_contacts = {k: page_contacts(p["text"]) for k, p in new.items()}
    everywhere = set().union(*new_contacts.values())
    found: Dict[str, Dict[str, Any]] = {}
    for key in sorted(old.keys() & new.keys()):
        if old[key].get("reader") != new[key].get("reader"):
            continue
        before = set(old[key].get("contacts") or [])
        for contact in before - everywhere:
            entry = found.setdefault(contact, {"contact": contact, "pages": [], "replacements": set()})
            entry["pages"].append(new[key]["url"])
            entry["replacements"] |= {shown for c, shown in new_contacts[key].items() if c not in before}
    return [{**e, "replacements": sorted(e["replacements"])} for _, e in sorted(found.items())]


def shows_contact(listing: Dict[str, Any], contact: str) -> bool:
    """Whether a listing has this email or phone_key in any field, such as how to apply."""
    shown = {**listing, "llm_description": listing.get("llm_description") or listing.get("description")}
    text = " ".join(strip(str(shown.get(field) or "")) for field in CONTENT_FIELDS)  # an address can hold any number
    return contact in text.lower() if "@" in contact else contact in re.sub(r"[\s().+-]", "", text)


def page_entries(new: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """What is stored per page on the scheme: URL, hash, contacts and a reader other than our browser, no text."""
    return [
        {"url": p["url"], "hash": p["hash"], "contacts": contacts(p["text"]), **({"reader": EXA} if p.get("reader") else {})}
        for _, p in sorted(new.items())
    ]


#### AI reviewer


def _same_words(one: Any, other: Any) -> bool:
    """Whether two field values say the same, whatever the order of tags or the source numbers ("[1](https://...)")."""
    if isinstance(one, list) and isinstance(other, list):
        return sorted(map(_words, one)) == sorted(map(_words, other))
    one, other = (strip(value) if isinstance(value, str) else value for value in (one, other))
    return _words(one) == _words(other)


def _phones(value: Any) -> set:
    return {phone_key(phone) for phone in re.split(r"[,;\n]", ", ".join(value) if isinstance(value, list) else value or "")}


def _address(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", norm_url(url))


def _named_links(value: Any) -> set:
    """Where the links in a text go, such as a form. Not the numbered ones: those are sources."""
    return set(map(_address, SOURCES.findall(strip(value)))) if isinstance(value, str) else set()


def _same_value(field: str, live: Any, new: Any) -> bool:
    """Whether a listing already says this, however it is written."""
    if field == "link":
        return _address(live) == _address(new)
    if field == "address" and live and isinstance(live, str) and isinstance(new, str):
        return same_place(Centre(live), Centre(new))  # OneMap writes it in capitals, without the unit
    if field == "image":
        return live == new
    if _named_links(new) - _named_links(live):  # the words can stay when a form moves
        return False
    return _phones(live) == _phones(new) if field == "phone" else _same_words(live, new)


def filter_suggestions(changes: Any, stored: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Drop phone/email (regex owns them) and copy-backs (same words as the stored value)."""
    return [
        c
        for c in (changes if isinstance(changes, list) else [])
        if isinstance(c, dict)
        and c.get("field") in CONTENT_FIELDS
        and c["field"] not in REGEX_FIELDS
        and not _same_words(stored.get(c["field"]), c.get("new_value"))
    ]


def review_messages(scheme: Dict[str, Any], pages: str) -> List[Dict[str, str]]:
    from app.services.llm_extractor import FIELD_DEFINITIONS

    stored = {k: scheme.get(k) for k in CONTENT_FIELDS}
    user = REVIEW_USER.format(
        name=scheme.get("scheme") or "",
        agency=scheme.get("agency") or "",
        fields=json.dumps(stored, indent=2, ensure_ascii=False, default=str),
        pages=pages,
    )
    return [
        {"role": "system", "content": REVIEW_SYSTEM.format(field_defs=FIELD_DEFINITIONS)},
        {"role": "user", "content": user},
    ]


async def review_changes(scheme: Dict[str, Any], pages: str) -> List[Dict[str, Any]]:
    """Ask gpt-5.4-mini which stored fields the changed pages make out of date. Returns its raw
    suggestions; raises ReviewError when there is no usable answer, and PageAttack when a page tries to control it."""
    import litellm

    endpoint = os.getenv("AZURE_OPENAI_ENDPOINT_SEA", "")
    api_key = os.getenv("AZURE_OPENAI_API_KEY_SEA", "")
    if not endpoint or not api_key:
        raise ReviewError("AZURE_OPENAI_ENDPOINT_SEA / AZURE_OPENAI_API_KEY_SEA not set")

    last_error: Optional[Exception] = None
    for attempt in range(2):  # retry once for transient errors (e.g. rate limit)
        try:
            response = await litellm.acompletion(
                model=f"azure/{REVIEW_MODEL}",
                messages=review_messages(scheme, pages),
                api_key=api_key,
                api_base=endpoint,
                api_version=os.getenv("OPENAI_API_VERSION", "2025-01-01-preview"),
                response_format={"type": "json_object"},
                reasoning_effort="low",
                max_completion_tokens=8000,
                timeout=180,
            )
            changes = json.loads(response.choices[0].message.content or "").get("changes")
            if not isinstance(changes, list):
                raise ValueError("'changes' is not a list")
            return changes
        except Exception as e:
            if is_prompt_attack(e):
                raise PageAttack(str(e)) from e
            last_error = e
            if attempt == 0:
                logger.warning(f"Reviewer call failed, retrying: {e}")
                await asyncio.sleep(10)
    raise ReviewError(f"{type(last_error).__name__}: {last_error}"[:500])


#### Research agent


def _concerns(research: Dict[str, Any]) -> List[str]:
    """Why the listing may need more than new values. Listings for organisations stay, so that one is left out."""
    concerns = []
    if label := CONCERNS.get(research["concern"]):
        other = research.get("duplicate_name")
        concerns.append(f"{label} of {other}" if other else label)
    if pause := research.get("paused"):
        state = "is paused" if pause["confirmed"] else "may be paused, but this was not double-checked"
        concerns.append(f"This scheme {state}. The provider says: “{pause['notice']}” ({pause['url']})")
    return concerns


def _new_centres(values: Dict[str, Any], area: Any, live: List[Centre]) -> Optional[Dict[str, Any]]:
    """Every centre in one value, as in the review row, when there are several now or before: one address must never
    replace the list. None when nothing changed. A centre keeps its address as we write it, and a phone or email that the
    agent didn't find."""
    new = read_centres(values, area)
    for at, each in enumerate(new):
        old = next((one for one in live if same_place(each, one)), Centre())
        new[at] = Centre(old.address or each.address, each.phone or old.phone, each.email or old.email, each.area)
    return None if sorted(each[:3] for each in new) == sorted(each[:3] for each in live) else to_fields(new)


async def research_changes(
    db,
    scheme_id: str,
    scheme: Dict[str, Any],
    scraped: Dict[str, Any],
    stale: List[Dict[str, Any]],
    contacts_gone: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Research the scheme, as an Update Suggestion does, and suggest the agent's value for every field.
    Returns {suggestions, contacts_gone, concerns, notes}, the last two for the volunteer, or None without a draft.
    Raises PageAttack."""
    picked = {s["field"]: s for s in stale}
    note = "The source page changed."
    if gone := ", ".join(each["contact"] for each in contacts_gone):
        note += f" No longer on it: {gone}."
    if stale:
        quotes = "; ".join(f'"{s["quote"]}"' for s in stale if s.get("quote"))
        note += f" A quick check says that these fields are out of date: {', '.join(picked)}. New on the page: {quotes}"
    try:
        found = await research_scheme(
            db,
            scheme.get("scheme") or "",
            scheme["link"],
            scraped,
            target_scheme_id=scheme_id,
            request_note=note,
            budget_seconds=RESEARCH_SECONDS,
        )
    except PageAttack:
        raise
    except Exception as e:
        logger.error(f"Research failed for {scheme_id}: {e}")
        found = None
    if not found:
        return None

    research, area, concerns = found["research"], found["planning_area"], _concerns(found["research"])
    values = keep_live_rules(found["llm_fields"], scheme, research.get("mostly_removed") or [])
    # The tagger picks afresh every time, and often replaces a good tag with a vaguer one
    if untagged := {field for field in taxonomy.FIELDS if field in picked or not scheme.get(field)}:
        text = found["link_text"] or scraped.get("content") or ""
        tags = await asyncio.to_thread(tag_taxonomy, values, found["scheme_name"], text)
        values |= {field: tag for field, tag in tags.items() if field in untagged}
    values |= {"scheme": found["scheme_name"], "link": found["scheme_url"]}
    if not scheme.get("image") and (found["logo_url"] or "").startswith("https://"):
        values["image"] = found["logo_url"]

    contact = {field: values.pop(field, None) for field in ("address", "phone", "email")}
    live = read_centres(scheme, scheme.get("planning_area"))
    several = isinstance(contact["address"], list) and read_centres(contact, area)
    if several and max(len(several), len(live)) > 1:
        values["centres"] = _new_centres(contact, area, live)
    elif len(live) < 2:
        values |= contact
        if contact["address"] and area not in (None, NO_AREA):
            values["planning_area"] = area

    concerns += [note for note in research["to_check"] if note == CLOSING_REMOVED]
    for field, s in picked.items():
        # The page said something new, so "nothing to change" would hide it for good
        if field in SIDE_FIELDS or values.get(field) or field == "address" and several:
            continue
        which = "; this scheme has several centres, so check each one" if field == "address" and len(live) > 1 else ""
        label = field.replace("llm_", "").replace("_", " ")
        concerns.append(f'The page has something new on {label}, but research could not confirm it{which}: "{s.get("quote") or s.get("new_value")}"')

    sources = research.get("field_sources") or {}
    suggestions = [
        {
            "field": field,
            "new_value": value,
            "quote": picked.get(field, {}).get("quote"),
            "page_url": picked.get(field, {}).get("page_url") or sources.get(field),
        }
        for field, value in values.items()
        if value
    ]
    notes = [*(note for note in research["to_check"] if note not in concerns), *filter(None, [research["notes"]])]
    missing = [f for f in ("eligibility", "how_to_apply", *contact) if len(live) < 2 and scheme.get(f) and not values.get(f)]
    if missing and not contacts_gone:
        names = ", ".join(missing).replace("_", " ")
        notes.append(f"Research gave nothing better for these, so the live text stays: {names}")
    return {
        "suggestions": suggestions,
        # The agent found it on another page, so it still works
        "contacts_gone": [each for each in contacts_gone if not shows_contact({**values, **contact}, each["contact"])],
        "concerns": concerns,
        "notes": [MARKDOWN_LINK.sub(r"\1", each) for each in notes],
    }


def changes_to_review(
    scheme: Dict[str, Any], suggestions: List[Dict[str, Any]], stale: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """The suggestions that differ from the live listing. A field that only gained sources is among them, but is no reason
    for a row, and neither is a side field that the quick check didn't pick."""
    live = {**scheme, "llm_description": scheme.get("llm_description") or scheme.get("description")}
    picked = {s["field"] for s in stale}
    new_words = [s for s in suggestions if not _same_value(s["field"], live.get(s["field"]), s.get("new_value"))]
    if not any(s["field"] not in SIDE_FIELDS - picked for s in new_words):
        return []

    def gained_sources(s: Dict[str, Any]) -> bool:
        new, old = (set(SOURCES.findall(str(text or ""))) for text in (s.get("new_value"), live.get(s["field"])))
        return s["field"] in ("llm_description", "eligibility", "how_to_apply") and bool(new - old)

    return [s for s in suggestions if s in new_words or gained_sources(s)]


def truncate_record_diff(record: Dict[str, Any], max_bytes: int = MAX_SNAPSHOT_BYTES) -> Dict[str, Any]:
    """Truncate the stored diff in a contentChecks record so the document fits within Firestore's 1MB limit."""
    encoded = json.dumps(record, ensure_ascii=False, default=str).encode("utf-8")
    if len(encoded) <= max_bytes:
        return record

    rec = dict(record)
    marker_bytes = len(DIFF_TRUNCATION_MARKER.encode("utf-8"))

    if "new_snapshot" in rec and isinstance(rec["new_snapshot"], dict) and "pages" in rec["new_snapshot"]:
        snapshot = dict(rec["new_snapshot"])
        now = snapshot.get("updated_at") or datetime.now(timezone.utc)
        capped_pages = truncate_snapshot_pages(snapshot["pages"], now, max_bytes=max_bytes // 2)
        rec["new_snapshot"] = {**snapshot, "pages": capped_pages}

    base = dict(rec)
    base["diff"] = ""
    base["text_diff"] = ""
    overhead = len(json.dumps(base, ensure_ascii=False, default=str).encode("utf-8"))

    available = max(0, max_bytes - overhead - 2048)
    num_fields = sum(1 for f in ("diff", "text_diff") if f in rec and rec[f])
    if num_fields == 0:
        return rec

    budget_per_field = available // num_fields
    allowed_bytes = max(0, budget_per_field - marker_bytes)

    raw_diff = rec.get("diff") or rec.get("text_diff") or ""
    raw_encoded = raw_diff.encode("utf-8")
    truncated = raw_encoded[:allowed_bytes].decode("utf-8", errors="ignore") + DIFF_TRUNCATION_MARKER

    if "diff" in rec and rec["diff"]:
        rec["diff"] = truncated
    if "text_diff" in rec and rec["text_diff"]:
        rec["text_diff"] = truncated
    rec["diff_truncated"] = True

    while len(json.dumps(rec, ensure_ascii=False, default=str).encode("utf-8")) > max_bytes:
        curr = rec.get("diff") or ""
        if len(curr) <= marker_bytes + 10:
            break
        trimmed = curr[: max(0, len(curr) - marker_bytes - 1000)] + DIFF_TRUNCATION_MARKER
        if "diff" in rec:
            rec["diff"] = trimmed
        if "text_diff" in rec:
            rec["text_diff"] = trimmed

    return rec


def truncate_snapshot_pages(
    payload: Dict[str, Dict[str, Any]],
    now: datetime,
    max_bytes: int = MAX_SNAPSHOT_BYTES,
) -> Dict[str, Dict[str, Any]]:
    """Truncate stored page texts in schemeContent so the snapshot fits within Firestore's 1MB limit."""
    snapshot = {"pages": payload, "updated_at": now}
    encoded = json.dumps(snapshot, ensure_ascii=False, default=str).encode("utf-8")
    if len(encoded) <= max_bytes:
        return payload

    result = {k: dict(v) for k, v in payload.items()}
    marker_bytes = len(SNAPSHOT_TRUNCATION_MARKER.encode("utf-8"))

    overhead_snapshot = {
        "pages": {k: {"url": v["url"], "text": ""} for k, v in result.items()},
        "updated_at": now,
    }
    overhead = len(json.dumps(overhead_snapshot, ensure_ascii=False, default=str).encode("utf-8"))
    available_budget = max(0, max_bytes - overhead - 2048)

    # Water-filling: sort pages by text byte length ascending
    # Small pages keep full text; large pages are capped at the remaining share
    sorted_keys = sorted(result.keys(), key=lambda k: len(result[k]["text"].encode("utf-8")))
    remaining_budget = available_budget
    remaining_pages = len(sorted_keys)

    for k in sorted_keys:
        text_bytes = len(result[k]["text"].encode("utf-8"))
        fair_share = remaining_budget // remaining_pages
        if text_bytes <= fair_share:
            remaining_budget -= text_bytes
        else:
            allowed = max(0, fair_share - marker_bytes)
            raw = result[k]["text"].encode("utf-8")[:allowed].decode("utf-8", errors="ignore")
            result[k]["text"] = raw + SNAPSHOT_TRUNCATION_MARKER
            remaining_budget -= len(result[k]["text"].encode("utf-8"))
        remaining_pages -= 1

    while result:
        encoded = json.dumps({"pages": result, "updated_at": now}, ensure_ascii=False, default=str).encode("utf-8")
        if len(encoded) <= max_bytes:
            break
        largest_key = max(result, key=lambda k: len(result[k]["text"].encode("utf-8")))
        curr_text = result[largest_key]["text"]
        if len(curr_text) <= marker_bytes + 10:
            break
        result[largest_key]["text"] = (
            curr_text[: max(0, len(curr_text) - marker_bytes - 1000)] + SNAPSHOT_TRUNCATION_MARKER
        )

    return result


#### Firestore


class ContentStore:
    """Firestore reads and writes for the content check. Each outcome is one write or batch, so a
    scheme is never left half-updated."""

    def __init__(self, db):
        self.db = db

    def get_scheme(self, scheme_id: str) -> Optional[Dict[str, Any]]:
        doc = self.db.collection(SCHEMES).document(scheme_id).get()
        return doc.to_dict() if doc.exists else None

    def _stamp(self, now: datetime, **fields) -> Dict[str, Any]:
        from firebase_admin import firestore

        return {"last_content_checked": now, "content_check_fail_streak": firestore.DELETE_FIELD, **fields}

    def record_failure(self, scheme_id: str) -> None:
        from firebase_admin import firestore

        self.db.collection(SCHEMES).document(scheme_id).update({"content_check_fail_streak": firestore.Increment(1)})

    def get_texts(self, scheme_id: str) -> Optional[Dict[str, str]]:
        """Only called after hash change, or to establish missing snapshot baseline."""
        doc = self.db.collection(CONTENT_TEXTS).document(scheme_id).get()
        if not doc.exists:
            return None
        data = doc.to_dict() or {}
        return {
            norm_url(v["url"]): v["text"]
            for v in data.get("pages", {}).values()
            if isinstance(v, dict) and isinstance(v.get("url"), str) and isinstance(v.get("text"), str)
        }

    def save_pages(
        self, scheme_id: str, pages: List[Dict[str, Any]], new: Dict[str, Dict[str, Any]], now: datetime
    ) -> None:
        """Atomically save accepted hashes and canonical text in separate documents."""
        payload = {
            hashlib.sha256(k.encode()).hexdigest(): {"url": p["url"], "text": p["normalized_text"]}
            for k, p in sorted(new.items())
        }
        payload = truncate_snapshot_pages(payload, now)
        snapshot = {"pages": payload, "updated_at": now}
        batch = self.db.batch()
        batch.set(self.db.collection(CONTENT_TEXTS).document(scheme_id), snapshot)
        batch.update(self.db.collection(SCHEMES).document(scheme_id), self._stamp(now, content_pages=pages))
        batch.commit()

    def save_flagged(self, scheme_id: str, record: Dict[str, Any], now: datetime) -> str:
        """Flagged: the stored hashes stay as they are. Returns the contentChecks id."""
        record = truncate_record_diff(record)
        batch = self.db.batch()
        check_ref = self.db.collection(CHECKS).document()
        batch.set(check_ref, record)
        batch.update(self.db.collection(SCHEMES).document(scheme_id), self._stamp(now))
        batch.commit()
        return check_ref.id


#### The check


ScrapeFn = Callable[[str], Awaitable[Dict[str, Any]]]
ReviewFn = Callable[[Dict[str, Any], str], Awaitable[List[Dict[str, Any]]]]
ResearchFn = Callable[..., Awaitable[Optional[Dict[str, Any]]]]  # same arguments as research_changes


async def check_scheme(
    scheme_id: str,
    store: ContentStore,
    scrape: ScrapeFn,
    review: ReviewFn = review_changes,
    research: ResearchFn = research_changes,
    now: Optional[datetime] = None,
    exa: Callable[[str], str] = exa_page_text,
) -> Dict[str, Any]:
    """Run a content check for one scheme. Returns {scheme_id, outcome, detail, check_id}, where
    outcome is one of: not_found, skipped, scrape_failed, baseline, unchanged, flagged, not_researched, error."""
    now = now or datetime.now(timezone.utc)
    result: Dict[str, Any] = {"scheme_id": scheme_id, "outcome": "", "detail": None, "check_id": None, "diff": None}

    def done(outcome: str, detail: Optional[str] = None) -> Dict[str, Any]:
        logger.info(f"Content check {scheme_id}: {outcome}{f' ({detail})' if detail else ''}")
        return {**result, "outcome": outcome, "detail": detail}

    scheme = store.get_scheme(scheme_id)
    if scheme is None:
        return done("not_found")
    result["scheme_name"] = scheme.get("scheme")
    if not scheme.get("link"):
        return done("skipped", "no link")
    if scheme.get("link_suspect"):
        return done("skipped", "link suspect")
    if scheme.get("status") in SKIP_STATUSES:
        return done("skipped", f"status {scheme['status']}")
    # One scrape only; missing main content falls back to normalized full-page text.
    try:
        try:
            scrape_result = await scrape(scheme["link"])
            if scrape_result.get("error"):
                raise SiteRefused(str(scrape_result["error"]))
            new = scraped_pages(scrape_result)
        except SiteRefused as refused:
            logger.warning(f"{scheme['link']} refused our browser, trying Exa: {refused}")
            try:
                scrape_result = await read_again(scheme["link"], exa)
                new = scraped_pages(scrape_result)
            except MainContentExtractionError as exc:
                raise MainContentExtractionError(f"{refused} ({exc})") from exc
        if not new:
            raise MainContentExtractionError("No pages extracted")
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"
        logger.warning(f"Content scrape failed for {scheme['link']}: {reason}")
        store.record_failure(scheme_id)
        return done("scrape_failed", reason[:500])

    old = stored_pages(scheme)
    if old is None:
        store.save_pages(scheme_id, page_entries(new), new, now)
        return done("baseline", f"{len(new)} page(s) saved")
    if not old.keys() & new.keys():
        store.save_pages(scheme_id, page_entries(new), new, now)
        return done("baseline", "the link changed since the last check")

    changed = changed_pages(old, new)
    # Existing hashes without text are a migration baseline, not an AI-reviewable diff.
    # During the requested full rebaseline, reset schemes without a snapshot.
    previous = None
    if changed:
        previous = store.get_texts(scheme_id)
        if previous is None or any(c["change"] == "changed" and norm_url(c["url"]) not in previous for c in changed):
            store.save_pages(scheme_id, page_entries(new), new, now)
            return done("baseline", "normalized text snapshot initialized")
        if any(map(error_page, previous.values())):
            store.save_pages(scheme_id, page_entries(new), new, now)
            return done("baseline", "the page saved last time was an error page")
    contacts_gone = [each for each in contact_check(old, new) if shows_contact(scheme, each["contact"])]
    if not changed and not contacts_gone:
        store.save_pages(scheme_id, page_entries(new), new, now)
        return done("unchanged")

    suggestions: List[Dict[str, Any]] = []
    cut = False
    text_diff = None
    researched = True
    concerns: List[str] = []
    notes: List[str] = []
    try:
        stale: List[Dict[str, Any]] = []
        if changed:
            pages = format_pages([c["url"] for c in changed], new, previous or {})
            text_diff = pages if pages.strip() else None
            stale = filter_suggestions(await review(scheme, pages), scheme)
        if stale or contacts_gone:
            found = await research(store.db, scheme_id, scheme, scrape_result, stale, contacts_gone)
            if found is None:
                # Nothing written, so the change is found again when the scheme is checked again
                return done("not_researched", "the research agent gave no draft")
            suggestions = changes_to_review(scheme, found["suggestions"], stale)
            contacts_gone, concerns, notes = found["contacts_gone"], found["concerns"], found["notes"]
    except ReviewError as e:
        # Nothing written: the stored hashes stay and the scheme is retried next run.
        return done("error", str(e))
    except PageAttack:
        # Nothing from these pages can be trusted, a new phone number included
        suggestions, contacts_gone, researched, concerns = [], [], False, [PAGE_ATTACK]

    if not suggestions and not contacts_gone and not concerns:
        store.save_pages(scheme_id, page_entries(new), new, now)
        return done("unchanged", f"{len(changed)} page(s) changed, nothing out of date")

    payload = {
        hashlib.sha256(k.encode()).hexdigest(): {"url": p["url"], "text": p["normalized_text"]}
        for k, p in sorted(new.items())
    }
    payload = truncate_snapshot_pages(payload, now)
    new_snapshot = {"pages": payload, "updated_at": now}

    record = {
        "scheme_id": scheme_id,
        "scheme": scheme.get("scheme"),
        "link": scheme["link"],
        "status": "pending",
        "created_at": now,
        "pages": changed,
        "diff": text_diff,
        "text_diff": text_diff,
        "review_input_truncated": cut,
        "suggestions": suggestions,
        "contact_check": contacts_gone,
        "researched": researched,
        "review_notes": [*concerns, *notes],
        "new_pages": page_entries(new),
        "new_snapshot": new_snapshot,
        "model": REVIEW_MODEL,
        "prompt_version": PROMPT_VERSION,
    }
    record = truncate_record_diff(record)
    check_id = store.save_flagged(scheme_id, record, now)
    result["check_id"] = check_id
    result["diff"] = record.get("diff")
    detail = f"{len(suggestions)} suggestion(s), {len(contacts_gone)} contact(s) gone"
    return done("flagged", detail + ("" if researched else ", not researched"))
