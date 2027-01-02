"""
Notion review board: every change to a scheme is approved or rejected there (#407, #637).

A row is an Edit, a New scheme or a Retire request. Edits come from the monthly content check (``contentChecks``) and, like the
other two, from submissions (``schemeEntries`` with ``review_status: pending``, see entry_review.py). The row's Check ID is the
ID of that record. Two jobs, both plain Notion API calls (no Notion AI):

1. Hourly push (``push_pending``, run by ``scheduled_notion_content_review``): each record the
   monthly Cloud Run job flagged gets one row in the Notion review database. Fields the AI (or the
   contact check) says are out of date are pre-filled with the new value and tagged in "Changed by
   AI"; a table in the row body shows the live and the suggested value side by side, with the sources, and a 🔎 box
   says what the research agent couldn't confirm (the record's ``review_notes``). Links and bold are real ones in
   Notion, and Markdown again when saved. A value that a reviewer typed (``reviewer_edits`` on the scheme) is never
   pre-filled with the AI's: that one is only in the table. A new monthly check of a
   scheme refreshes the row of the last one, unless a volunteer has already set it to Approved or
   Rejected. A submission always has a row of its own. The scheme's field values at push time are saved on the record as ``pushed_values``.
2. Hourly sweep (same scheduled function, before the push): rows set to Approved or Rejected are applied
   to Firestore, recorded on their ``contentChecks`` record, then moved to Notion's trash.
   - Approved: only fields that differ from ``pushed_values`` (changed by the AI or the volunteer) are
     written, so anything else that changed the scheme since the push is kept. If someone else also
     changed such a field, the row goes back to undecided once, with the value that is live now. A column missing from
     the row is skipped. Planning area stored as a list is saved back as a list. Records pushed
     before ``pushed_values`` existed compare against the scheme as it is now. Plus the new page hashes.
     A scheme with several centres has one line per centre in its Centres column, in the Slack form's
     format, and is saved as lists in the same order. Its Address, Phone, Email and Planning area
     columns only point there: one value can't stand for several centres. When saving could lose a
     centre, or a line can't be read, the row goes back to undecided with the reason.
     Fields where the reviewer typed something else than the AI suggested are added to ``reviewer_edits``.
   - Rejected: only the new page hashes are saved, so the same change is not flagged again.
   - Both: last_scraped_update (the website's "Last updated") becomes the decision time, since a
     volunteer has confirmed the listing.
   - Scheme retired, or its link replaced since the push: nothing is written.
   - Submissions are saved by new_scheme/approval_handler.py, as their cards in Slack were.
   A row whose Firestore write fails stays in Notion and is retried next hour.
   - Record already decided (an earlier run wrote it but the row was not trashed): nothing is written
     again; the row is just trashed.

Firestore stays the source of truth; Notion only holds the open review queue.
Prod only: every entry point is a no-op in any other project, or when NOTION_API_TOKEN or
NOTION_CONTENT_CHECK_DATA_SOURCE_ID isn't set.
"""

import os
import re
from datetime import datetime, timedelta, timezone
from itertools import groupby
from typing import Any, Callable, Collection, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from fb_manager.firebaseManager import get_firestore_client
from firebase_admin import firestore
from firebase_functions import options, scheduler_fn
from loguru import logger
from new_scheme.approval_handler import approve_entry, reject_entry, renumber_citations, retire_entry
from new_scheme.centres import (
    NO_AREA,
    Centre,
    add_areas,
    parse_lines,
    read_centres,
    same_place,
    to_fields,
    to_lines,
)
from new_scheme.constants import SCHEME_TYPE, WHAT_IT_GIVES, WHO_IS_IT_FOR
from new_scheme.onemap import PLANNING_AREAS
from new_scheme.taxonomy import translate_legacy
from utils.catalog_filtering import as_datetime
from utils.runtime_secrets import RUNTIME_SECRETS

from batch_jobs.entry_review import (
    EDIT,
    ENTRIES,
    NEW,
    RETIRE,
    draft_changes,
    draft_scheme,
    entry_kind,
    entry_notes,
    target_id,
)
from batch_jobs.notion_client import (
    MARKDOWN,
    MAX_PIECES,
    PROD_PROJECT_ID,
    NotionClient,
    decode_row,
    encode_properties,
    link_key,
    linked_text,
    rich_text,
    to_markdown,
)


SCHEMES = "schemes"
CHECKS = "contentChecks"
CONTENT_TEXTS = "schemeContent"
RETIRED_STATUS = "retired"
# Skipped records are kept this long (Firestore TTL on expires_at). Decided ones stay: the review leaderboard counts them.
SKIPPED_RETENTION = timedelta(days=183)

# The board's Status. The first one asks for a click, because people took "Pending" for something that changes by itself
STATUS_WAITING, STATUS_APPROVED, STATUS_REJECTED = "👉 Click to decide", "Approved", "Rejected"
PENDING = "pending"  # the same state on a record in Firestore

# Firestore field -> plain label, which is the "Changed by AI" tag and, with its emoji, the column
FIELD_LABELS = {
    "scheme": "Scheme name",
    "llm_description": "Description",
    "summary": "Summary",
    "eligibility": "Eligibility",
    "how_to_apply": "How to apply",
    "who_is_it_for": "Who is it for",
    "what_it_gives": "What it gives",
    "scheme_type": "Scheme type",
    "agency": "Agency",
    "centres": "Centres",  # not a Firestore field: address, phone, email and planning area, when there are several
    "address": "Address",
    "phone": "Phone",
    "email": "Email",
    "service_area": "Service area",
    "search_booster": "Search booster",
    "planning_area": "Planning area",
    "link": "Link",
    "image": "Logo",
}
COLUMN_EMOJI = {
    "llm_description": "📝",
    "summary": "💡",
    "eligibility": "🎯",
    "how_to_apply": "📋",
    "who_is_it_for": "👥",
    "what_it_gives": "🎁",
    "scheme_type": "🏷️",
    "agency": "🏢",
    "centres": "🏘️",
    "address": "📍",
    "phone": "📞",
    "email": "✉️",
    "service_area": "🌐",
    "search_booster": "🔍",
    "planning_area": "🗺️",
    "link": "🔗",
    "image": "🖼️",
}
# Notion column -> Firestore field for every scheme field in the row. Column names (emoji included)
# are a contract with the Notion database: renaming a column in Notion makes every write to it fail.
FIELD_COLUMNS = {
    (f"{COLUMN_EMOJI[field]} {label}" if field in COLUMN_EMOJI else label): field
    for field, label in FIELD_LABELS.items()
}
FIELD_TO_COLUMN = {field: column for column, field in FIELD_COLUMNS.items()}
TITLE_COLUMN = "Scheme name"  # the page's name
NAME_COLUMN = (
    "🔤 Scheme name"  # the same name among the fields. Rules on the board (⚡) copy an edit of one to the other
)
COLUMN_TYPES = {
    FIELD_TO_COLUMN["scheme"]: "title",
    FIELD_TO_COLUMN["who_is_it_for"]: "multi_select",
    FIELD_TO_COLUMN["what_it_gives"]: "multi_select",
    FIELD_TO_COLUMN["scheme_type"]: "multi_select",
    FIELD_TO_COLUMN["planning_area"]: "select",
    FIELD_TO_COLUMN["image"]: "files",  # shows the picture, not just its address
    "Status": "select",
    "Type": "select",
    "Changed by AI": "multi_select",
    "Last updated": "date",
    "Scheme ID": "rich_text",
    "Check ID": "rich_text",
    NAME_COLUMN: "rich_text",
}
COLUMN_TYPES.update({column: "rich_text" for column in FIELD_COLUMNS if column not in COLUMN_TYPES})
# Tag fields only take these options; anything else a volunteer adds is dropped on write.
TAG_OPTIONS = {"who_is_it_for": WHO_IS_IT_FOR, "what_it_gives": WHAT_IT_GIVES, "scheme_type": SCHEME_TYPE}
ALLOWED_OPTIONS = {field: set(tags) for field, tags in TAG_OPTIONS.items()}
CENTRE_FIELDS = ("address", "phone", "email", "planning_area")
SEE_CENTRES = "See Centres"
AREA_SECONDS = 20  # for OneMap; nobody is waiting for this job, as they are for the Slack form
# Their source numbers, such as [2](https://...), count on from one to the next, in the order of the scheme page
CITED_FIELDS = ("llm_description", "eligibility", "how_to_apply")
LINKED_COLUMNS = {FIELD_TO_COLUMN[field] for field in (*CITED_FIELDS, "link")}  # the others hold plain text
LIST_FIELDS = tuple(ALLOWED_OPTIONS)
NOTION_HOSTS = ("notion.so", "notion.com", "notion.site", "notionusercontent.com")


class SendBack(ValueError):
    """An Approved row that the volunteer has to fix first. The message says how."""

    again = " Then set Status to Approved again."
    seen: Optional[Callable[[], Any]] = None  # to run once the volunteer has the message


class CannotSave(SendBack):
    """An Approved row that can only be rejected."""

    again = " Set Status to Rejected to remove this row."


def notion_option(tag: str) -> str:
    """Notion option names can't contain commas, so "a, b" shows as "a / b"."""
    return tag.replace(", ", " / ").replace(",", " / ")


NOTION_TO_TAG = {notion_option(tag): tag for tags in TAG_OPTIONS.values() for tag in tags}


def notion_config() -> Optional[Dict[str, str]]:
    """Return the Notion config from env, or None when this deploy must not touch Notion, as in development."""
    token = os.getenv("NOTION_API_TOKEN")
    data_source = os.getenv("NOTION_CONTENT_CHECK_DATA_SOURCE_ID")
    if not (token and data_source) or os.getenv("FB_PROJECT_ID") != PROD_PROJECT_ID:
        return None
    return {"token": token, "data_source": data_source}


#### Values


def _as_list(value: Any) -> List[str]:
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple)) else str(value).split(",")
    return [str(item).strip() for item in items if str(item).strip()]


def _as_text(value: Any) -> str:
    return ", ".join(_as_list(value)) if isinstance(value, (list, tuple)) else str(value or "")


def allowed_tags(field: str, value: Any) -> List[str]:
    """A tag field's options that are on the allowed list (new_scheme/constants.py), in order.
    Accepts Firestore names or Notion's comma-free names."""
    tags = (NOTION_TO_TAG.get(option, option) for option in _as_list(value))
    return [tag for tag in tags if tag in ALLOWED_OPTIONS[field]]


def scheme_centres(fields: Dict[str, Any]) -> List[Centre]:
    return read_centres(fields, fields.get("planning_area"))


def centre_text(centres: List[Centre]) -> str:
    """One line per centre: address | phone | email | PLANNING AREA."""
    lines = []
    for centre in centres:
        line = to_lines([centre])[0]
        area = (
            centre.area if centre.address and centre.area != NO_AREA else ""
        )  # without an address, the line starts with it
        lines.append(f"{line} | {area}" if area else line)
    return "\n".join(filter(None, lines))


def typed_centres(text: str, older_areas: Collection[str] = ()) -> List[Centre]:
    """The centres in the Centres column. Raises ValueError for a line that can't be read. ``older_areas``: those that the
    row itself shows, such as "South West District", which are no planning areas today."""
    areas = {area.upper(): area for area in (*older_areas, *PLANNING_AREAS) if area}
    centres = []
    for line in text.splitlines():
        rest, _, last = line.rpartition("|")
        area = areas.get(last.strip().upper(), "") if rest else ""
        for each in parse_lines(rest if area else line):
            if (each.email and "@" not in each.email) or (each.phone and not re.search(r"\d", each.phone)):
                raise ValueError(
                    f'This line has something that is no phone, email or planning area: "{line.strip()[:80]}"'
                )
            centres.append(each._replace(area=area or each.area))
    return centres


def suggested_centres(record: Dict[str, Any]) -> List[Centre]:
    """The centres, or the one address, that the AI suggested, with the areas it found."""
    new = {s["field"]: s.get("new_value") for s in record.get("suggestions") or []}
    return scheme_centres(new.get("centres") or new)


def picked_logo(links: List[str], old: str) -> str:
    """The logo to save. Like the board's Ready? field, it allows one picture, so that nobody has to guess which is used."""
    if len(links) > 1:
        raise SendBack("There is more than one picture in Logo. Keep only the right one.")
    new = links[0] if links else ""
    if not links or (new and new == old):
        return new
    if not new:
        raise SendBack(
            "The new logo is an upload, and links to uploads stop working. Add the link of an image instead."
        )
    if not new.startswith("https://"):
        raise SendBack("The link of the new logo has to start with https://.")
    if (urlsplit(new).hostname or "").endswith(NOTION_HOSTS):  # "Copy image address" on a picture in Notion
        raise SendBack(
            "The link of the new logo only works in Notion. Copy the picture's link from the website instead."
        )
    return new


def stored_value(scheme: Dict[str, Any], field: str) -> Any:
    """A scheme's current value as the review row shows it. The website shows llm_description,
    falling back to the legacy description. Centres is empty when there is only one."""
    if field == "centres":
        centres = scheme_centres(scheme)
        return centre_text(centres) if len(centres) > 1 else ""
    if field == "llm_description":
        return scheme.get("llm_description") or scheme.get("description") or ""
    if field in LIST_FIELDS:
        return _as_list(scheme.get(field))
    return scheme.get(field) or ""


def field_snapshot(scheme: Dict[str, Any]) -> Dict[str, Any]:
    """The scheme's row fields as Firestore stores them (tags untranslated), for ``pushed_values``."""
    return {
        field: stored_value(scheme, field) if field in ("llm_description", "centres") else scheme.get(field)
        for field in FIELD_COLUMNS.values()
    }


def in_current_tags(scheme: Dict[str, Any]) -> Dict[str, Any]:
    """Old-vocabulary tags in today's terms (some move field). Approving saves them that way."""
    return {**scheme, **translate_legacy({field: _as_list(scheme.get(field)) for field in LIST_FIELDS})}


def area_option(value: Any) -> str:
    """A planning area as the dropdown has it, or "" for one that it doesn't have, such as "South West District" in an older
    listing."""
    area = _as_text(value).strip()
    return area.upper() if area.upper() in PLANNING_AREAS else area if area in (NO_AREA, SEE_CENTRES) else ""


def _stored_form(field: str, value: Any) -> Any:
    """A value in the form a row gives it back, so that the two can be compared: tags as a list, everything else as
    trimmed text (lists joined with ", "), without the names of its sources."""
    if field in LIST_FIELDS:
        return _as_list(value)
    if field == "planning_area":
        return area_option(value)
    text = _as_text(value).strip()
    return to_markdown(linked_text(text)) if FIELD_TO_COLUMN[field] in LINKED_COLUMNS else text


def _row_form(field: str, value: Any) -> Any:
    """A row value in the form an approval saves it: allowed tags only, text trimmed."""
    if field in LIST_FIELDS:
        return allowed_tags(field, value)
    text = _as_text(value).strip()
    titled = MARKDOWN.fullmatch(text) if field == "link" else None  # Notion can show a pasted link by its page's title
    return titled["url"] if titled and titled["url"] else text


def with_source_names(text: str, known: Sequence[Any]) -> str:
    """The text with its links as the ``known`` texts have them. A row can't hold the name of a source, and Notion
    rewrites some addresses."""
    links: Dict[str, re.Match] = {}
    for link in (link for each in known for link in MARKDOWN.finditer(_as_text(each)) if link["url"]):
        if (
            link["title"] or link_key(link["url"]) not in links
        ):  # the same address can also be a normal link, without a name
            links[link_key(link["url"])] = link

    def restore(link: re.Match) -> str:
        old = link["url"] and links.get(link_key(link["url"]))
        if not old:
            return link[0]
        title = link["title"] or old["title"]
        name = f' "{title}"' if title and link["label"].isdigit() else ""
        return f"[{link['label']}]({old['url']}{name})"

    return MARKDOWN.sub(restore, text)


#### What a reviewer typed stays


def kept_since(scheme: Dict[str, Any], field: str) -> Any:
    """When a reviewer typed the live value, or None. The AI's value for such a field is shown, never filled in. A list of
    centres would also replace the one address, phone and email."""
    edits = scheme.get("reviewer_edits") or {}
    return next((edits[each] for each in (field, *CENTRE_FIELDS * (field == "centres")) if each in edits), None)


def reviewer_edits(
    values: Dict[str, Any], scheme: Dict[str, Any], record: Dict[str, Any], now: datetime
) -> Dict[str, Any]:
    """{field: when} for the scheme's values that a reviewer typed, after this approval. A field is added when the row no
    longer has what the push filled in, and removed when the reviewer took the AI's value."""
    edits = dict(scheme.get("reviewer_edits") or {})
    if record.get("pushed_values") is None:
        return edits
    pushed = in_current_tags(record["pushed_values"])
    changes = suggested_changes(pushed, record)
    for column, field in FIELD_COLUMNS.items():
        if column not in values or values[column] == SEE_CENTRES:
            continue
        live = pushed.get(field)
        row = picked_logo(values[column], _as_text(live)) if field == "image" else values[column]
        row, live = (_stored_form(field, _row_form(field, each)) for each in (row, live))
        suggested = _stored_form(field, _row_form(field, changes[field]["new_value"])) if field in changes else live
        filled_in = live if kept_since(scheme, field) else suggested
        if row != filled_in and row == suggested:
            for each in (field, *CENTRE_FIELDS * (field == "centres")):
                edits.pop(each, None)
        elif row != filled_in:
            edits[field] = now
    return edits


#### Contact check -> phone/email suggestions


def _split_contacts(value: Any) -> List[str]:
    return [part.strip() for part in re.split(r"[,;\n]", _as_text(value)) if part.strip()]


def _phone_key(phone: str) -> str:
    """Digits used to compare phones. Must match phone_key in scheme-processor's content_check.py,
    which wrote the gone numbers: 1800/1900 numbers stay whole, a 10-digit 65... drops the 65."""
    digits = re.sub(r"\D", "", phone)
    return digits[2:] if len(digits) == 10 and digits.startswith("65") else digits


def contact_changes(scheme: Dict[str, Any], contact_check: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Turn the regex contact check into phone/email suggestions. Only a stored phone/email that is
    gone from the site changes the field: it is removed, and contacts new on the same page are
    added. Gone contacts are emails (lowercase) or a _phone_key; replacements are as the page
    writes them."""
    gone = {entry["contact"] for entry in contact_check}
    added = sorted({r for entry in contact_check for r in entry.get("replacements", [])})
    sources = [page for entry in contact_check for page in entry.get("pages", [])]
    changes: Dict[str, Dict[str, Any]] = {}
    for field, is_email in (("phone", False), ("email", True)):
        key = (lambda c: c.lower()) if is_email else _phone_key
        before = _split_contacts(scheme.get(field))
        kept = [c for c in before if key(c) not in gone]
        if len(kept) == len(before):
            continue
        kept_keys = {key(c) for c in kept}
        fresh = {key(c): c for c in added if ("@" in c) == is_email and key(c) not in kept_keys}
        new = kept + list(fresh.values())
        changes[field] = {"new_value": ", ".join(new), "page_url": sources[0] if sources else None}
    return changes


#### Monthly push


def suggested_changes(scheme: Dict[str, Any], record: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """{field: {new_value, quote, page_url}} from the AI's suggestions and the contact check
    (which has no quote). With several centres, nothing here may change just one address, phone or email:
    the page doesn't say which centre a new number is for, so a contact that is gone only gets a note."""
    changes = {
        s["field"]: {"new_value": s.get("new_value"), "quote": s.get("quote"), "page_url": s.get("page_url")}
        for s in record.get("suggestions") or []
        if s.get("field") in FIELD_TO_COLUMN
    }
    if "centres" in changes:
        changes["centres"]["new_value"] = centre_text(scheme_centres(changes["centres"]["new_value"]))
    if "centres" in changes or stored_value(scheme, "centres"):
        return {field: change for field, change in changes.items() if field not in CENTRE_FIELDS}
    for field, change in contact_changes(scheme, record.get("contact_check") or []).items():
        changes.setdefault(field, change)
    return changes


def row_properties(
    scheme_id: str,
    check_id: str,
    scheme: Dict[str, Any],
    changes: Dict[str, Dict[str, Any]],
    kind: str = EDIT,
) -> Dict[str, Any]:
    """Plain row values: every field pre-filled, changed fields holding the new value.
    "Last updated" is when the listing was last saved (the website's "Last updated"), so the
    review board can sort the stalest listings first."""
    listed = as_datetime(scheme.get("last_scraped_update"))
    changes = {field: change for field, change in changes.items() if not kept_since(scheme, field)}
    values: Dict[str, Any] = {}
    for column, field in FIELD_COLUMNS.items():
        value = changes[field]["new_value"] if field in changes else stored_value(scheme, field)
        # Tag fields show only allowed options, so the row holds exactly what an approval saves.
        if field in LIST_FIELDS:
            values[column] = [notion_option(tag) for tag in allowed_tags(field, value)]
        else:
            values[column] = area_option(value) if field == "planning_area" else _as_text(value)
    if values[FIELD_TO_COLUMN["centres"]]:
        values.update({FIELD_TO_COLUMN[field]: SEE_CENTRES for field in CENTRE_FIELDS})
    values.update(
        {
            "Status": STATUS_WAITING,
            "Type": kind,
            "Changed by AI": [FIELD_LABELS[field] for field in FIELD_COLUMNS.values() if field in changes],
            "Last updated": listed.date().isoformat() if listed else None,
            "Scheme ID": scheme_id,
            "Check ID": check_id,
            NAME_COLUMN: values[TITLE_COLUMN],
        }
    )
    return values


def _paragraph_text(label: str, value: str) -> List[dict]:
    return [{"type": "text", "text": {"content": label}, "annotations": {"bold": True}}, *rich_text(value)]


def _box(emoji: str, color: str, text: List[dict]) -> dict:
    icon = {"type": "emoji", "emoji": emoji}
    return {"type": "callout", "callout": {"icon": icon, "color": f"{color}_background", "rich_text": text}}


def _compared(text: str, other: str) -> List[dict]:
    """A cell's text, with the lines that the other version has too in gray, so that the rest stands out."""
    other_lines = {to_markdown(linked_text(line.strip())) for line in other.splitlines()}
    pieces: List[dict] = []
    for same, lines in groupby(
        text.splitlines(keepends=True), lambda line: to_markdown(linked_text(line.strip())) in other_lines
    ):
        for piece in linked_text("".join(lines)):
            look = {**piece.get("annotations", {}), "color": "gray"} if same else piece.get("annotations", {})
            pieces.append({**piece, "annotations": look})
    return pieces if len(pieces) <= MAX_PIECES else linked_text(text)


def _shown(field: str, value: Any) -> str:
    """A value as the table shows it: one tag per line, so that a new one is easy to see, and links that open."""
    if field in LIST_FIELDS:
        return "\n".join(allowed_tags(field, value))
    text = _as_text(value).strip()
    return f"[{text}]({text})" if field in ("link", "image") and text else text


def _sources(new: str, change: Dict[str, Any], scheme: Dict[str, Any]) -> List[dict]:
    """Where the suggested value comes from: its numbered sources by name, or else the page, and the AI's quote."""
    numbered = {link["url"]: link for link in MARKDOWN.finditer(new) if link["url"] and link["label"].isdigit()}
    links = [(f"[{link['label']}] {link['title'] or urlsplit(url).netloc}", url) for url, link in numbered.items()]
    page = change.get("page_url") or scheme.get("link")
    if not links and page and re.match(r"https?://", page):
        links = [("Open the source page", page)]
    pieces = [
        piece
        for name, url in links[:30]
        for piece in (*rich_text("\n"), {"type": "text", "text": {"content": name[:200], "link": {"url": url[:2000]}}})
    ]
    quote = (change.get("quote") or "").strip()
    return [*pieces, *({**piece, "annotations": {"color": "gray"}} for piece in rich_text(quote and f'\n"{quote}"'))]


def _table(rows: List[List[List[dict]]]) -> dict:
    lines = [{"type": "table_row", "table_row": {"cells": cells}} for cells in rows]
    return {
        "type": "table",
        "table": {"table_width": len(rows[0]), "has_column_header": True, "has_row_header": True, "children": lines},
    }


def _folded(title: str, block: dict) -> dict:
    return {"type": "toggle", "toggle": {"rich_text": rich_text(title), "children": [block]}}


HOW = "Click a field to change it. When you are done, set Status to Approved. Nothing is saved until you do."
INTRO = {  # the website's link goes between the two parts
    EDIT: ("Check the fields above against the ", f". {HOW} Rejected leaves schemes.sg as it is."),
    NEW: (
        "This scheme is not on schemes.sg yet. Check the fields above against the ",
        f". {HOW} Rejected leaves it out.",
    ),
    RETIRE: (
        "Someone asked to retire this scheme. Set Status to Approved to take it off SchemesSG and out of search "
        "for good, or to Rejected to keep it. The fields show the live listing, and changes to them are not saved."
    ),
}


def review_blocks(
    scheme: Dict[str, Any],
    changes: Dict[str, Dict[str, Any]],
    contact_check: List[Dict[str, Any]],
    review_notes: List[str],
    kind: str = EDIT,
) -> List[dict]:
    """Row body: what to do, what to check before approving, and a note for contacts gone from the site that are not in the
    phone/email fields. Folded away, because people edit the fields and nothing here: a table with the live and the suggested
    value of each field, or the sources of a new scheme."""
    if kind == RETIRE:
        blocks = [_box("🛑", "red", rich_text(INTRO[RETIRE]))]
    else:
        before, after = INTRO[kind]
        link = (changes.get("link") or {}).get("new_value") or scheme.get("link") or ""
        website = linked_text(f"[scheme's website]({link})") if re.match(r"https?://", link) else rich_text("website")
        blocks = [_box("👆", "gray", [*rich_text(before), *website, *rich_text(after)])]
    for field in filter(lambda each: each in changes and kept_since(scheme, each), FIELD_COLUMNS.values()):
        review_notes = [
            *review_notes,
            f"{FIELD_LABELS[field]}: the AI suggests another text, but a reviewer wrote the current one, so it stays unless "
            "you change it. The suggestion is in the comparison below",
        ]
    if review_notes:
        listed = "\n".join(f"- {note}" for note in review_notes)
        blocks.append(_box("🔎", "orange", _paragraph_text("Check before you approve\n", listed)))
    unlisted = [e["contact"] for e in contact_check if not ({"phone", "email"} & changes.keys())]
    where = "Check the phone/email fields and the scheme's pages."
    if "centres" in changes or stored_value(scheme, "centres"):
        new = sorted({contact for e in contact_check for contact in e.get("replacements", [])})
        where = (f"New on the same pages: {', '.join(new)}. " if new else "") + "Fix the right line in Centres."
    if unlisted:
        blocks.append(_box("📞", "yellow", rich_text(f"No longer on the website: {', '.join(unlisted)}. {where}")))

    cited = "\n".join(_as_text(scheme.get(field)) for field in CITED_FIELDS)
    if kind == NEW and (sources := _sources(cited, {}, {})[1:]):
        paragraph = {"type": "paragraph", "paragraph": {"rich_text": sources}}
        blocks.append(_folded("Names of the numbered sources", paragraph))

    rows = []
    for field in FIELD_COLUMNS.values():
        if field not in changes:
            continue
        new = _shown(field, changes[field]["new_value"])
        old = centre_text(scheme_centres(scheme)) if field == "centres" else _shown(field, stored_value(scheme, field))
        name = [{"type": "text", "text": {"content": FIELD_TO_COLUMN[field]}, "annotations": {"bold": True}}]
        if since := kept_since(scheme, field):
            typed = as_datetime(since)
            when = f" on {typed.day} {typed:%b %Y}" if typed else ""
            kept = f"\nNot filled in: a reviewer wrote the current text{when}"
            name += [{**piece, "annotations": {"color": "orange"}} for piece in rich_text(kept)]
        name += _sources(new, changes[field], scheme)
        rows.append([name, _compared(old, new) or rich_text("(empty)"), _compared(new, old) or rich_text("(empty)")])
    if rows:
        header = [rich_text(title) for title in ("Field", "On schemes.sg now", "Suggested")]
        blocks.append(
            _folded(
                "Compare with what is on schemes.sg now (only to read: edit the fields above)", _table([header, *rows])
            )
        )
    return blocks


def existing_rows(notion: NotionClient, data_source: str) -> List[Dict[str, Any]]:
    """{page_id, status, check_id, scheme_id} for every row on the review board."""
    rows = []
    for page in notion.query_all(data_source):
        values = decode_row(page)
        rows.append(
            {
                "page_id": page["id"],
                "status": values.get("Status"),
                "check_id": values.get("Check ID"),
                "scheme_id": values.get("Scheme ID"),
            }
        )
    return rows


def row_of(db, rows: List[Dict[str, Any]], scheme_id: str, record_id: str, is_entry: bool) -> Optional[Dict[str, Any]]:
    """The row to refresh: this record's own after a push that failed halfway, or the last monthly check's. A submission's row
    is never replaced by another record."""
    for row in rows:
        if row["check_id"] == record_id:
            return row
        if not is_entry and row["scheme_id"] == scheme_id:
            if not (row["check_id"] and db.collection(ENTRIES).document(row["check_id"]).get().exists):
                return row
    return None


def sync_tag_options(notion: NotionClient, data_source: str) -> None:
    """Set the tag columns' dropdowns to exactly the allowed lists, so volunteers only see tags
    an approval saves. Runs at the start of every push, so taxonomy updates reach Notion."""
    properties = {
        FIELD_TO_COLUMN[field]: {"multi_select": {"options": [{"name": notion_option(tag)} for tag in tags]}}
        for field, tags in TAG_OPTIONS.items()
    }
    properties[NAME_COLUMN] = {"rich_text": {}}
    statuses = (STATUS_WAITING, STATUS_APPROVED, STATUS_REJECTED)
    properties["Status"] = {"select": {"options": [{"name": status} for status in statuses]}}
    properties["Type"] = {"select": {"options": [{"name": kind} for kind in (EDIT, NEW, RETIRE)]}}
    properties[FIELD_TO_COLUMN["centres"]] = {"rich_text": {}}
    areas = [*sorted(PLANNING_AREAS), NO_AREA, SEE_CENTRES]
    properties[FIELD_TO_COLUMN["planning_area"]] = {"select": {"options": [{"name": area} for area in areas]}}
    properties[FIELD_TO_COLUMN["image"]] = {"files": {}}
    properties[FIELD_TO_COLUMN["link"]] = {
        "rich_text": {}
    }  # a click on a URL column opens the page instead of editing it
    notion.update_data_source(data_source, properties)


def push_flagged(
    check_ids: Sequence[str],
    db=None,
    notion: Optional[NotionClient] = None,
    cfg: Optional[Dict[str, str]] = None,
    now: Optional[datetime] = None,
    entry_ids: Sequence[str] = (),
) -> Dict[str, Any]:
    """Put each flagged scheme's contentChecks record, and each submission, on the Notion review board."""
    cfg = cfg or notion_config()
    if not cfg:
        logger.info("Notion review push skipped: NOTION_* not set")
        return {"skipped": "notion not configured"}
    db = db or get_firestore_client()
    notion = notion or NotionClient(cfg["token"])
    now = now or datetime.now(timezone.utc)
    counts = {"created": 0, "updated": 0, "skipped_decided": 0, "failed": 0}

    try:
        sync_tag_options(notion, cfg["data_source"])
    except Exception as e:
        logger.error(f"Notion tag dropdown sync failed (push continues): {e}")
    rows = existing_rows(notion, cfg["data_source"])
    for collection, record_id in [*((CHECKS, i) for i in check_ids), *((ENTRIES, i) for i in entry_ids)]:
        try:
            is_entry = collection == ENTRIES
            record = db.collection(collection).document(record_id).get().to_dict()
            if not record:
                raise ValueError(f"{collection}/{record_id} not found")
            kind = entry_kind(record) if is_entry else EDIT
            scheme_id = target_id(record) if is_entry else record["scheme_id"]
            scheme = (db.collection(SCHEMES).document(scheme_id).get().to_dict() or {}) if scheme_id else {}
            # Taken before translation, so translated or dropped tags count as changed on approval.
            pushed_values = field_snapshot(scheme) if scheme else {}
            if is_entry:
                record = {**record, **entry_record(db, record, scheme)}
            if kind == NEW:
                scheme = draft_scheme(record, {})
            scheme = in_current_tags(scheme)
            changes = suggested_changes(scheme, record)
            notes = list(record.get("review_notes") or [])
            row = row_of(db, rows, scheme_id, record_id, is_entry)
            for other in rows:
                if scheme_id and other["scheme_id"] == scheme_id and other is not row:
                    link = f"https://app.notion.com/p/{other['page_id'].replace('-', '')}"
                    notes.append(f"Another row is about this scheme too. Read both before you approve one: {link}")
            values = row_properties(scheme_id, record_id, scheme, changes, kind=kind)
            props = encode_properties(values, COLUMN_TYPES, LINKED_COLUMNS)
            blocks = review_blocks(scheme, changes, record.get("contact_check") or [], notes, kind=kind)
            if row and row["status"] in (STATUS_APPROVED, STATUS_REJECTED):
                # The hourly sweep is about to apply the verdict; the next monthly check catches anything newer.
                logger.warning(f"Notion row for {scheme_id} is {row['status']}; not refreshed with {record_id}")
                counts["skipped_decided"] += 1
                continue
            batch = db.batch()
            if row:
                notion.update_page(row["page_id"], props)
                notion.replace_children(row["page_id"], blocks)
                page_id = row["page_id"]
                if row.get("check_id") and row["check_id"] != record_id:
                    # The volunteer only ever sees the newest check, so the one it replaces is deleted.
                    batch.delete(db.collection(CHECKS).document(row["check_id"]))
                counts["updated"] += 1
                rows.remove(row)
            else:
                page_id = notion.create_page(cfg["data_source"], props, blocks)["id"]
                counts["created"] += 1
            batch.update(
                db.collection(collection).document(record_id),
                {
                    "notion_page_id": page_id,
                    "pushed_at": now,
                    "pushed_values": pushed_values,
                    "row_name": values[TITLE_COLUMN].strip(),
                },
            )
            batch.commit()
            rows.append({"page_id": page_id, "status": STATUS_WAITING, "check_id": record_id, "scheme_id": scheme_id})
        except Exception as e:
            logger.error(f"Notion review push failed for {collection}/{record_id}: {e}")
            counts["failed"] += 1

    logger.info(f"Notion review push: {counts}")
    return counts


def entry_record(db, entry: Dict[str, Any], scheme: Dict[str, Any]) -> Dict[str, Any]:
    """What a submission's row shows, under the names that a contentChecks record has."""
    kind, other = entry_kind(entry), entry.get("mergedInto")
    if kind != NEW and not scheme:
        raise ValueError(f"scheme {target_id(entry)!r} not found")
    merge_target = db.collection(SCHEMES).document(other).get().to_dict() if other else None
    return {
        "suggestions": draft_changes(entry, scheme) if kind == EDIT else [],
        "review_notes": entry_notes(entry, scheme, merge_target),
    }


#### Hourly sweep


def edited_name(values: Dict[str, Any], record: Dict[str, Any]) -> str:
    """The scheme's name from the page's title or the field, whichever the volunteer edited. An emptied one doesn't count."""
    names = [name.strip() for name in (values.get(TITLE_COLUMN), values.get(NAME_COLUMN)) if name and name.strip()]
    edited = {name for name in names if name != record.get("row_name")}
    if len(edited) > 1:
        raise SendBack("The name of this page and the Scheme name field are different. Make them the same.")
    return next(iter(edited), names[0] if names else "")


def approved_centres(
    text: str, scheme: Dict[str, Any], suggested: Sequence[Centre], was_empty: bool
) -> Dict[str, Any]:
    """Address, phone, email and planning area from the Centres column. Raises SendBack when saving could lose a centre
    or the areas we have."""
    live = scheme_centres(scheme)
    try:
        centres = typed_centres(text, {each.area for each in (*live, *suggested)})
    except ValueError as e:
        raise SendBack(f"{e} Fix that line in Centres. It can end with a planning area, such as BEDOK.") from e
    if not centres:
        logger.warning(f"Notion review {scheme.get('scheme')}: Centres was emptied; the centres are kept")
        return {}
    missing = [one for one in live if one.address and not any(same_place(one, each) for each in centres)]
    if was_empty and missing:  # the volunteer never saw these as lines, so leaving them out was not a choice
        raise SendBack(f"Centres has to list every centre. Add this to it:\n{centre_text(missing)}\n")
    known = [*live, *suggested]
    old_areas = {each.area for each in known}

    def maybe_old(each: Centre) -> bool:
        """The address was changed, and the area after it may still be that of the old one."""
        return bool(each.address) and each.area in old_areas and not any(same_place(each, one) for one in known)

    looked_up = add_areas(
        [each._replace(area="") if maybe_old(each) else each for each in centres], known, AREA_SECONDS
    )
    centres = [new._replace(area=new.area or typed.area) for new, typed in zip(looked_up, centres)]
    unknown = "; ".join(each.address for each in centres if each.address and not each.area)
    # Areas that no centre has: an older listing has fewer areas than addresses, and saving would drop them
    loose = set(_as_list(scheme.get("planning_area"))) - {NO_AREA} - {each.area for each in (*live, *centres)}
    if unknown and loose:
        raise SendBack(f"No planning area was found for: {unknown}. Check the postal code.")
    if unknown:
        logger.warning(f"Notion review {scheme.get('scheme')}: no planning area found for {unknown}")
    return to_fields(centres)


def approved_update(
    values: Dict[str, Any],
    scheme: Dict[str, Any],
    pushed_values: Optional[Dict[str, Any]] = None,
    suggested: Sequence[Centre] = (),
    drafts: Sequence[Any] = (),
) -> Dict[str, Any]:
    """Firestore fields from an Approved row: only those that differ from ``pushed_values`` (the
    scheme at push time), i.e. changed by the AI or the volunteer. Without ``pushed_values`` (records
    pushed before it existed) the row is compared with the scheme as it is now.

    - A column missing from the row is skipped, never blanked.
    - If Firestore also changed the field since the push, the row's value wins: see ``checked_update``.
    - Tag fields keep only allowed options (older tags no longer on the list are dropped).
    - A new address brings its planning area, unless the volunteer typed one.
    - Planning area stored as a list is saved as a list (the row's text split on commas).
    - Centres, when filled in, stands for four columns and is saved as lists. Areas come from the live
      centres and the ``suggested`` ones; only a new address is looked up.
    - Description goes to both llm_description and description.
    - Source numbers are counted again across eligibility and how to apply, as a Slack approval does.
    - Sources get their names back from the live texts and the AI's ``drafts``.
    - Scheme name and link are never blanked."""
    scheme_id = values.get("Scheme ID")
    current = field_snapshot(scheme)
    base = current if pushed_values is None else pushed_values
    update: Dict[str, Any] = {}
    several = _as_text(values.get(FIELD_TO_COLUMN["centres"])).strip() or base.get("centres") or current["centres"]
    for column, field in FIELD_COLUMNS.items():
        if field in CENTRE_FIELDS and values.get(column) == SEE_CENTRES:
            continue
        if column not in values:
            logger.warning(f"Notion review {scheme_id}: column {column!r} missing from the row; {field} not saved")
            continue
        if field == "image":
            new = picked_logo(values[column], _as_text(base.get(field)))
        else:
            new = _row_form(field, values[column])
        if _stored_form(field, new) == _stored_form(field, base.get(field)):
            continue  # nobody changed it in Notion; keep whatever Firestore has now
        if several and field in CENTRE_FIELDS:
            if new:
                raise SendBack(
                    f"{column} was changed, but this scheme has several centres. Make that change in Centres."
                )
            continue
        if field == "link" and new and not re.fullmatch(r"https?://\S+", new):
            raise SendBack("The scheme link has to be one web address that starts with https://.")
        if field == "planning_area":
            new = area_option(new) or NO_AREA
        if field in CITED_FIELDS:
            new = with_source_names(new, [*(scheme.get(each) for each in CITED_FIELDS), *base.values(), *drafts])
        update[field] = new
    if update.get("address") and update.get("planning_area") in (None, *(each.area for each in suggested)):
        # Nobody typed an area, so it follows the address. Otherwise the scheme stays listed in its old town.
        known = [*scheme_centres(scheme), *suggested]
        update["planning_area"] = add_areas([Centre(update["address"])], known, AREA_SECONDS)[0].area or NO_AREA
    if "planning_area" in update and isinstance(scheme.get("planning_area"), list):
        update["planning_area"] = [area.strip() for area in update["planning_area"].split(",") if area.strip()]
    if "centres" in update:
        was_empty = not (base.get("centres") or len(suggested) > 1)
        update.update(approved_centres(update.pop("centres"), scheme, suggested, was_empty))
    if any(field in update for field in CITED_FIELDS):
        texts = [_as_text(update.get(field, scheme.get(field))) for field in CITED_FIELDS]  # older ones can be lists
        for field, old, new in zip(CITED_FIELDS, texts, renumber_citations(*texts)):
            if new != old:
                update[field] = new
    if "llm_description" in update:
        update["description"] = update["llm_description"]
    for field in ("link", "scheme"):
        if field in update and not update[field]:
            update.pop(field)  # never blank the scheme link or name
    return update


def checked_update(
    ref, record: Dict[str, Any], values: Dict[str, Any], scheme: Dict[str, Any], suggested: Sequence[Centre]
):
    """``approved_update``, but a field that someone else changed since the push goes back to the volunteer once: another row
    about the same scheme, or a correction. What is live now then counts as seen, so approving again saves the row."""
    pushed = record.get("pushed_values")
    drafts = [
        *(s.get("new_value") for s in record.get("suggestions") or []),
        *(record.get("llm_fields") or {}).values(),
    ]
    update = approved_update(values, scheme, pushed, suggested, drafts)
    if not pushed:
        return update
    live = field_snapshot(scheme)

    def edited(field: str) -> bool:
        """Whether the row itself has another value. An area or a source number can change only because another field did."""
        row = values.get(FIELD_TO_COLUMN[field])
        return row != SEE_CENTRES and _stored_form(field, _row_form(field, row)) != _stored_form(
            field, pushed.get(field)
        )

    several = edited("centres")
    unseen = [
        field
        for field in FIELD_COLUMNS.values()
        if field in update
        and (edited(field) or several and field in CENTRE_FIELDS)
        and _stored_form(field, live[field]) != _stored_form(field, pushed.get(field))
        and _stored_form(field, live[field]) != _stored_form(field, update[field])
    ]
    if unseen:
        now = "\n".join(f"- {FIELD_LABELS[field]}: {_as_text(live[field])[:1500] or '(empty)'}" for field in unseen)
        back = SendBack(
            f"Someone changed this scheme after this row was made. It now says:\n{now}\nFix the row if you need to."
        )
        back.seen = lambda: ref.update({"pushed_values": {**pushed, **{field: live[field] for field in unseen}}})
        raise back
    return update


def replaced_since_push(scheme: Dict[str, Any], record: Dict[str, Any]) -> bool:
    """True when the scheme's link changed after the push, so the volunteer reviewed the old site."""
    pushed = record.get("pushed_values") or {}
    return "link" in pushed and scheme.get("link") != pushed["link"]


def apply_row(db, values: Dict[str, Any], reviewer: str, now: datetime) -> Tuple[str, Optional[str]]:
    """Apply one decided row to Firestore. Returns (outcome, detail). Raises on a failed write,
    so the row stays in Notion for the next run. A record no longer pending was already applied by an
    earlier run whose trash step failed, so it is left as it is ("already_applied")."""
    check_id, scheme_id, status = values.get("Check ID"), values.get("Scheme ID"), values.get("Status")
    if not check_id:
        raise ValueError("row has no Check ID")
    check_ref = db.collection(CHECKS).document(check_id)
    record = check_ref.get().to_dict()
    if not record:
        # Not by the Type column, which a volunteer can change
        entry_ref = db.collection(ENTRIES).document(check_id)
        if entry := entry_ref.get().to_dict():
            return apply_entry(db, entry_ref, entry, values, reviewer, now)
        raise ValueError(f"{check_id} is not in {CHECKS} or {ENTRIES}")
    if not scheme_id:
        raise ValueError("row has no Scheme ID")
    if record.get("status") != PENDING:
        return "already_applied", f"already {record.get('status')}"
    scheme_ref = db.collection(SCHEMES).document(scheme_id)
    scheme = scheme_ref.get().to_dict()

    if scheme is None:
        outcome, detail = "skipped", "scheme not found"
    elif scheme.get("status") == RETIRED_STATUS:
        outcome, detail = "skipped", "scheme retired"
    elif replaced_since_push(scheme, record):
        outcome, detail = "skipped", "the scheme's link was replaced after the push"
    else:
        outcome, detail = ("approved", None) if status == STATUS_APPROVED else ("rejected", None)

    decision = {"status": outcome, "decided_at": now, "decided_by": reviewer}
    if outcome == "skipped":
        check_ref.update({**decision, "skip_reason": detail, "expires_at": now + SKIPPED_RETENTION})
        return outcome, detail

    # Approved or Rejected, a volunteer has confirmed the listing, so the website's "Last updated"
    # (last_scraped_update, as an approved submission sets it) becomes the decision time.
    scheme_update: Dict[str, Any] = {
        "content_pages": record.get("new_pages") or scheme.get("content_pages") or [],
        "last_scraped_update": now,
    }
    if outcome == "approved":
        values = {**values, TITLE_COLUMN: edited_name(values, record)}
        scheme_update.update(checked_update(check_ref, record, values, scheme, suggested_centres(record)))
        edits = reviewer_edits(values, scheme, record, now)
        if edits != (scheme.get("reviewer_edits") or {}):
            scheme_update["reviewer_edits"] = edits
    batch = db.batch()
    batch.update(scheme_ref, scheme_update)
    batch.update(check_ref, {**decision, "new_snapshot": firestore.DELETE_FIELD})  # up to 900 KB, and saved below
    if record.get("new_snapshot"):
        snapshot = dict(record["new_snapshot"])
        snapshot["updated_at"] = now
        batch.set(db.collection(CONTENT_TEXTS).document(scheme_id), snapshot)
    batch.commit()
    return outcome, detail


def apply_entry(
    db, ref, entry: Dict[str, Any], values: Dict[str, Any], reviewer: str, now: datetime
) -> Tuple[str, Optional[str]]:
    """Save the decision on a submission."""
    if entry.get("Status") in ("approved", "rejected"):
        return "already_applied", f"already {entry['Status']}"
    if values.get("Status") == STATUS_REJECTED:
        reject_entry(db, ref.id, reviewer)
        return "rejected", None
    kind, scheme_id = entry_kind(entry), target_id(entry)
    if kind == RETIRE:
        try:
            retire_entry(db, ref.id, reviewer)
        except ValueError as e:
            raise CannotSave(f"{e}.") from e
        return "approved", None
    scheme = (db.collection(SCHEMES).document(scheme_id).get().to_dict() or {}) if scheme_id else {}
    if kind == EDIT and (not scheme or scheme.get("status") == RETIRED_STATUS):
        raise CannotSave("This scheme is no longer on SchemesSG.")
    values = {**values, TITLE_COLUMN: edited_name(values, entry)}
    update = checked_update(ref, entry, values, scheme, scheme_centres(draft_scheme(entry, scheme)))
    empty = {field: [] if field in LIST_FIELDS else "" for field in field_snapshot({}) if field != "centres"}
    reviewed = {**empty, **{f: v for f, v in field_snapshot(scheme).items() if f in empty and v is not None}, **update}
    if not (reviewed["scheme"] and reviewed["link"]):
        raise SendBack("A new scheme needs a name and a link.")
    reviewed.pop("description", None)  # a copy of llm_description, which approve_entry makes
    for field, form_name in (("scheme", "scheme_name"), ("link", "scheme_url"), ("image", "image_url")):
        reviewed[form_name] = reviewed.pop(field)
    pushed = draft_scheme(entry, {}) if kind == NEW else entry.get("pushed_values")
    shown = {"pushed_values": pushed, "suggestions": draft_changes(entry, pushed) if kind == EDIT and pushed else []}
    edits = reviewer_edits(values, scheme, shown, now)
    if edits == (scheme.get("reviewer_edits") or {}):
        edits = None
    approve_entry(db, ref.id, entry, reviewed, reviewer, changed=update.keys(), reviewer_edits=edits)
    return "approved", None


def reviewer_of(page: dict, emails: Dict[str, str]) -> str:
    """Who decided a row, as the review leaderboard counts them: an email, or a Notion user ID when Notion gives none. The
    person in Reviewer, or else whoever edited the row last."""
    named = (page.get("properties", {}).get("Reviewer") or {}).get("people") or []
    # The board's rule that fills in Reviewer also runs when this job edits a row
    people = [person for person in named if person.get("type") != "bot"] or [page.get("last_edited_by") or {}]
    user_id = people[0].get("id", "")
    return emails.get(user_id, user_id)


def sweep_decided(
    db=None,
    notion: Optional[NotionClient] = None,
    cfg: Optional[Dict[str, str]] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Apply every Approved/Rejected row to Firestore, then trash the row."""
    cfg = cfg or notion_config()
    if not cfg:
        logger.info("Notion review sweep skipped: NOTION_* not set")
        return {"skipped": "notion not configured"}
    db = db or get_firestore_client()
    notion = notion or NotionClient(cfg["token"])
    now = now or datetime.now(timezone.utc)
    counts = {"approved": 0, "rejected": 0, "skipped": 0, "already_applied": 0, "failed": 0}

    decided = {"or": [{"property": "Status", "select": {"equals": s}} for s in (STATUS_APPROVED, STATUS_REJECTED)]}
    pages = notion.query_all(cfg["data_source"], filter=decided)
    try:
        emails = notion.emails_by_user() if pages else {}
    except Exception as e:  # the leaderboard misses these reviews, but they are saved
        logger.error(f"Notion gave no reviewer emails: {e}")
        emails = {}
    for page in pages:
        values = decode_row(page, LINKED_COLUMNS)
        reviewer = reviewer_of(page, emails)
        try:
            outcome, detail = apply_row(db, values, reviewer, now)
            notion.trash_page(page["id"])
            counts[outcome] += 1
            logger.info(f"Notion review {values.get('Scheme ID')}: {outcome}{f' ({detail})' if detail else ''}")
        except SendBack as e:
            logger.warning(f"Notion review {values.get('Scheme ID')} sent back to Pending: {e}")
            counts["failed"] += 1
            try:
                # Status first: if it fails, the next run sends the row back again, without a second box
                notion.update_page(page["id"], encode_properties({"Status": STATUS_WAITING}, COLUMN_TYPES))
                text = rich_text(f"Not saved. {e}{e.again}")
                notion.add_first(page["id"], [_box("⛔", "red", text)])
                if e.seen:
                    e.seen()
            except Exception as error:
                logger.error(f"Notion review could not send back row {page.get('id')}: {error}")
        except Exception as e:
            logger.error(f"Notion review sweep failed for row {page.get('id')}: {e}")
            counts["failed"] += 1

    logger.info(f"Notion review sweep: {counts}")
    return counts


def push_pending(
    db=None,
    notion: Optional[NotionClient] = None,
    cfg: Optional[Dict[str, str]] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Find the contentChecks records and submissions that wait for a review and have no row yet, and push them."""
    cfg = cfg or notion_config()
    if not cfg:
        logger.info("Notion review push skipped: NOTION_* not set")
        return {"skipped": "notion not configured"}
    db = db or get_firestore_client()
    now = now or datetime.now(timezone.utc)

    def waiting(collection: str, field: str) -> List[str]:
        return [
            doc.id
            # Firestore matches case-sensitively, and both are saved as "pending" in lowercase.
            for doc in db.collection(collection).where(field, "==", PENDING).stream()
            if not (doc.to_dict() or {}).get("notion_page_id")
        ]

    check_ids, entry_ids = waiting(CHECKS, "status"), waiting(ENTRIES, "review_status")
    if not check_ids and not entry_ids:
        return {"created": 0, "updated": 0, "skipped_decided": 0, "failed": 0}

    logger.info(f"Pushing {len(check_ids)} checks and {len(entry_ids)} submissions to Notion...")
    return push_flagged(check_ids, db=db, notion=notion, cfg=cfg, now=now, entry_ids=entry_ids)


@scheduler_fn.on_schedule(
    schedule="0 * * * *",  # every hour, on the hour
    region="asia-southeast1",
    memory=options.MemoryOption.MB_512,
    timeout_sec=300,
    max_instances=1,
    retry_count=0,  # the next run is an hour away
    # Deployed: from Secret Manager, so keep these out of FUNCTIONS_ENV_VARS*.
    # Emulator: from functions/.env, after it logs that it can't read Secret Manager.
    # OneMap finds the planning area of a new address.
    secrets=[
        *RUNTIME_SECRETS,
        "NOTION_API_TOKEN",
        "NOTION_CONTENT_CHECK_DATA_SOURCE_ID",
        "ONEMAP_EMAIL_PASSWORD",
    ],
)
def scheduled_notion_content_review(event: scheduler_fn.ScheduledEvent) -> None:
    """Put what waits for a review on the Notion board, then apply volunteer verdicts from the Notion review queue."""
    logger.info(f"Notion content review sweep triggered at {event.schedule_time}")
    sweep_decided()  # first, so that a long push can't keep approvals waiting
    push_pending()
