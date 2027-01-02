"""Turns the last draft of a run into the values that the pipeline saves and the reviewer sees."""

import re
from typing import Any, Collection, Dict, List, Optional, Tuple

from app.clients.centres import Centre, left_out, same_place, to_fields
from app.services import web_reader
from app.services.citations import CITED_FIELDS, cite, strip
from app.services.fact_check import (
    ASK,
    ASK_TEXT,
    PROVEN_FIELDS,
    SENTENCE_BREAK,
    claims,
    find_quote,
    keep_proven,
    line_key,
    plain,
    sentences,
)
from app.services.research_checks import dropped_rules
from app.services.research_draft import (
    NOT_ON_ONEMAP,
    LINK,
    SAYS_CLOSED,
    SAYS_PAUSED,
    SENTENCE_END,
    Research,
    bad_links,
    checked_sentences,
    dated,
    is_test_site,
    local_format,
    most_steps_words,
    other_emails,
    paused,
    round_closed,
    same_page,
    stale,
    steps_after_closing,
    unknown_contacts,
    unread_notices,
)


CLOSING_REMOVED = "a line that says applications closed or the scheme ended was removed"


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


def _without(text: str, failed: Collection[str]) -> Tuple[str, List[str]]:
    """The description without the sentences that failed, and the sentences that went with them: "These examples show..." means
    nothing without the one before it."""
    kept, followed = [], []
    for line in text.splitlines():
        words = re.sub(r"^\s*(?:-|\d+\.)\s+", "", line).strip()
        parts, gone = [], False
        for part in SENTENCE_BREAK.split(words):
            if part.strip() in failed:
                gone = True
            elif gone and re.match(r"(?:These|Such)\b", part):
                followed.append(part.strip())
            else:
                parts.append(part)
                gone = False
        if parts or not words:
            kept.append(line[: line.find(words)] + " ".join(parts) if words else line)
    return "\n".join(kept), followed


def result(run: Research) -> Optional[Dict[str, Any]]:
    """The last draft as pipeline values. A contact, link, logo or address that failed its check is left out."""
    draft = run.draft
    if draft is None:
        return None
    unusable = {name for name in ("phone", "email", "image", "address", "link", "duplicate_of") if name in run.problems}
    if run.problems.get("address") == NOT_ON_ONEMAP:  # a page gives it, so only its area is missing
        unusable.remove("address")
    value = {name: "" if name in unusable else text.strip() for name, text in draft.model_dump(exclude={"evidence", "more_centres"}).items()}
    sources = {}
    provider = value["agency"] if 2 <= len(value["agency"]) <= 90 else "the provider"
    notice = value["paused_notice"]
    pause = paused(run) if run.pause_agrees is not False else None  # False: the notice is about something else
    if pause:
        pause["confirmed"] = bool(run.pause_agrees)
    value["description"], followed = _without(value["description"], {*checked_sentences(draft)} & {*run.unproven})
    value["description"] = re.sub(r"[ \t]+$", "", re.sub(r"\n{3,}", "\n\n", value["description"]), flags=re.MULTILINE).strip()
    for name in PROVEN_FIELDS:
        # An unknown contact can sit on the enquiries line, which has no quote of its own
        lines = value[name].splitlines()
        if name in run.problems:
            bad = unknown_contacts(value[name], run)
            lines = [line for line in lines if not any(contact in line.replace(" ", "") for contact in bad)]
            for url in bad_links(value[name], run):
                lines = [re.sub(rf"\[([^\]]+)\]\({re.escape(url)}\)", r"\1", line) for line in lines]
        ask = "Contact {} to ask when it restarts." if pause and name == "how_to_apply" else ASK_TEXT[name]
        value[name] = keep_proven("\n".join(lines), run.unproven, ask.format(provider))
        if name == "how_to_apply":
            value[name] = _relink(value[name], run.step_links)
        if name == "how_to_apply" and "nquir" not in value[name] and (contacts := value["phone"] or value["email"]):
            value[name] += f"\n\nEnquiries: {contacts}"
        sources[name] = _source(value[name], run)
    if pause:  # both start with it, even when the line that said so was removed
        opening = SENTENCE_END.split(value["description"])[0]
        if not SAYS_PAUSED.search(opening) or line_key(opening) in {line_key(line) for line in run.unproven}:
            opening = f"{provider} says: “{notice}”"
        for name in ("description", "how_to_apply"):
            if not SAYS_PAUSED.search(SENTENCE_END.split(value[name])[0]):
                value[name] = f"{opening}\n\n{value[name]}"
    value["how_to_apply"] = re.sub(r"\b1800(?:[\s-]?\d){7}\b", lambda found: local_format(found.group()), value["how_to_apply"])
    shown = {name: value[name] for name in ("summary", "description", *PROVEN_FIELDS)}
    if pause:
        shown |= {name: dated(shown[name]) for name in ("summary", "description", "how_to_apply")}
    cited, order, no_room = cite({name: shown[name] for name in CITED_FIELDS}, run, value["link"])
    notes = [value["notes"]] if value["notes"] else []
    if no_room:
        notes.append(f"No room to cite: {'; '.join(dict.fromkeys(source.name for source in no_room))}.")
    hidden = (
        *PROVEN_FIELDS, "documents", "form link", "left out", "shared steps", "dates", "contacts", "centres", "running", "stale", "closed round",
        "description sources", "live rules", "unused proof",
    )  # fmt: skip
    notes += [f"Check {name}: {problem}." for name, problem in run.problems.items() if name not in hidden]
    if (words := len(LINK.sub(r"\1", value["how_to_apply"]).split())) > most_steps_words(value["how_to_apply"]) + 10:  # a few come from our own edits
        notes.append(f"How to apply is long ({words} words); shorten it.")
    described = sentences(value["description"])
    removed = {line: f'Removed "{line}": {reason.rstrip(".")}.' for line, reason in run.unproven.items() if line not in described}
    notes += [*removed.values(), *(f'Removed "{line}": it is about a sentence that was removed.' for line in followed)]
    kept = [line for name in PROVEN_FIELDS for line in claims(value[name])]
    kept += [sentence for sentence in checked_sentences(draft) if sentence in described]
    kept = [line for line in kept if line_key(line) in run.disagree]
    disagree = [f'Pages disagree on "{line}": {run.disagree[line_key(line)].rstrip(".")}.' for line in kept]
    notes += disagree
    # What a page may say now and the draft can't settle: it needs a person, even when the draft changes nothing (content_check)
    live = [strip(str(run.live.get(name) or "")) for name in ("llm_description", *PROVEN_FIELDS)]
    listed = {line_key(each) for text in live for each in (*claims(text), *sentences(text))}
    unsettled = [*(note for line, note in removed.items() if line_key(line) not in listed), *disagree]
    if found := unread_notices(run):
        notes.append(f"The draft says that the scheme is running, but a page has a notice: {found}. Check that it is about something else.")
    if others := other_emails(run):
        notes.append(f"Check contacts: {others}.")
    if run.shared_steps:
        notes.append(f"Also used by {run.shared_steps}: check that each step is for this scheme.")
    if run.left_out:
        notes.append(f"Pages also say: {'; '.join(item.rstrip('.') for item in run.left_out)}.")
        unsettled.append(notes[-1])
    to_check = [
        f"{name.replace('_', ' ')} {'is only partly known' if claims(value[name]) else 'could not be confirmed'}"
        for name in PROVEN_FIELDS
        if ASK.search(value[name])
    ]
    mostly_removed = []
    for name in PROVEN_FIELDS:  # what is left can mislead, such as only the step for a lost label
        lost = [line for line in claims(getattr(draft, name)) if line in run.unproven]
        if 0 < len(claims(value[name])) <= len(lost):
            mostly_removed.append(name)
            to_check.append(f"half or more of {name.replace('_', ' ')} was removed because its proof failed; the notes list the lines")
    if notice and not pause:
        why = "the second check says otherwise" if run.pause_agrees is False else "no opened page has that notice"
        to_check.append(f'the text says that this scheme is paused ("{notice}"), but {why}')
    if run.closing_removed and not SAYS_CLOSED.search(f"{value['description']}\n{value['how_to_apply']}"):
        to_check.append(CLOSING_REMOVED)
        unsettled.append(CLOSING_REMOVED)
    final = draft.model_copy(update=shown)
    if phrases := stale(final):
        to_check.append(f'"{", ".join(phrases)}" will go out of date; give the dates, or say when it was checked')
    if steps_after_closing(final):
        to_check.append("the text says that applications are closed, but also gives steps to apply")
    if run.search_failed:
        to_check.append("web search was not available, so check that the scheme still runs")
    if copies := sorted({item.url for item in run.draft.evidence if is_test_site(item.url)}):
        to_check.append(f"some of the text comes from a test copy of the provider's site, so it may be old: {', '.join(copies)}")
    if (rules := dropped_rules(run)) and not pause and not round_closed(draft):
        to_check.append(f'the draft leaves out {len(rules)} of the lines that are live now, such as "{rules[0][:200]}"')
    if not run.double_checked:
        to_check.append("eligibility and how to apply were not double-checked")
    main = Centre(value["address"], value["phone"], value["email"], (run.planning_area if value["address"] else None) or "")
    centres = [*([main] if any(main) else []), *run.centres]
    # Never bring back an address that the draft leaves out on purpose, such as a shelter's
    private = not draft.address.strip() or value["notes"].startswith("SAFETY")
    missing = left_out(centres, run.live_centres)
    given = [Centre(address) for address in (draft.address, *(each.address for each in draft.more_centres)) if address]
    unnamed = left_out(given, run.live_centres)
    dropped = missing if private else unnamed if draft.centres_left_out else []
    if dropped:
        reason = draft.centres_left_out.strip().rstrip(".") or "the draft gives no address, or a public one instead"
        to_check.append(f"{len(dropped)} of the {len(run.live_centres)} live centres are left out: {reason}")
    if kept := [each for each in missing if each not in dropped]:  # also one that the draft gives and a check refused
        centres += kept
        names = "; ".join(each.address or each.area for each in kept)
        to_check.append(f"these centres come from the live listing and were not confirmed, so remove any that closed: {names}")
        unsettled.append(to_check[-1])
    areas = [next((one.area for one in run.live_centres if same_place(each, one)), "") for each in centres]
    centres = [each._replace(area=each.area or area) for each, area in zip(centres, areas)]
    contact = to_fields(centres, complete=len(run.live_centres) > 1)
    if not (value["address"] and run.planning_area):
        to_check.append("no confirmed address, so no planning area")
    return {
        "scheme_name": value["scheme"],
        "scheme_url": value["link"],
        "logo_url": value["image"] or None,
        "planning_area": contact.pop("planning_area"),
        "llm_fields": {
            **{k: v if isinstance(v, list) else v or None for k, v in contact.items()},  # [] says that no centre is missing
            "summary": shown["summary"] or None,
            **{k: cited[k] or None for k in PROVEN_FIELDS},
            **{k: value[k] or None for k in ("agency", "service_area", "search_booster")},
            "llm_description": cited["description"] or None,
        },
        "link_text": next((text for url, text in run.pages.items() if same_page(url, value["link"])), ""),
        "research": {
            "concern": draft.concern,
            "paused": pause,
            "duplicate_of": value["duplicate_of"] or None,
            "duplicate_name": (run.listed.get(value["duplicate_of"]) or {}).get("scheme"),
            "notes": " ".join(notes) or None,
            "to_check": to_check,
            "unsettled": unsettled,
            "mostly_removed": mostly_removed,
            "field_sources": sources,
            "citations": [{"number": number, "name": source.name, "url": source.url} for number, source in enumerate(order, 1)],
            "evidence": [item.model_dump() for item in draft.evidence],
            "sources": list(run.pages)[:20],
        },
    }
