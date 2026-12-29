"""Web reading and search for the research agent.

Read-only. The agent picks its own addresses, and page text can try to steer it, so every address
(and every redirect) must resolve to a public host before it is opened.
"""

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
MAX_BYTES = 5_000_000
MIN_TEXT_CHARS = 200  # less than this is a block page or an empty shell that needs JavaScript
MAX_LINKS = 40
EXA_URL = "https://api.exa.ai"


@dataclass
class Page:
    """One page as the agent sees it. `text` is the whole page, so contacts can be checked against it."""

    url: str
    title: str = ""
    text: str = ""
    logos: List[str] = field(default_factory=list)
    links: List[Tuple[str, str]] = field(default_factory=list)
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
            return url, response.headers.get("content-type", "").lower(), body
    raise ValueError("too many redirects")


def _decode_cloudflare_email(code: str) -> str:
    raw = bytes.fromhex(code)
    return "".join(chr(byte ^ raw[0]) for byte in raw[1:])


def parse_html(html: bytes, url: str) -> Page:
    """Visible text (header and footer included, since contacts are often there), logo candidates and links."""
    soup = BeautifulSoup(html, "lxml")
    for tag in soup.select("[data-cfemail]"):
        tag.string = _decode_cloudflare_email(tag["data-cfemail"])

    logos = [tag.get("content") for tag in soup.select('meta[property="og:image"], meta[name="twitter:image"]')]
    logos += [
        tag.get("src") or tag.get("data-src")
        for tag in soup.select("header img, img[class*=logo i], img[alt*=logo i], img[src*=logo i], a[class*=logo i] img")
    ]
    links: Dict[str, str] = {}
    for anchor in soup.select("a[href]"):
        target = urljoin(url, anchor["href"]).split("#")[0]
        if target.startswith(("http://", "https://")) and target != url:
            links.setdefault(target, anchor.get_text(" ", strip=True)[:60])
    host = urlsplit(url).netloc
    ordered = sorted(links.items(), key=lambda item: urlsplit(item[0]).netloc != host)  # same site first

    title = soup.title.get_text(strip=True) if soup.title else ""
    for tag in soup(["script", "style", "noscript", "svg", "template"]):
        tag.decompose()
    return Page(
        url=url,
        title=title,
        text=re.sub(r"\n\s*\n+", "\n", soup.get_text("\n", strip=True)),
        logos=list(dict.fromkeys(urljoin(url, logo) for logo in logos if logo))[:8],
        links=ordered[:MAX_LINKS],
    )


def _parse_pdf(body: bytes, url: str) -> Page:
    from pypdf import PdfReader

    return Page(url=url, text="\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(body)).pages))


def read_page(url: str) -> Page:
    """Read one page or PDF. Falls back to Exa when the site blocks us or needs JavaScript."""
    try:
        final_url, content_type, body = fetch(url)
        page = _parse_pdf(body, final_url) if "pdf" in content_type else parse_html(body, final_url)
        if len(page.text) >= MIN_TEXT_CHARS:
            return page
        error = "the page has almost no text (blocked, or needs JavaScript)"
    except Exception as e:  # any site or parser failure is something the agent can work around
        page, error = Page(url=url), str(e)[:200]
    text = exa_page_text(url) if is_public_url(url) else ""
    if text:
        return Page(url=url, title=page.title, text=text, logos=page.logos, links=page.links)
    page.error = error
    return page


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
    data = _exa("search", {"query": query, "numResults": count, "contents": {"highlights": True}})
    return [
        {
            "title": result.get("title"),
            "url": result.get("url"),
            "date": (result.get("publishedDate") or "")[:10],
            "highlights": [text[:400] for text in (result.get("highlights") or [])[:3]],
        }
        for result in data.get("results") or []
    ]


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


def describe(page: Page, max_chars: int) -> str:
    """The page as tool output: contacts first, so a long page can't cut them off."""
    contacts = extract_contacts(page.text)
    addresses = re.findall(r"[^\n]{0,120}\bS(?:ingapore)?\s*\(?\d{6}\)?", page.text)
    text = page.text
    if len(text) > max_chars:
        text = f"{text[: max_chars - 1500]}\n[... cut ...]\n{text[-1500:]}"
    lines = [
        f"URL: {page.url}",
        f"Title: {page.title}",
        f"Phones: {', '.join(contacts.phones_as_written[:12]) or 'none'}",
        f"Emails: {', '.join(contacts.emails[:12]) or 'none'}",
        f"Addresses: {' | '.join(dict.fromkeys(a.strip() for a in addresses[:6])) or 'none'}",
        f"Logo candidates: {', '.join(page.logos) or 'none'}",
        "Links:",
        *(f"- {label or '(no text)'}: {target}" for target, label in page.links),
        "Text:",
        text,
    ]
    return "\n".join(lines)
