"""
Monthly content-change check (issue #407).

For one scheme:
1. Skip it when the weekly link check marked the link suspect or inactive.
2. Scrape the scheme link. A failed scrape adds 1 to ``content_check_fail_streak``; nothing else
changes and the AI is not called.
3. Fingerprint each page: a SHA-256 hash of its main text (crawl4ai's pruning filter drops menus,
sidebars and footers), normalised to lowercase words and numbers. The phones/emails on the
full page text are kept too, because footers often hold them.
4. No hashes stored yet: save them as the baseline (no AI).
5. Otherwise a page is changed when its hash differs or its URL is new. Only changed pages go to
the AI reviewer, as word diffs (added and unchanged text as the page writes it, so suggested
values keep their capitals and punctuation), with the stored fields; it says which fields are now out of
date. Phone/email are checked by regex on every run, even when no hash changed.
6. Not flagged: the new hashes and contacts are saved. Flagged: the old ones stay, so the change
is found again until a volunteer acts, and a ``contentChecks`` record holds the AI's
suggestions.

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

from app.services.extraction import extract_contacts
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

TRACKER_PATTERNS = ("pixel.wp.com",)  # tracking pixels change on every load
TRACKING_PARAMS = re.compile(r"^(utm_|fbclid$|gclid$)")
HTML_TAG = re.compile(r"<[a-zA-Z][^>]*>")
URLS = re.compile(r"\]\([^)]*\)|<https?://[^>]*>|https?://\S+")
MARKDOWN_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
IMAGES = re.compile(r"!\[[^\]]*\]\([^)]*\)")
WORDS = re.compile(r"\$?[^\W_]+(?:[.,][0-9]+)*")  # words and numbers; keeps $3,500 / 1.50 intact
LAST_SPACE = re.compile(r"\s(?=\S*$)")  # last whitespace in a searched span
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
        if is_pdf:
            main = text
        if not _words(main):
            # Keep content elsewhere on the page when semantic/pruned extraction fails.
            # clean_text converts HTML (including the Pydoll path) to readable text.
            main = text
            logger.warning(f"Missing main content for {url}; hashing normalized full-page text")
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
            }
    return pages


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
    page are offered as replacements, as the page writes them."""
    new_contacts = {k: page_contacts(p["text"]) for k, p in new.items()}
    everywhere = set().union(*new_contacts.values())
    found: Dict[str, Dict[str, Any]] = {}
    for key in sorted(old.keys() & new.keys()):
        before = set(old[key].get("contacts") or [])
        for contact in before - everywhere:
            entry = found.setdefault(contact, {"contact": contact, "pages": [], "replacements": set()})
            entry["pages"].append(new[key]["url"])
            entry["replacements"] |= {shown for c, shown in new_contacts[key].items() if c not in before}
    return [{**e, "replacements": sorted(e["replacements"])} for _, e in sorted(found.items())]


def page_entries(new: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """What is stored per page on the scheme: URL, hash and contacts, no text."""
    return [{"url": p["url"], "hash": p["hash"], "contacts": contacts(p["text"])} for _, p in sorted(new.items())]


#### AI reviewer


def filter_suggestions(changes: Any, stored: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Drop phone/email (regex owns them) and copy-backs (same words as the stored value)."""
    return [
        c
        for c in (changes if isinstance(changes, list) else [])
        if isinstance(c, dict)
        and c.get("field") in CONTENT_FIELDS
        and c["field"] not in REGEX_FIELDS
        and _words(stored.get(c["field"])) != _words(c.get("new_value"))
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
    suggestions; raises ReviewError when there is no usable answer."""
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
            last_error = e
            if attempt == 0:
                logger.warning(f"Reviewer call failed, retrying: {e}")
                await asyncio.sleep(10)
    raise ReviewError(f"{type(last_error).__name__}: {last_error}"[:500])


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


async def check_scheme(
    scheme_id: str,
    store: ContentStore,
    scrape: ScrapeFn,
    review: ReviewFn = review_changes,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Run a content check for one scheme. Returns {scheme_id, outcome, detail, check_id}, where
    outcome is one of: not_found, skipped, scrape_failed, baseline, unchanged, flagged, error."""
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
        scrape_result = await scrape(scheme["link"])
        if scrape_result.get("error"):
            raise MainContentExtractionError(str(scrape_result["error"]))
        new = scraped_pages(scrape_result)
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

    changed = changed_pages(old, new)
    # Existing hashes without text are a migration baseline, not an AI-reviewable diff.
    # During the requested full rebaseline, reset schemes without a snapshot.
    previous = None
    if changed:
        previous = store.get_texts(scheme_id)
        if previous is None or any(c["change"] == "changed" and norm_url(c["url"]) not in previous for c in changed):
            store.save_pages(scheme_id, page_entries(new), new, now)
            return done("baseline", "normalized text snapshot initialized")
    contacts_gone = contact_check(old, new)
    if not changed and not contacts_gone:
        store.save_pages(scheme_id, page_entries(new), new, now)
        return done("unchanged")

    suggestions: List[Dict[str, Any]] = []
    cut = False
    text_diff = None
    if changed:
        pages = format_pages([c["url"] for c in changed], new, previous or {})
        text_diff = pages if pages.strip() else None
        try:
            suggestions = filter_suggestions(await review(scheme, pages), scheme)
        except ReviewError as e:
            # Nothing written: the stored hashes stay and the scheme is retried next run.
            return done("error", str(e))

    if not suggestions and not contacts_gone:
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
        "new_pages": page_entries(new),
        "new_snapshot": new_snapshot,
        "model": REVIEW_MODEL,
        "prompt_version": PROMPT_VERSION,
    }
    record = truncate_record_diff(record)
    check_id = store.save_flagged(scheme_id, record, now)
    result["check_id"] = check_id
    result["diff"] = record.get("diff")
    return done("flagged", f"{len(suggestions)} suggestion(s), {len(contacts_gone)} contact(s) gone")
