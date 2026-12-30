"""Web reading and search for the research agent.

Read-only. The agent picks its own addresses, and page text can try to steer it, so every address
(and every redirect) must resolve to a public host before it is opened.
"""

import html
import io
import ipaddress
import os
import re
import socket
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlsplit

import requests
from app.services.extraction import extract_contacts
from bs4 import BeautifulSoup
from loguru import logger


USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 Chrome/131 Safari/537.36"
TIMEOUT_SECONDS = (5, 15)
MAX_REDIRECTS = 5
MAX_BYTES = 25_000_000  # booklets are often 5 to 20 MB
MAX_PDF_PAGES = 100
MIN_TEXT_CHARS = 200  # less than this is a block page or an empty shell that needs JavaScript
MAX_LINKS = 40
MAX_DOCUMENTS = 12
NOTICE = re.compile(  # that something on the page isn't running, or isn't taking new people
    r"until further notice|temporar\w+ (?:suspend|clos|unavail|ceas|halt|stop)\w*|on hiatus"
    r"|\b(?:is|are|been|currently|now) (?:suspended|cancelled|canceled|paused|on hold|fully (?:booked|subscribed))\b"
    r"|\b(?:put|placed|temporarily) on hold\b|\b(?:currently not|not currently) (?:available|running|offered|operating|open)\b"
    r"|\b(?:not|no longer|stopped) (?:currently )?(?:be )?(?:accept|tak)(?:ing|ed)? (?:any |on |in )*(?:new |more )?"
    r"(?:referral|application|case|client|patient|enquir|registration|student|admission|resident|member|participant)",
    re.IGNORECASE,
)
PAGE_MARK = re.compile(r"^\[Page (\d+)\]$", re.MULTILINE)  # start of each PDF page in Page.text
EXA_URL = "https://api.exa.ai"
FORM = re.compile(r"https://form\.gov\.sg/(?:#!/)?([0-9a-f]{24})")
NAME_CONTEXT_CHARS = 600
HIDDEN_MARK = "[In a drop-down, a collapsed section or page data]"


@dataclass
class Page:
    """One page as the agent sees it. `text` is the whole page, so contacts can be checked against it."""

    url: str
    title: str = ""
    text: str = ""
    logos: List[str] = field(default_factory=list)
    links: List[Tuple[str, str]] = field(default_factory=list)
    documents: List[Tuple[str, str]] = field(default_factory=list)  # booklets, forms and other files on the page
    headings: List[str] = field(default_factory=list)
    source: str = ""  # the raw HTML, searched for text that the page only shows after a click
    error: Optional[str] = None


def is_public_url(url: str) -> bool:
    """Whether the URL is http(s) and its host resolves only to public addresses.

    shortcut: the host is resolved again when the request is sent, so a hostile DNS server could answer
    differently. Pin the address if this service ever holds something a plain GET could reach.
    """
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return False
        found = socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP)
    except (ValueError, OSError):
        return False
    return bool(found) and all(ipaddress.ip_address(info[4][0]).is_global for info in found)


def fetch(url: str) -> Tuple[str, str, bytes]:
    """GET a public URL, checking each redirect. Returns (final url, content type, body). Raises ValueError."""
    for _ in range(MAX_REDIRECTS + 1):
        if not is_public_url(url):
            raise ValueError("not a public web address")
        with requests.get(
            url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_SECONDS, stream=True, allow_redirects=False
        ) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers["location"])
                continue
            if response.status_code != 200:
                raise ValueError(f"HTTP {response.status_code}")
            body = b""
            for chunk in response.iter_content(65536):
                body += chunk
                if len(body) > MAX_BYTES:
                    raise ValueError("file is too large")
            # go.gov.sg first shows a page that names the target, and a script opens it after a few seconds
            if urlsplit(url).hostname == "go.gov.sg" and (target := re.search(rb'data-href="(https?://[^"]+)"', body)):
                url = html.unescape(target.group(1).decode())
                continue
            return url, response.headers.get("content-type", "").lower(), body
    raise ValueError("too many redirects")


def _decode_cloudflare_email(code: str) -> str:
    raw = bytes.fromhex(code)
    return "".join(chr(byte ^ raw[0]) for byte in raw[1:])


def is_document(url: str, label: str) -> bool:
    return bool(
        re.search(r"\.(?:pdf|docx?)$", urlsplit(url).path, re.IGNORECASE)
        or "drive.google.com/file" in url
        or re.search(r"\b(?:booklet|brochure|leaflet|fact ?sheet)\b", label, re.IGNORECASE)
    )


def _unmark(text: str) -> str:
    """Text that looks like our own page marks would give a citation the wrong page."""
    return re.sub(r"\[(\s*Page\s+\d+\s*)\]", r"(\1)", text, flags=re.IGNORECASE)  # also as a link: [Page 9](address)


def absolute(base: str, href: str) -> str:
    """The full address of a link, or "" when it is malformed. One bad link must not cost us the page."""
    try:
        target = urljoin(base, href)
        urlsplit(target)
        return target
    except ValueError:
        return ""


def _write_tables(soup: BeautifulSoup) -> None:
    """Each table as rows of cells, with merged cells repeated. Plain text would lose which row and column a tick belongs to."""
    for table in soup("table"):
        rows = table("tr")
        if table.find("table") or len(rows) < 2:  # layout, not data
            continue
        grid: Dict[tuple, str] = {}
        for y, row in enumerate(rows):
            x = 0
            for cell in row(["td", "th"]):
                while (y, x) in grid:  # taken by a merged cell from above
                    x += 1
                down, across = (min(int(cell.get(k) or 1), 30) if str(cell.get(k) or 1).isdigit() else 1 for k in ("rowspan", "colspan"))
                down, across = down or len(rows) - y, across or 1  # rowspan="0" means every row that is left
                text = re.sub(r"\s+", " ", cell.get_text(" ", strip=True)).replace("|", "/")
                grid |= {(y + j, x + i): text for j in range(down) for i in range(across)}
                x += across
        width = max((x for _, x in grid), default=0) + 1
        if width > 1:
            lines = (" | ".join(grid.get((y, x), "") for x in range(width)) for y in range(len(rows)))
            caption = table.caption.get_text(" ", strip=True) + "\n" if table.caption else ""
            table.replace_with(f"\n{caption}" + "\n".join(f"| {line} |" for line in lines) + "\n")


def parse_html(body: bytes, url: str) -> Page:
    """Visible text (header and footer included, since contacts are often there), logo candidates and links."""
    soup = BeautifulSoup(body, "lxml")
    for tag in soup.select("[data-cfemail]"):
        tag.string = _decode_cloudflare_email(tag["data-cfemail"])

    logos = [tag.get("content") for tag in soup.select('meta[property="og:image"], meta[name="twitter:image"]')]
    logos += [
        tag.get("src") or tag.get("data-src")
        for tag in soup.select("header img, img[class*=logo i], img[alt*=logo i], img[src*=logo i], a[class*=logo i] img")
    ]
    links: Dict[str, str] = {}
    for anchor in soup.select("a[href]"):
        target = absolute(url, anchor["href"]).split("#")[0]
        if target.startswith(("http://", "https://")) and target != url:
            links.setdefault(target, anchor.get_text(" ", strip=True)[:60])
    for frame in soup.select("iframe[src], embed[src], object[data]"):
        if target := absolute(url, frame.get("src") or frame.get("data")).split("#")[0]:
            links.setdefault(target, "embedded in the page")
    host = urlsplit(url).netloc
    ordered = sorted(links.items(), key=lambda item: urlsplit(item[0]).netloc != host)  # same site first
    documents = [link for link in ordered if is_document(*link)]
    for anchor in soup.select("a[href]"):  # keep links in the text, so a form or portal can be linked where it is named
        label, target = anchor.get_text(" ", strip=True), absolute(url, anchor["href"])
        if label and target.startswith(("http://", "https://")) and not anchor.find_parent(["nav", "header", "footer"]):
            # A bracket in the address would end the link early once a draft copies it
            anchor.replace_with(f"[{label}]({target.replace('(', '%28').replace(')', '%29')})")

    title = soup.title.get_text(strip=True) if soup.title else ""
    for tag in soup(["script", "style", "noscript", "svg", "template"]):
        tag.decompose()
    _write_tables(soup)
    headings = (re.sub(r"\s+", " ", tag.get_text(" ", strip=True)) for tag in soup(["h1", "h2", "h3", "h4"]))
    return Page(
        url=url,
        title=title,
        text=_unmark(re.sub(r"\n\s*\n+", "\n", soup.get_text("\n", strip=True))),
        headings=list(dict.fromkeys(heading for heading in headings if heading)),
        logos=list(dict.fromkeys(absolute(url, logo) for logo in logos if logo))[:8],
        links=[link for link in ordered if link not in documents][:MAX_LINKS],
        documents=documents[:MAX_DOCUMENTS],
        source=body.decode(errors="ignore"),
    )


def parse_scraped(content: str, url: str) -> Page:
    """The crawler's result as a Page: Markdown from crawl4ai, or raw HTML from the Cloudflare fallback."""
    if re.match(r"\s*<(?:!doctype|html)", content, re.IGNORECASE):
        return parse_html(content.encode(), url)
    links = {target: label[:60] for label, target in re.findall(r"\[([^\]\[]*)\]\((https?://[^)\s]+)", content) if absolute("", target)}
    documents = [link for link in links.items() if is_document(*link)]
    headings = re.findall(r"(?m)^#{1,4} +(\S.*?)\s*$", content.split("---PAGE BREAK---")[0])  # of this page, not of those it links to
    return Page(
        url=url, text=_unmark(content), headings=list(dict.fromkeys(headings)), documents=documents[:MAX_DOCUMENTS], links=list(links.items())
    )


def _parse_pdf(body: bytes, url: str) -> Page:
    from pypdf import PdfReader

    texts = [_unmark(page.extract_text() or "") for page in PdfReader(io.BytesIO(body)).pages[:MAX_PDF_PAGES]]
    if sum(map(len, texts)) < MIN_TEXT_CHARS:
        return Page(url=url, error="this PDF is scanned images, so its text can't be read. Tell the reviewer in notes")
    text = "\n".join(f"[Page {number}]\n{text}" for number, text in enumerate(texts, 1))
    for joined, letters in {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl", "\u00ad": ""}.items():
        text = text.replace(joined, letters)  # PDFs join letters, and then "financial" can't be found or quoted
    return Page(url=url, text=text)


def _read_form(form_id: str) -> Page:
    """A FormSG form from the public data its page loads. The drop-downs say which schemes the form covers, and Exa's
    copy of the page leaves them out. A closed form still loads as a page, so only this data tells."""
    url = f"https://form.gov.sg/{form_id}"
    api = f"https://form.gov.sg/api/v3/forms/{form_id}"
    try:
        response = requests.get(api, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_SECONDS)
        data, status = response.json(), response.status_code
    except (requests.RequestException, ValueError):
        data, status = {}, 0
    if not (form := data.get("form")):
        if status in (404, 410):
            return Page(url=url, error=f"this form is closed. Its message: {str(data.get('message') or 'none')[:400]}")
        return Page(url=url, error="could not check if this form is open; try once more")
    lines = [form.get("title"), (form.get("startPage") or {}).get("paragraph")]
    for item in form.get("form_fields") or []:
        lines += [item.get("title"), item.get("description")]
        if item.get("fieldOptions"):
            lines.append(f"Choices: {' | '.join(item['fieldOptions'])}")
    text = "\n".join(dict.fromkeys(line.strip() for line in lines if line and line.strip()))
    return Page(url=url, title=form.get("title") or "", text=text)


def read_page(url: str) -> Page:
    """Read one page, form or PDF. Falls back to Exa when the site blocks us or needs JavaScript."""
    try:
        final_url, content_type, body = fetch(url)
        if form := FORM.match(final_url):
            return _read_form(form.group(1))
        is_pdf = "pdf" in content_type or body.startswith(b"%PDF")
        if not is_pdf and content_type and not re.search(r"html|text|xml", content_type):
            raise ValueError(f"can't read this kind of file ({content_type.split(';')[0]})")
        page = _parse_pdf(body, final_url) if is_pdf else parse_html(body, final_url)
        if page.error:
            raise ValueError(page.error)
        if len(page.text) >= MIN_TEXT_CHARS:
            return page
        error = "the page has almost no text (blocked, or needs JavaScript)"
    except Exception as e:  # any site or parser failure is something the agent can work around
        page, error = Page(url=url), str(e)[:200]
    text = exa_page_text(url) if is_public_url(url) else ""
    if text:
        return Page(url=url, title=page.title, text=_unmark(text), logos=page.logos, links=page.links)
    page.error = error
    return page


def passages_naming(page: Page, name: str) -> List[str]:
    """Where the page has these words. Finds text that a reader sees only after a click, and adds it to page.text so
    that it can be quoted."""
    words = re.findall(r"[^\W_]+", re.sub(r"\([^)]*\)", " ", name))
    if not words:
        return []
    pattern = re.compile(r"[\W_]+".join(map(re.escape, words)), re.IGNORECASE)

    def around(text: str, most: int) -> List[str]:
        found, shown_to = {}, 0
        for match in pattern.finditer(text):
            if match.start() >= shown_to:
                shown_to = match.end() + NAME_CONTEXT_CHARS
                before = text[max(0, match.start() - 60) : match.start()]  # page data often holds the same text twice
                found.setdefault(before, text[max(0, match.start() - NAME_CONTEXT_CHARS) : shown_to].strip())
        return list(found.values())[:most]

    def runs(text: str) -> set:  # five words in a row, to tell new text from what the page shows
        found = re.findall(r"\w+", re.sub(r"\]\([^)\s]*\)", "]", text).lower())
        return set(zip(*(found[i:] for i in range(5))))

    if page.source:
        text = re.sub(r"\\+u([0-9a-fA-F]{4})", lambda code: chr(int(code.group(1), 16)), page.source)
        text = re.sub(r"<(style|head)\b.*?</\1>", " ", text, flags=re.DOTALL | re.IGNORECASE)
        text = html.unescape(html.unescape(re.sub(r"\\+(?:[nrt]|(?=\W))", " ", text)))
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]{1,2000}>", " ", text))
        shown = runs(page.text)
        for passage in around(text, most=8):
            if len(runs(passage) - shown) > len(runs(passage)) / 2:
                page.text += f"\n{HIDDEN_MARK}\n{passage}"
                shown |= runs(passage)
    visible, _, hidden = page.text.partition(HIDDEN_MARK)
    return [*around(visible, most=5), *around(hidden, most=3)]


def exa_enabled() -> bool:
    return bool(os.getenv("EXA_API_KEY"))


def _exa(path: str, body: dict) -> dict:
    response = requests.post(
        f"{EXA_URL}/{path}", json=body, headers={"x-api-key": os.environ["EXA_API_KEY"]}, timeout=20
    )
    response.raise_for_status()
    return response.json()


def exa_page_text(url: str) -> str:
    """Page text from Exa, or "" when Exa is not set up or could not read the page."""
    if not exa_enabled():
        return ""
    try:
        results = _exa("contents", {"urls": [url], "text": True, "maxAgeHours": 24}).get("results") or []
        return (results[0].get("text") or "") if results else ""
    except Exception as e:
        logger.warning(f"Exa could not read {url}: {e}")
        return ""


def exa_search(query: str, count: int = 6) -> List[dict]:
    """Search results as [{title, url, date, highlights}]. Raises on API errors."""
    # Our own site is no proof of what a scheme says
    body = {"query": query, "numResults": count, "contents": {"highlights": True}, "excludeDomains": ["schemes.sg"]}
    data = _exa("search", body)
    return [
        {
            "title": result.get("title"),
            "url": result.get("url"),
            "date": (result.get("publishedDate") or "")[:10],
            "highlights": [text[:400] for text in (result.get("highlights") or [])[:3]],
        }
        for result in data.get("results") or []
    ]


def link_works(url: str) -> bool:
    """Whether a link opens for a reader. A closed form doesn't. A site that blocks us counts when Exa can read it."""
    try:
        form = FORM.match(fetch(url)[0])
        return not (form and _read_form(form.group(1)).error)
    except Exception:
        return bool(is_public_url(url) and exa_page_text(url))


def image_problem(url: str) -> Optional[str]:
    """Why this URL can't be used as a logo, or None when it can."""
    if re.search(r"\.(svg|ico)(\?|$)", url, re.IGNORECASE):
        return "SVG and ICO files don't show on the site"
    try:
        _, _, body = fetch(url)
    except Exception as e:
        return str(e)[:120]
    # Look at the bytes: some hosts send real logos with a generic content type
    if not (body.startswith((b"\x89PNG", b"\xff\xd8\xff", b"GIF8")) or body[8:12] == b"WEBP"):
        return "not a PNG, JPG, WebP or GIF image"
    return "too small to be a logo" if len(body) < 1500 else None


def _sections(text: str) -> List[str]:
    """PDF pages, or pieces of about 1,500 characters of a long web page."""
    if PAGE_MARK.search(text):
        return [part for part in re.split(r"(?m)^(?=\[Page \d+\]$)", text) if part.strip()]
    pieces, piece = [], ""
    for line in text.splitlines(keepends=True):
        piece += line
        if len(piece) >= 1500:
            pieces.append(piece)
            piece = ""
    return [*pieces, piece] if piece.strip() else pieces


def visible_text(text: str, max_chars: int, find: str = "") -> str:
    """What the agent sees of a long text: the parts that match `find`, or the start, plus how to see the rest."""
    if len(text) <= max_chars:
        return text
    sections = _sections(text)
    terms = {word[:6] for word in re.findall(r"[a-z0-9+]{3,}", find.lower())}
    scores = [sum(min(section.lower().count(term), 5) for term in terms) for section in sections]
    order = sorted(range(len(sections)), key=lambda i: -scores[i]) if any(scores) else range(len(sections))
    chosen, used = [], 0
    for i in order:
        if (any(scores) and not scores[i]) or (chosen and used + len(sections[i]) > max_chars):
            continue
        chosen.append(i)
        used += len(sections[i])
        if used >= max_chars:
            break
    shown = "\n".join(sections[i][:max_chars] for i in sorted(chosen))
    outline = ""
    if PAGE_MARK.search(text):
        heads = [
            next((line.strip()[:50] for line in part.splitlines()[1:] if len(re.findall(r"[^\W\d_]", line)) >= 4), "-")
            for part in sections
        ]
        outline = "Pages: " + "; ".join(f"{number} {head}" for number, head in enumerate(heads, 1)) + "\n"
    return (
        f"[This is part of a long document. To see other parts, call read_page again with find, for example "
        f'find="subsidy eligibility fees".]\n{outline}\n{shown}'
    )


def pdf_page(text: str, position: int) -> Optional[int]:
    """The PDF page that a position in Page.text is on."""
    marks = [mark for mark in PAGE_MARK.finditer(text) if mark.start() <= position]
    return int(marks[-1].group(1)) if marks else None


def notices(text: str) -> List[str]:
    """Notices such as "temporarily suspended", with the words around them. Not from PDFs: a report's "on hold" is about funds."""
    if PAGE_MARK.search(text):
        return []
    flat = re.sub(r"\s+", " ", text)
    return list(dict.fromkeys(flat[max(0, m.start() - 110) : m.end() + 70].strip() for m in NOTICE.finditer(flat)))[:4]


def describe(page: Page, max_chars: int, find: str = "", name: str = "") -> str:
    """The page as tool output: contacts first, so a long page can't cut them off, then where it names the scheme."""
    named = {words: passages_naming(page, words) for words in dict.fromkeys((name, find)) if words}
    text = visible_text(page.text, max_chars, find)

    def where(words: str, passages: List[str]) -> str:
        if not passages:
            return f'The words "{words}" are not on this page.'
        unseen = [passage for passage in passages if passage not in text]  # don't send the same text twice
        return f'The words "{words}" are on this page' + (":\n" + "\n[...]\n".join(unseen) if unseen else ", in the text below.")

    flat = re.sub(r"\s+", " ", text)
    hidden = [heading[:100] for heading in page.headings if heading not in flat]
    contacts = extract_contacts(page.text)
    addresses = re.findall(r"[^\n]{0,120}\bS(?:ingapore)?\s*\(?\d{6}\)?", page.text)
    lines = [
        f"URL: {page.url}",
        f"Title: {page.title}",
        f"Phones: {', '.join(contacts.phones_as_written[:12]) or 'none'}",
        f"Emails: {', '.join(contacts.emails[:12]) or 'none'}",
        f"Addresses: {' | '.join(dict.fromkeys(a.strip() for a in addresses[:6])) or 'none'}",
        f"Logo candidates: {', '.join(page.logos) or 'none'}",
        "Documents:",
        *(f"- {label or '(no text)'}: {target}" for target, label in page.documents),
        "Links:",
        *(f"- {label or '(no text)'}: {target}" for target, label in page.links),
        *(f'Notice that something here is paused; check if it is about this scheme: "{notice}"' for notice in notices(page.text)),
        *(where(words, passages) for words, passages in named.items() if passages or words == name),
        *([f"Headings of parts not shown below; to read one, call read_page with it as find: {'; '.join(hidden[:20])}"] if hidden else []),
        "Text:",
        text,
    ]
    return "\n".join(lines)
