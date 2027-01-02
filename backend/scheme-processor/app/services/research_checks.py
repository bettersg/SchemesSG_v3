"""The checks that every draft must pass. Hooks run them (research_hooks.py), so the model can't skip one.

They mirror the checks in the maintainers' submit script: a draft that breaks a rule goes back to the agent.
"""

import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional
from urllib.parse import urlsplit

from app.clients.centres import Centre, left_out
from app.clients.onemap import PlanningAreaService
from app.services import web_reader
from app.services.citations import MOST_PER_LINE, strip
from app.services.extraction import is_generic_email
from app.services.fact_check import (
    ASK,
    BLAME,
    PROVEN_FIELDS,
    Evidence,
    about_scheme,
    check_lines,
    claims,
    evidence_for,
    find_quote,
    line_key,
    missing_proof,
    name_provider,
    plain,
    repair_quotes,
    replace_line,
    sentences,
    statement,
    unknown_amounts,
    usable_correction,
    today,
)
from app.services.research_draft import (
    NOT_ON_ONEMAP,
    CLOSED,
    FORM_CHARS,
    LINK,
    SAYS_CLOSED,
    SAYS_PAUSED,
    SENTENCE_END,
    Research,
    SchemeDraft,
    address_key,
    bad_links,
    checked_sentences,
    is_address,
    is_test_site,
    local_format,
    most_steps_words,
    on_page,
    other_emails,
    pause_kind,
    paused,
    quoted_elsewhere,
    round_closed,
    same_page,
    same_site,
    stale,
    steps_after_closing,
    undated,
    unknown_contacts,
    unread_notices,
)
from loguru import logger


PLAIN_ADDRESS = re.compile(r"https?://\S+|\b(?:[\w-]+\.)+(?:sg|com|org|net)\b(?:/\S*)?", re.IGNORECASE)
CLOSING_DATE = re.compile(
    r"\b(?:deadline|clos(?:e|es|ed|ing)|submit[^.\n]{0,40} (?:by|before)|appl(?:y|ications?)[^.\n]{0,40} (?:by|before|until))\b"
    r"[^.\n]{0,50}?\b(\d{1,2}) ((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*),? (20\d\d)\b",
    re.IGNORECASE,
)
MAX_CENTRES = 20
DATES_PAGE = re.compile(r"timeline|intake|(?:key|important|closing|admission)[^/]*dates", re.IGNORECASE)
CONTACT_PATTERN = re.compile(r"[3689]\d{3} \d{4}|1[89]00 \d{3} \d{4}")


def _split(value: str) -> List[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _plain_link(match: re.Match) -> str:
    return "](" + match[1].replace("(", "%28").replace(")", "%29") + ")"


def tidy(draft: SchemeDraft) -> SchemeDraft:
    """Even spacing, plain links, and advice to ask that names the provider. Citations are added at the end, by code."""
    spaced = {name: re.sub(r"[ \t\u00a0]+", " ", strip(getattr(draft, name))) for name in ("description", *PROVEN_FIELDS)}
    # Markdown also allows (<address>), which the link checks and Slack don't read
    spaced = {name: re.sub(r"\]\(<([^>\s]+)>\)", _plain_link, text) for name, text in spaced.items()}
    # An address with brackets in it, such as form-(EN).docx, would be cut at the first closing one
    brackets = r"\]\((https?://[^()\s]*(?:\([^()\s]*\)[^()\s]*)+)\)"
    spaced = {name: re.sub(brackets, _plain_link, text) for name, text in spaced.items()}
    named = {name: name_provider(spaced[name], draft.agency, draft.scheme) for name in PROVEN_FIELDS}
    evidence = [item.model_copy(update={"line": strip(item.line)}) for item in draft.evidence]
    if draft.paused_notice.strip():
        spaced["summary"] = undated(draft.summary)
        spaced["description"] = undated(spaced["description"])
        named["how_to_apply"] = undated(named["how_to_apply"])
        evidence = [item.model_copy(update={"line": undated(item.line)}) for item in evidence]
    link = draft.link if is_address(draft.link) else ""
    phone = ", ".join(local_format(part) for part in _split(draft.phone))
    return draft.model_copy(update={**spaced, **named, "link": link, "phone": phone, "evidence": evidence})


def _link_problems(text: str, run: Research) -> List[str]:
    problems = [f"{url} {reason}" for url, reason in bad_links(text, run).items()]
    rest = re.sub(r"[\w.+-]+@[\w.-]+", "", LINK.sub("", text))
    if plain_address := PLAIN_ADDRESS.search(rest):
        problems.append(f"{plain_address.group()} can't be clicked; write it as [name of the page](full address)")
    if re.search(r"\[(?:click )?(?:here|link|this link)\]\(", text, re.IGNORECASE):
        problems.append("name the page in the link text, not here")
    return problems


def pause_problem(draft: SchemeDraft, run: Research) -> str:
    """A reader must learn at once that a scheme is paused, and must not be told how to join it."""
    if not draft.paused_notice.strip():
        return ""
    if not paused(run):
        return "paused_notice is not on any page you opened; copy the words exactly, or clear it if the scheme runs"
    first = {name: SENTENCE_END.split(getattr(draft, name).strip())[0] for name in ("description", "summary", "how_to_apply")}
    kind = pause_kind(draft.paused_notice)
    silent = [
        name for name, sentence in first.items() if not SAYS_PAUSED.search(sentence) or (kind and not kind & pause_kind(sentence))
    ]
    if silent:
        return (
            f"{', '.join(silent)} must say in the first sentence that the scheme is paused, in the words of the notice "
            f'("{draft.paused_notice.strip()}"), not another word for it'
        )
    if re.search(r"^\s*\d+\.\s", draft.how_to_apply, re.MULTILINE):
        return "take out the steps to join. Say who to ask, and what other help the provider names"
    return ""


def _address_problem(address: str, run: Research) -> str:
    if not (postal := re.search(r"(?<!\d)\d{6}(?!\d)", address)):
        return "needs a 6-digit postal code"
    if postal.group() in run.text or any(postal.group() in str(s.get("address")) for s in run.listed.values()):
        return ""
    return f"postal code {postal.group()} is not on any page you opened"


def _area(address: str, run: Research) -> Optional[str]:
    if address not in run.areas:
        run.areas[address] = PlanningAreaService().get_planning_area(address)
    return run.areas[address]


def _other_centres(draft: SchemeDraft, run: Research) -> tuple:
    """The centres after the first whose address is on a page, without contacts that aren't, and what is wrong with the rest."""
    centres, wrong = [], []
    if len(draft.more_centres) > MAX_CENTRES:
        wrong.append(f"give at most {MAX_CENTRES}; for more, give the main office and link to the provider's own list in how_to_apply")
    for centre in draft.more_centres[:MAX_CENTRES]:
        if problem := _address_problem(centre.address, run):
            wrong.append(f"{centre.address}: {problem}")
            continue
        phones = [local_format(phone) for phone in _split(centre.phone)]
        known = [phone for phone in phones if CONTACT_PATTERN.fullmatch(phone) and on_page(phone, run.text)]
        emails = [email for email in _split(centre.email) if email.lower() in run.text.lower() and not is_generic_email(email)]
        lost = [each for each in (*phones, *_split(centre.email)) if each not in (*known, *emails)]
        wrong += [f"{each} is not on any page you opened, or is not written like 6251 4331" for each in lost]
        if not (area := _area(centre.address, run)):
            wrong.append(f"{centre.address}: {NOT_ON_ONEMAP}")
        centres.append(Centre(centre.address, ", ".join(known), ", ".join(emails), area or ""))
    return centres, "; ".join(wrong)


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
    most = most_steps_words(draft.how_to_apply)
    if (words := len(LINK.sub(r"\1", draft.how_to_apply).split())) > most:
        problems["how_to_apply"] = f"is {words} words; aim for 80, and never over {most}. Leave out what the form explains"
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

    phones = _split(draft.phone)
    for phone in phones:
        if not CONTACT_PATTERN.fullmatch(phone):
            problems["phone"] = f"{phone} is not written like 6251 4331 or 1800 222 0000"
        elif not on_page(phone, run.text):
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
        if unknown := unknown_contacts(getattr(draft, name), run):
            problems.setdefault(name, f"{', '.join(unknown)} is not on any page you opened")
    if amounts := unknown_amounts(f"{draft.summary}\n{draft.description}", run.pages):
        problems.setdefault("description", f"{', '.join(amounts)} is not on any page you opened")

    if draft.link and not any(same_page(draft.link, url) for url in run.pages):
        problems["link"] = "open this page first, to check that it works"
    elif is_test_site(draft.link):
        problems["link"] = "this is a test copy of the provider's site; give the closest page of the live site, and say so in notes"
    if draft.image and draft.image not in run.known_images and (reason := web_reader.image_problem(draft.image)):
        problems["image"] = f"can't be used: {reason}"
    run.planning_area = None
    run.centres, wrong = _other_centres(draft, run)
    if wrong:
        problems["other centres"] = wrong
    if not draft.address:
        problems["address"] = (
            "is empty, so the scheme gets no planning area. Find the organisation's own office: look at its contact page, "
            "footer and annual report, then search the web"
        )
    elif unproven := _address_problem(draft.address, run):
        problems["address"] = unproven
    elif not (area := _area(draft.address, run)):
        problems["address"] = NOT_ON_ONEMAP
    else:
        run.planning_area = area
    if problem := pause_problem(draft, run):
        problems["paused"] = problem
    if draft.concern == "duplicate" and (draft.duplicate_of not in run.listed or draft.duplicate_of == run.target_id):
        problems["duplicate_of"] = "is not the id of another listed scheme; use find_listed_schemes"
    return problems


def _checked_lines(run: Research) -> tuple:
    described = checked_sentences(run.draft)
    return [line for name in PROVEN_FIELDS for line in claims(getattr(run.draft, name))] + described, described


def check_quotes(run: Research) -> None:
    """Every line of eligibility and how_to_apply needs a real quote from a page about this exact scheme. So does a sentence of
    the description with an amount, or with a citation."""
    draft = run.draft
    draft.evidence = repair_quotes(draft.evidence, run.pages)
    lines, described = _checked_lines(run)
    run.unproven = missing_proof(
        lines, draft.evidence, run.pages, run.proven, [draft.scheme, run.name], draft.link, described
    )
    run.unproven.update({line: "blames the provider; say who to ask instead" for line in lines if BLAME.search(line)})


def _pause_claim(run: Research) -> Optional[Evidence]:
    """The pause as a line of its own to check. It decides the warning on the card, so it can't depend on how the rest of the text
    is written. The second reader sees its page on every try, so that it knows which steps no longer fit."""
    if not (pause := paused(run)):
        return None
    page = plain(run.pages[pause["url"]])
    found = find_quote(page, pause["notice"], least=2)  # quoted with the words around it, which say what is paused
    line = f"{run.draft.scheme} is not running now, or takes no new people for now."
    return Evidence(line=line, quote=page[max(0, found.start() - 120) : found.end() + 60], url=pause["url"], scope="scheme")


async def _compare(run: Research, lines: List[str]) -> tuple:
    """Check lines against the pages. A partly right line is replaced by the checker's wording once that passes too."""
    draft = run.draft
    listing = f"{draft.description}\n\n{draft.eligibility}\n\n{draft.how_to_apply}"
    pause = _pause_claim(run)
    entries = [*draft.evidence, pause] if pause else draft.evidence
    counted = about_scheme(entries, run.pages, [draft.scheme, run.name], draft.link)
    own_page = next((url for url in run.pages if same_page(url, draft.link)), "")
    failed, left_out, differ = await check_lines(
        run.checker,
        draft.scheme,
        listing,
        [*lines, pause.line] if pause else lines,
        counted,
        run.pages,
        unquoted_from=draft.link if run.first_try else "",
        was_missing=run.left_out,
        own_page=own_page,
    )
    if pause:
        verdict = failed.pop(pause.line, None)
        differ.pop(pause.line, None)
        if not verdict:
            run.pause_agrees = True
        elif verdict.line and verdict.verdict == "unsupported":  # line 0: the reader left it out, so it stays open
            run.pause_agrees = False
            run.problems["paused"] = f"the notice may be about something else: {verdict.reason} If so, clear paused_notice"
    run.proven |= {line_key(line) for line in lines if line not in failed}

    better = {line: usable_correction(line, check, counted, run.pages) for line, check in failed.items()}
    better = {line: text for line, text in better.items() if text}
    evidence = [
        item.model_copy(update={"line": text})
        for line, text in better.items()
        for item in evidence_for(line, counted)
    ]
    wrong, _, differ_too = await check_lines(
        run.checker, draft.scheme, listing, list(better.values()), evidence, run.pages, own_page=own_page
    )
    run.disagree.update({line_key(line): text for line, text in {**differ, **differ_too}.items()})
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


async def second_read(run: Research) -> None:
    """A second model call that sees only the lines and the pages compares each line with what the page says."""
    draft, run.double_checked, run.pause_agrees = run.draft, False, None
    if paused(run):  # steps that passed when the scheme seemed to run may not fit a paused one
        run.proven -= {line_key(line) for line in claims(draft.how_to_apply)}
    lines = [line for line in _checked_lines(run)[0] if line not in run.unproven and line_key(line) not in run.proven]
    try:
        failed, left_out = await _compare(run, lines)
        run.unproven.update({line: check.reason for line, check in failed.items()})
        run.left_out = left_out
        run.double_checked = True
    except Exception as e:
        logger.warning(f"Second check of eligibility and how_to_apply failed: {e}")
    run.closing_removed |= any(CLOSED.search(line) for line in run.unproven)
    for name in (*PROVEN_FIELDS, "description"):
        wrong = [f'"{line}" {reason}' for line, reason in run.unproven.items() if line in getattr(draft, name)]
        if wrong:
            run.problems.setdefault(name, "; ".join(wrong))
    bad = bad_links(draft.how_to_apply, run)
    passed = [line for line in draft.how_to_apply.splitlines() if line_key(statement(line)) in run.proven]
    run.step_links.update({label: url for label, url in LINK.findall("\n".join(passed)) if url not in bad})


def _unopened_pdfs(run: Research) -> str:
    """The submitted page's PDFs, when none was opened. They often hold what the page leaves out."""
    if run.submitted_pdfs and not any(web_reader.PAGE_MARK.search(page.text) for page in run.opened.values()):
        return (
            f"open the ones on the submitted page that may be about this scheme: {', '.join(run.submitted_pdfs[:5])}. "
            "If none is, change nothing"
        )
    return ""


def _unlinked_form(run: Research) -> str:
    """Links for a form or portal that the steps name without one. On the first try, also those that the pages behind the
    steps link to and the steps leave out."""
    steps = run.draft.how_to_apply
    linked = " ".join(f"{label} {url}" for label, url in LINK.findall(steps)).lower()
    named = [word for word in ("form", "portal", "bright") if re.search(rf"\b{word}s?\b", LINK.sub("", steps), re.I) and word not in linked]
    if not named and not run.first_try:
        return ""
    wanted = re.compile("|".join(named) if named else r"\bforms?\b|portal|bright", re.IGNORECASE)
    quotes = [item.quote for line in claims(steps) for item in evidence_for(line, run.draft.evidence)]
    found = {}
    for page in dict.fromkeys(run.pages.values()):
        if named or any(find_quote(plain(page), quote) for quote in quotes):
            for label, url in LINK.findall(page):
                words = re.sub(r"platform|information|perform", "", f"{label} {url}", flags=re.IGNORECASE)
                if wanted.search(words) and url.lower() not in linked:
                    found.setdefault(address_key(url), f"[{label[:50]}]({url})")
    if not found:
        return ""
    return (
        f"pages you opened link {', '.join(list(found.values())[:8])}. Link each one that a step uses, where the step names it. "
        "If none is for this scheme, change nothing"
    )


def closed_dates(run: Research) -> str:
    """Closing dates that have passed, and pages with dates that were not opened, when the draft reads as if people can
    apply now."""
    steps = run.draft.how_to_apply
    if SAYS_CLOSED.search(steps):
        return ""
    checked, passed = today(), []
    for url, page in run.pages.items():
        names = [match.start() for match in re.finditer(re.escape(run.draft.scheme), page, re.IGNORECASE)]
        if not (names or same_site(url, run.draft.link)):
            continue
        for match in CLOSING_DATE.finditer(page):
            try:
                day = datetime.strptime(f"{match[1]} {match[2][:3].title()} {match[3]}", "%d %b %Y").date()
            except ValueError:  # such as 31 February
                continue
            near = same_site(url, run.draft.link) or any(abs(match.start() - at) < 1000 for at in names)
            if near and timedelta(0) < checked - day < timedelta(days=400) and f"{match[1]} {match[2]} {match[3]}" not in steps:
                passed.append(f'"{" ".join(match.group().split())}" ({url})')
    if passed:
        return (
            f"these dates have passed: {'; '.join(dict.fromkeys(passed[:3]))}. If one is for this scheme, say when applications "
            "closed and where to look for the next round. If not, change nothing"
        )
    links = [url for url in sorted(run.links) if DATES_PAGE.search(urlsplit(url).path) and url not in run.pages]
    return f"open the page with the dates, to see if people can apply now: {', '.join(links[:3])}" if links else ""


def _steps(text: str) -> List[set]:
    """Comparable steps: without links and numbers, and without short general lines."""
    lines = [re.findall(r"[a-z]+", LINK.sub(r"\1", line).lower()) for line in text.splitlines()]
    return [set(words) for words in lines if len(words) >= 7 and not words[0].startswith("enquir")]


def shared_steps(run: Research) -> str:
    """Other listings with the same steps or application form: often one general process pasted onto a scheme it isn't for."""
    mine, text = _steps(run.draft.how_to_apply), run.draft.how_to_apply
    forms = {address_key(url) for _, url in LINK.findall(text) if re.search(r"form|apply|enrol|regist", url, re.IGNORECASE)}
    found = []
    for scheme_id, scheme in run.listed.items():
        theirs = strip(scheme.get("how_to_apply"))
        if scheme_id in (run.target_id, run.draft.duplicate_of) or not theirs:
            continue
        same = sum(any(len(a & b) >= 0.75 * len(a | b) for b in _steps(theirs)) for a in mine)
        if same >= 2 or forms & {address_key(url) for _, url in LINK.findall(theirs)}:
            found.append(str(scheme.get("scheme") or scheme_id).strip())
    return ", ".join(found[:3])


def dropped_rules(run: Research) -> List[str]:
    """Rules and steps of the live listing that nothing in the draft resembles."""

    def words(line: str) -> set:
        return set(re.findall(r"[a-z0-9]{3,}", LINK.sub(r"\1", line).lower()))

    dropped = []
    for name in PROVEN_FIELDS:
        mine = [words(line) for line in claims(getattr(run.draft, name))]
        for line in claims(strip(str(run.live.get(name) or ""))):
            theirs = words(line)
            if theirs and not any(len(theirs & each) >= 0.5 * min(len(theirs), len(each)) for each in mine if each):
                dropped.append(line)
    return dropped


def _unused_proof(run: Research) -> List[str]:
    """Lines in evidence from other pages that are no sentence, rule or step of the draft, such as two sentences in one."""
    draft = run.draft
    used = {line_key(statement(each)) for name in ("summary", "description") for each in sentences(getattr(draft, name))}
    rules = [line for name in PROVEN_FIELDS for line in claims(getattr(draft, name))]
    spare = [
        item
        for item in draft.evidence
        if item.scope not in ("contact", "safety") and not same_page(item.url, draft.link) and line_key(statement(item.line)) not in used
    ]
    return [f'"{item.line[:200]}"' for item in spare if not any(item in evidence_for(line, [item]) for line in rules)]


def reminders(run: Research) -> Dict[str, str]:
    """Things worth one more look. They are asked once (a form link twice), and never block a draft for good."""
    advice, runs = {}, not run.draft.paused_notice.strip()
    if run.first_try:
        if found := unread_notices(run):
            advice["running"] = (
                f"pages you opened have a notice: {found}. If one is about this scheme, it is paused, even if another page still "
                "lists it: fill in paused_notice and paused_url, and follow references/closed-or-ended.md. If it is about "
                "something else on that page, one centre of several, or one group of applicants such as non-citizens, change nothing"
            )
        for name in PROVEN_FIELDS if runs else ():
            if ASK.search(getattr(run.draft, name)):
                advice[name] = (
                    "look once more: open pages on referral, admission, services, FAQ and forms, and any page linked as apply, "
                    "join or contact. Keep each rule and step that they give for this scheme or one of its services. Use this "
                    "text only for what none of them says"
                )
        if run.left_out:  # asked once; after that the reviewer is told instead
            advice["left out"] = "; ".join(run.left_out)
        advice["dates"] = closed_dates(run) if runs else ""
        if phrases := stale(run.draft, will_be_dated=bool(paused(run))):
            advice["stale"] = (
                f'"{", ".join(phrases)}" will be wrong when someone reads it later. Give full dates with the year instead. If there '
                f'is no date to give, start the sentence with "As of {today():%B %Y},"'
            )
        if steps_after_closing(run.draft):
            advice["closed round"] = (
                "the draft says that a round has closed, gives no next dates and still has numbered steps. If nobody can apply now, "
                "follow references/closed-or-ended.md. If some people can, or the next dates are there, change nothing"
            )
        if others := other_emails(run):
            advice["contacts"] = (
                f"{others}. The email field and the Enquiries line are for {run.draft.agency} only. Put another "
                "organisation's contact in the step that needs it, with that organisation's name. If it is "
                f"{run.draft.agency}'s, change nothing"
            )
        missing = left_out([Centre(run.draft.address), *run.centres], run.live_centres)
        if missing and run.draft.address and not run.draft.centres_left_out:
            advice["centres"] = (
                f"the live listing also has {'; '.join(each.address or each.area for each in missing)}. Add each one that still runs "
                "this scheme to more_centres. For the others, say why in centres_left_out"
            )
        if (dropped := dropped_rules(run)) and runs and not round_closed(run.draft):
            listed = "; ".join(f'"{line[:200]}"' for line in dropped[:8])
            advice["live rules"] = (
                f"the live listing also says: {listed}. Someone approved these. Put back each one that a page still supports, with its "
                "proof, and open the page it came from if you haven't. If one is wrong now, or the draft covers it in other words, "
                "leave it out and say so in notes"
            )
        advice["documents"] = _unopened_pdfs(run)
        others, quoted = [url for url in run.opened if not same_page(url, run.draft.link)], quoted_elsewhere(run.draft)
        crowded = [f'"{sentence}" ({len(urls)} pages)' for sentence, urls in quoted.items() if len(urls) > MOST_PER_LINE]
        if crowded:
            advice["description sources"] = (
                f"these sentences join facts from many pages: {'; '.join(crowded)}. Give each fact its own bullet or sentence, with "
                "its own entry in evidence, so that readers can see which source is for what"
            )
        if others and not quoted:
            advice["description sources"] = (
                f"no sentence of the description has an entry in evidence from a page other than {run.draft.link}. Add one for each "
                "sentence with a fact from another page that you opened, such as a page of one service, a PDF or a news story, so that "
                "readers can open its source. If every fact is on that page, change nothing"
            )
        if unused := _unused_proof(run):
            advice["unused proof"] = (
                f"these lines in evidence match no line of your text, so readers get no source for them: {'; '.join(unused[:6])}. Give "
                "each sentence its own entry, with the line exactly as your text has it. If the text no longer says it, change nothing"
            )
        if run.shared_steps:
            advice["shared steps"] = (
                f"{run.shared_steps} has the same steps or form. Check that each step is for this scheme's age group and "
                "service, and that the form covers it. If so, change nothing"
            )
    if run.rejections < 2 and runs and not round_closed(run.draft):  # the form of a closed round must stay out
        advice["form link"] = _unlinked_form(run)
    return {name: text for name, text in advice.items() if text}
