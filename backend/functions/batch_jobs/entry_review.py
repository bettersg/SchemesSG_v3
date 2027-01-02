"""
A submission (schemeEntries) in the form that the Notion review board shows: its draft, and what to check before approving.

The scheme-processor, or the trigger for a retirement, marks an entry with ``review_status: pending`` once it is ready. The
entry stays the record of the decision, so nothing is copied to ``contentChecks``.
"""

import re
from typing import Any, Dict, List, Optional

from new_scheme.centres import NO_AREA, Centre, is_complete, read_centres, same_place, to_fields, with_live


ENTRIES = "schemeEntries"
EDIT, NEW, RETIRE = "Edit", "New", "Retire"  # the board's Type column
KINDS = {"update": EDIT, "new": NEW, "retire": RETIRE}
DRAFT_FIELDS = (
    "llm_description", "summary", "eligibility", "how_to_apply", "who_is_it_for", "what_it_gives", "scheme_type", "agency",
    "service_area", "search_booster",
)  # fmt: skip
CONTACT_FIELDS = ("address", "phone", "email", "planning_area")
CONCERNS = {
    "duplicate": "Looks like a duplicate",
    "ended": "This scheme seems to have ended",
    "not_a_scheme": "Doesn't look like a scheme",
    "not_for_individuals": "For organisations, not individuals. Keep it if the text says who applies",
}


def entry_kind(entry: Dict[str, Any]) -> str:
    return KINDS[(entry.get("typeOfRequest") or "").lower()]


def target_id(entry: Dict[str, Any]) -> str:
    """The live scheme that an entry is about, or "" for a new one."""
    return "" if entry_kind(entry) == NEW else entry.get("targetSchemeId") or ""


def draft_scheme(entry: Dict[str, Any], live: Dict[str, Any]) -> Dict[str, Any]:
    """The draft with the field names of a scheme. An update keeps the live centres that the draft doesn't mention."""
    fields = entry.get("llm_fields") or {}
    centres = read_centres(fields, entry.get("planning_area"))
    if live and not is_complete(fields):
        centres = with_live(centres, read_centres(live, live.get("planning_area")))
    return {
        "scheme": entry.get("Scheme"),
        "link": entry.get("Link"),
        "image": entry.get("logo_url"),
        **{field: fields.get(field) for field in DRAFT_FIELDS},
        **to_fields(centres),
    }


def _plain(value: Any) -> List[str]:
    """Words and addresses only, so that a full stop or a line break is not a change."""
    return re.findall(r"\w+", (", ".join(sorted(value)) if isinstance(value, list) else str(value or "")).lower())


def draft_changes(entry: Dict[str, Any], live: Dict[str, Any]) -> List[Dict[str, Any]]:
    """What an update would change, as in a contentChecks record. A field that the draft leaves empty keeps its live value."""
    draft = draft_scheme(entry, live)
    research = entry.get("research") or {}
    sources = research.get("field_sources") or {}
    if live.get("image") and not research:
        draft.pop("image")  # the first logo on the page, which nobody compared with the one we have
    new, old = (read_centres(each, each.get("planning_area")) for each in (draft, live))
    if max(len(new), len(old)) > 1:
        contact = {field: draft.pop(field) for field in CONTACT_FIELDS}
        if sorted(each[:3] for each in new) != sorted(each[:3] for each in old):
            draft["centres"] = contact
    else:
        if draft["planning_area"] == NO_AREA:
            draft.pop("planning_area")
        if new and old and old[0].address and same_place(new[0], Centre(old[0].address)):
            draft.pop("address")  # the same place, written in another way
    shown = {**live, "llm_description": live.get("llm_description") or live.get("description")}
    return [
        {"field": field, "new_value": value, "quote": None, "page_url": sources.get(field) or entry.get("Link")}
        for field, value in draft.items()
        if value and _plain(value) != _plain(shown.get(field))
    ]


def entry_notes(
    entry: Dict[str, Any], live: Dict[str, Any], merge_target: Optional[Dict[str, Any]] = None
) -> List[str]:
    """What the reviewer should know: why it was sent, and what the research could not settle."""
    if entry_kind(entry) == RETIRE:
        other = merge_target or {}
        merged = f"{other.get('scheme')} ({other.get('link')})" if other else "none, so its page says that it is no longer listed"
        return [f"Reason: {entry.get('retiredReason')}", f"People who open its page are sent to: {merged}"]
    research, notes = entry.get("research") or {}, []
    if asked := str(entry.get("Changes") or "").strip():
        notes.append(f"The request says: {asked[:1000]}")
    if concern := CONCERNS.get(research.get("concern") or ""):
        other = research.get("duplicate_name")
        notes.append(f"{concern} of {other} ({research.get('duplicate_of')})" if other else concern)
    if pause := research.get("paused"):
        state = "is paused" if pause.get("confirmed") else "may be paused, but this was not double-checked"
        notes.append(f"This scheme {state}. The provider says: “{pause['notice']}” ({pause['url']}). Keep it: a pause isn't an ending")
    if other := entry.get("shared_link"):
        names = "; ".join([f"{other['scheme']} ({other['doc_id']})", *(other.get("others") or [])[:9]])
        same = "reject this" if entry_kind(entry) == NEW else "reject this, and ask to retire one of the two"
        notes.append(
            f"On schemes.sg with this link too: {names}. Different programmes on one page: approve as usual. "
            f"The same programme: {same}"
        )
    problem = str(entry.get("pipeline_error") or "").removeprefix("MANUAL_REVIEW_NEEDED: ")
    notes += research.get("to_check") or ([problem] if problem else [])
    notes += filter(None, [research.get("notes")])
    draft = draft_scheme(entry, live)
    if kept := [field for field in ("eligibility", "how_to_apply", "phone", "email") if live.get(field) and not draft[field]]:
        names = ", ".join(kept).replace("_", " ")
        notes.append(f"The draft has nothing for these, so the live text stays. Check that it is still right: {names}")
    for label, field, now in (("name", "submitted_name", "Scheme"), ("link", "submitted_link", "Link")):
        if research.get(field) and research[field] != entry.get(now):
            notes.append(f"The {label} that was sent in: {research[field]}")
    return notes
