"""Numbered links to the source of each rule, step and described fact quoted from any page but the listing's own.

    - No more than 32 weeks pregnant [1](https://charity.sg/facts.pdf#page=2 "Fact sheet for partners (2022), page 2")

Code adds them from the checked proof, so a number always opens a page that really says it. The model never writes them.
"""

import re
from dataclasses import dataclass, field
from typing import Dict, List, Tuple
from urllib.parse import quote, unquote, urlsplit

from app.services import web_reader
from app.services.fact_check import (
    PROVEN_FIELDS,
    SENTENCE_BREAK,
    about_scheme,
    claims,
    evidence_for,
    find_part,
    line_key,
    numbers_in,
    plain,
    quote_parts,
    statement,
)
from app.services.research_draft import (
    FORM_CHARS,
    LINK,
    Research,
    address_key,
    is_test_site,
    quoted_elsewhere,
    same_page,
    undated,
)


# With or without the address: the model sometimes writes a bare [1], or a ¹ after the sentence
CITATION = re.compile(r'\s*\[\d{1,2}\](?:\(https?://[^\s)]+(?:\s+"[^"]*")?\)|(?!\())|(?<=[.!?])\s*[⁰¹²³⁴⁵⁶⁷⁸⁹]+')
MOST_PER_LINE = 3  # in the description, more are asked about (research_checks.reminders), but never left out
CITED_FIELDS = ("description", *PROVEN_FIELDS)  # in the order of the scheme page, which the numbers follow


@dataclass(frozen=True)
class Source:
    url: str  # opens a PDF at the right page
    name: str = field(compare=False)  # one address keeps one number, whatever the model calls it


def strip(text: str) -> str:
    return CITATION.sub("", text or "")


def _name(given: str, url: str, page: str, title: str, number: int | None) -> str:
    """What the reader sees. The model's name counts only if any year in it is on the page or in its address."""
    years = set(re.findall(r"\b(?:19|20)\d\d\b", given))
    known = given.strip() and all(year in page or year in url for year in years)
    file = re.sub(r"[-_]+", " ", unquote(urlsplit(url).path.rstrip("/").split("/")[-1]).rsplit(".", 1)[0])
    name = given if known else title or file or urlsplit(url).netloc
    name = re.sub(r"[\s,(]*\bpage \d+\)?\s*$", "", name, flags=re.IGNORECASE)  # the printed number; ours opens the file
    name = re.sub(r'["\\\[\]<>|\s]+', " ", name).strip()[:110].strip()
    return f"{name}, page {number}" if number else name


def _safe(url: str) -> str:
    """The address without characters that would end a Markdown or Slack link early, or "" when its host is unusual or a test site."""
    if is_test_site(url) or not re.fullmatch(r"[A-Za-z0-9.-]+(?::\d+)?", urlsplit(url).netloc):
        return ""
    return quote(url.split("#")[0], safe="%/:=&?~+!$,;'@*")


def _supporting(line: str, evidence: list) -> list:
    """The proof of this line. A reworded line borrows proof by its words, so a rule with another number is left out. The "1." of
    a step is not such a number."""
    return [item for item in evidence_for(line, evidence) if numbers_in(plain(statement(item.line))) <= numbers_in(plain(line))]


def _sources(line: str, evidence: list, run: Research, link: str, most: int | None = MOST_PER_LINE) -> List[Source]:
    """Where a line comes from, other than the listing's own page."""
    found = {}
    # A joined quote can span two pages of a PDF. Every source comes before the second page of any.
    parts = [(at, item, part) for item in _supporting(line, evidence) for at, part in enumerate(quote_parts(item.quote))]
    for _, item, part in sorted(parts, key=lambda entry: entry[0]):
        if same_page(item.url, link) or item.scope in ("contact", "safety") or not _safe(item.url):
            continue
        page = plain(run.pages[item.url])
        number = web_reader.pdf_page(page, find_part(page, part).start())
        title = run.opened[item.url].title if item.url in run.opened else ""
        url = _safe(item.url) + (f"#page={number}" if number else "")
        found.setdefault(url, Source(url, _name(item.source_name, item.url, page, title, number)))
    return list(found.values())[:most]


def cite(fields: Dict[str, str], run: Research, link: str) -> Tuple[Dict[str, str], List[Source], List[Source]]:
    """The CITED_FIELDS with citations, the sources in order, and those that didn't fit in the Slack form. A rule or step has them
    at the end of its line. The description has them after a sentence, or after the last of several from the same sources."""
    evidence = about_scheme(run.draft.evidence, run.pages, [run.draft.scheme, run.name], link)
    order: List[Source] = []
    no_room: List[Source] = []
    cited = {}

    def key(sentence: str) -> str:
        return line_key(undated(statement(sentence)))  # a pause gets its month after the draft was checked

    described = set(map(key, quoted_elsewhere(run.draft)))
    for name in CITED_FIELDS:
        text = fields[name]
        room = FORM_CHARS - len(text)
        # In a rule or step, a named link to the source is enough. In the description, the number takes its place
        linked = {address_key(url) for _, url in LINK.findall(text)} if name != "description" else set()
        lines = []
        for line in text.splitlines():
            parts = SENTENCE_BREAK.split(line) if name == "description" else [line]
            found = [
                _sources(statement(part), evidence, run, link, None if name == "description" else MOST_PER_LINE)
                if claims(part) and (name != "description" or key(part) in described)
                else []
                for part in parts
            ]
            for at, sources in enumerate(found):
                if name == "description":
                    cited_pages = {address_key(source.url) for source in sources}
                    parts[at] = LINK.sub(lambda link: link[1] if address_key(link[2]) in cited_pages else link[0], parts[at])
                if sources == (found[at + 1] if at + 1 < len(found) else []):
                    continue
                for source in sources:
                    if address_key(source.url) in linked:
                        continue
                    number = order.index(source) + 1 if source in order else len(order) + 1
                    mark = f' [{number}]({source.url} "{source.name}")'
                    if len(mark) > room:
                        no_room.append(source)
                        continue
                    room -= len(mark)
                    parts[at] += mark
                    if source not in order:
                        order.append(source)
            lines.append(" ".join(parts))
        cited[name] = "\n".join(lines)
    return cited, order, no_room
