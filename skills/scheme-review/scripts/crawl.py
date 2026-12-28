# /// script
# dependencies = ["httpx", "beautifulsoup4"]
# ///
"""Fetch a scheme page plus relevant same-site subpages; print text, contacts and logo candidates.

usage: crawl.py URL [N_SUBPAGES=4]
"""
import re, sys, httpx
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup

UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 Chrome/131 Safari/537.36"}
KEYS = re.compile(r"eligib|apply|application|criteria|contact|about|faq|how-to|who-we|programme|assist|support|bursar|fund|scheme", re.I)
PHONE = re.compile(r"(?<!\d)(?:\+65[\s-]?)?[3689]\d{3}[\s-]?\d{4}(?!\d)|1800[\s-]?\d{3}[\s-]?\d{4}")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
POSTAL = re.compile(r"[^\n]{0,120}Singapore\s*\d{6}|[^\n]{0,120}S\(?\d{6}\)?", re.I)

def get(c, url):
    r = c.get(url, follow_redirects=True, timeout=20)
    return r

def page(c, url, depth_label, maxchars):
    try:
        r = get(c, url)
    except Exception as e:
        print(f"!! {url}: {e}"); return None
    ct = r.headers.get("content-type", "")
    print(f"\n######## [{depth_label}] {r.status_code} {r.url} ({ct.split(';')[0]})")
    if "html" not in ct:
        return None
    s = BeautifulSoup(r.text, "html.parser")
    imgs = []
    for m in s.select('meta[property="og:image"], meta[name="twitter:image"], link[rel~="icon"], link[rel="apple-touch-icon"]'):
        imgs.append(m.get("content") or m.get("href"))
    for i in s.select("header img, .logo img, img[class*=logo], img[alt*=logo i], img[src*=logo i], a[class*=logo] img"):
        imgs.append(i.get("src") or i.get("data-src"))
    imgs = [urljoin(str(r.url), x) for x in imgs if x]
    for t in s(["script", "style", "noscript", "svg", "nav", "footer"]):
        t.decompose()
    txt = re.sub(r"\n\s*\n+", "\n", s.get_text("\n"))
    raw = BeautifulSoup(r.text, "html.parser").get_text("\n")
    print("TITLE:", (s.title.string or "").strip() if s.title else "")
    print("LOGO CANDIDATES:", list(dict.fromkeys(imgs))[:8])
    print("EMAILS:", sorted(set(e for e in EMAIL.findall(raw) if not e.endswith((".png", ".jpg", ".webp")))))
    print("PHONES:", sorted(set(p.strip() for p in PHONE.findall(raw))))
    print("ADDRESSES:", list(dict.fromkeys(a.strip() for a in POSTAL.findall(raw)))[:5])
    print("TEXT:\n" + txt[:maxchars])
    host = urlparse(str(r.url)).netloc
    links = []
    for a in s.select("a[href]"):
        u = urljoin(str(r.url), a["href"]).split("#")[0]
        if urlparse(u).netloc == host and u != str(r.url) and KEYS.search(u + " " + a.get_text()):
            links.append((u, a.get_text(" ", strip=True)[:60]))
    return list(dict.fromkeys(links))

url = sys.argv[1]; nsub = int(sys.argv[2]) if len(sys.argv) > 2 else 4
with httpx.Client(headers=UA, verify=True) as c:
    links = page(c, url, "MAIN", 7000) or []
    print("\nSUBPAGE LINKS:", links[:40])
    for u, _ in links[:nsub]:
        page(c, u, "SUB", 3500)
