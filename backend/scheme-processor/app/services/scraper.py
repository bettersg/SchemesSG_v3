"""
Web scraping with crawl4ai + Playwright.

Handles web content extraction with Cloudflare bypass support via Pydoll.
"""

import asyncio
import io
import os
import re
import subprocess
import threading
from typing import Any, Dict, List

import requests
from app.constants import BOT_PROTECTION_INDICATORS, CLOUDFLARE_INDICATORS
from app.services.extraction import select_best_logo
from bs4 import BeautifulSoup
from loguru import logger


# Synchronize Pydoll Cloudflare bypass runs to prevent concurrent Xvfb display :99 collisions
_pydoll_lock = threading.Lock()


async def scrape_url(url: str, content_check: bool = False) -> Dict[str, Any]:
    """
    Scrape a URL and return content with images.

    Handles PDF files separately. Uses crawl4ai for HTML pages.

    Args:
        url: URL to scrape
        content_check: for the monthly content check: wait 2s before capturing each page
            (fewer half-loaded menus) and add each page's main text (crawl4ai pruning filter)

    Returns:
        Dict with: content, images, logo_url, error, and pages ([{url, text, main_text, status}], one per
        crawled page; only on success; HTML main_text only with content_check).
        The content checker normalizes main_text before hashing and storing snapshots.
    """
    if _is_pdf(url):
        return await _scrape_pdf(url)
    return await _scrape_html(url, content_check)


def _is_pdf(url: str) -> bool:
    """Check if URL points to a PDF file."""
    return url.lower().endswith(".pdf")


async def _scrape_pdf(url: str) -> Dict[str, Any]:
    """Extract text from PDF URL."""
    logger.info(f"PDF detected, using PDF extraction: {url}")

    try:
        from pypdf import PdfReader

        response = requests.get(url, timeout=30, verify=False)
        response.raise_for_status()

        pdf_file = io.BytesIO(response.content)
        reader = PdfReader(pdf_file)
        text = ""
        for page in reader.pages:
            page_text = page.extract_text()
            if page_text:
                text += page_text + "\n"

        if not text.strip():
            return {"content": "", "images": [], "logo_url": None, "error": "PDF Processing Error: No text extracted"}

        return {
            "content": text.strip(),
            "images": [],
            "logo_url": None,
            "error": None,
            "pages": [{"url": url, "text": text.strip(), "main_text": text.strip(), "extraction_method": "pdf_text"}],
        }

    except Exception as e:
        return {"content": "", "images": [], "logo_url": None, "error": f"PDF Processing Error: {str(e)}"}


async def _scrape_html(url: str, content_check: bool = False) -> Dict[str, Any]:
    """Scrape HTML with crawl4ai, fallback to Pydoll for Cloudflare."""
    result = await _try_crawl4ai(url, content_check)

    # Check if blocked by Cloudflare - try Pydoll bypass
    if _is_cloudflare_blocked(result):
        logger.warning(f"Cloudflare detected, trying Pydoll bypass for: {url}")
        pydoll_result = await _try_pydoll_bypass(url, content_check=content_check)
        if pydoll_result.get("content") and not pydoll_result.get("error"):
            return pydoll_result
        # Pydoll failed too
        result["error"] = f"MANUAL_REVIEW_NEEDED: Cloudflare protected - {pydoll_result.get('error', 'Pydoll failed')}"

    return result


def _is_cloudflare_blocked(result: Dict[str, Any]) -> bool:
    """Check if content indicates Cloudflare blocking."""
    if result.get("error"):
        error_lower = result["error"].lower()
        if any(ind in error_lower for ind in BOT_PROTECTION_INDICATORS):
            return True

    content = result.get("content", "")
    content_lower = content.lower() if content else ""

    # Short content or Cloudflare indicators
    if len(content) < 500:
        return True

    return any(ind in content_lower for ind in CLOUDFLARE_INDICATORS)


# Conservative, cross-site exclusions for content-change fingerprints only.
CONTENT_EXCLUDE_SELECTOR = ", ".join(
    [
        "#onetrust-banner-sdk",
        "#CybotCookiebotDialog",
        ".cky-consent-container",
        ".cc-window",
        ".cc-banner",
        "#intercom-container",
        "#hubspot-messages-iframe-container",
        ".crisp-client",
        "#tidio-chat",
        ".instagram-media",
        ".fb-post",
        ".twitter-tweet",
        '[class*="cookie-consent"]',
        '[id*="cookie-consent"]',
        '[class*="related-program"]',
        '[class*="related-post"]',
        '[class*="related-article"]',
    ]
)


def extract_main_content(html: str) -> tuple[str, str]:
    """Extract conservative main-page text; never fall back to the whole body.

    Returns (text, extraction_method). Empty text means extraction failed.
    """
    if not html:
        return "", "missing_html"
    soup = BeautifulSoup(html, "lxml")
    for tag in soup.select(CONTENT_EXCLUDE_SELECTOR):
        tag.decompose()
    for tag in soup(["script", "style", "noscript", "iframe", "svg", "template"]):
        tag.decompose()
    for tag in soup.select(
        '[hidden], [aria-hidden="true"], [style*="display:none"], '
        '[style*="display: none"], [style*="visibility:hidden"], '
        '[style*="visibility: hidden"]'
    ):
        tag.decompose()

    # Prefer structural main regions; avoid selecting body, which contains all widgets.
    candidates = []
    for selector in (
        "main",
        '[role="main"]',
        "article",
        "#main-content",
        ".main-content",
        ".page-content",
        ".entry-content",
        ".post-content",
    ):
        for node in soup.select(selector):
            text = node.get_text(" ", strip=True)
            if text:
                link_length = sum(len(a.get_text(" ", strip=True)) for a in node.select("a"))
                # Text-heavy content wins; penalize menus and link directories.
                score = len(text) - 0.8 * link_length
                candidates.append((score, text, selector))
    if not candidates:
        return "", "no_semantic_container"
    _, text, method = max(candidates, key=lambda item: item[0])
    return re.sub(r"\s+", " ", text).strip(), f"semantic:{method}"


async def _try_crawl4ai(url: str, content_check: bool = False) -> Dict[str, Any]:
    """Try scraping with crawl4ai."""
    try:
        from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig
        from crawl4ai.deep_crawling import BFSDeepCrawlStrategy

        browser_config = BrowserConfig(
            headless=True,
            extra_args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-web-security",
                "--disable-features=IsolateOrigins,site-per-process",
                "--disable-site-isolation-trials",
                "--disable-extensions",
            ],
        )

        content_check_options = {}
        if content_check:
            from crawl4ai import DefaultMarkdownGenerator
            from crawl4ai.content_filter_strategy import PruningContentFilter

            # Pruning only adds markdown.fit_markdown; result.markdown stays the full page text.
            content_check_options = {
                "delay_before_return_html": 2.0,
                "excluded_selector": CONTENT_EXCLUDE_SELECTOR,
                "markdown_generator": DefaultMarkdownGenerator(content_filter=PruningContentFilter()),
            }

        crawl_config = CrawlerRunConfig(
            deep_crawl_strategy=BFSDeepCrawlStrategy(
                max_depth=1, include_external=False, max_pages=1 if content_check else 5
            ),
            cache_mode=CacheMode.BYPASS,
            verbose=False,
            **content_check_options,
        )

        logger.info(f"Starting crawl4ai for: {url}")

        async with AsyncWebCrawler(config=browser_config) as crawler:
            results = await crawler.arun(url=url, config=crawl_config, magic=True)

        return _process_crawl_results(results, url, content_check=content_check)

    except Exception as e:
        error_str = str(e).lower()
        if any(ind in error_str for ind in BOT_PROTECTION_INDICATORS):
            return {"content": "", "images": [], "logo_url": None, "error": f"Bot protection detected: {str(e)}"}
        logger.error(f"Crawl4ai error for {url}: {e}")
        return {"content": "", "images": [], "logo_url": None, "error": f"Crawl Error: {str(e)}"}


def _process_crawl_results(results, url: str, content_check: bool = False) -> Dict[str, Any]:
    """Process crawl4ai results into standardized format."""
    if not results:
        return {"content": "", "images": [], "logo_url": None, "error": "No results from crawler"}

    # Handle list results (deep crawl)
    if isinstance(results, list):
        all_text = []
        all_images = []
        all_pages = []

        for result in results:
            if result.success:
                text = result.markdown or result.cleaned_html or ""
                if text:
                    all_text.append(text)
                    main, method = _content_main(result) if content_check else ("", "disabled")
                    all_pages.append(
                        {
                            "url": result.url or url,
                            "text": text,
                            "main_text": main,
                            "extraction_method": method,
                            "status": _final_status(result),
                        }
                    )

                if hasattr(result, "media") and result.media:
                    images = result.media.get("images", [])
                    all_images.extend(images)

        scraped_text = "\n\n---PAGE BREAK---\n\n".join(all_text)
        logo_url = select_best_logo(all_images, url) if all_images else None

        return {
            "content": scraped_text,
            "images": all_images,
            "logo_url": logo_url,
            "error": None,
            "pages": all_pages,
        }

    # Single result
    if not results.success:
        error_msg = results.error_message or "Unknown crawl error"
        return {"content": "", "images": [], "logo_url": None, "error": error_msg}

    scraped_text = results.markdown or results.cleaned_html or ""
    images = []
    logo_url = None

    if hasattr(results, "media") and results.media:
        images = results.media.get("images", [])
        if images:
            logo_url = select_best_logo(images, url)

    logger.info(f"Crawl4ai completed for {url}: {len(scraped_text)} chars")
    main, method = _content_main(results) if content_check else ("", "disabled")
    return {
        "content": scraped_text,
        "images": images,
        "logo_url": logo_url,
        "error": None,
        "pages": [
            {
                "url": results.url or url,
                "text": scraped_text,
                "main_text": main,
                "extraction_method": method,
                "status": _final_status(results),
            }
        ],
    }


def _final_status(result) -> int | None:
    """The HTTP status of the page that was read. status_code is the first one, such as 301 for a link that redirects to a 404."""
    return getattr(result, "redirected_status_code", None) or getattr(result, "status_code", None)


def _content_main(result) -> tuple[str, str]:
    """Use semantic HTML when available, then pruned Markdown as fallback."""
    html = getattr(result, "cleaned_html", None) or ""
    main, method = extract_main_content(html)
    if main:
        logger.info(f"Main extraction {method}: {len(main)} chars")
        return main, method
    pruned = _main_text(result)
    if pruned.strip():
        logger.info(f"Main extraction pruned_markdown: {len(pruned)} chars")
        return pruned, "pruned_markdown"
    return "", "missing_main_content"


def _main_text(result) -> str:
    """The pruned main text (no menus, sidebars, footers), when the pruning filter ran."""
    return getattr(result.markdown, "fit_markdown", None) or ""


async def _try_pydoll_bypass(url: str, content_check: bool = False) -> Dict[str, Any]:
    """
    Try Pydoll for Cloudflare bypass.

    Uses Xvfb virtual display for better Cloudflare bypass.
    Serialized via _pydoll_lock to prevent concurrent runs from colliding on Xvfb display :99.
    """
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, _pydoll_lock.acquire)
    xvfb_process = None

    try:
        from pydoll.browser import Chrome
        from pydoll.browser.options import ChromiumOptions

        logger.info(f"Starting Pydoll Cloudflare bypass for: {url}")

        # Start Xvfb virtual display
        display_num = 99
        os.environ["DISPLAY"] = f":{display_num}"

        try:
            xvfb_process = subprocess.Popen(
                ["Xvfb", f":{display_num}", "-screen", "0", "1920x1080x24"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            await asyncio.sleep(1)
            if xvfb_process.poll() is not None:
                logger.warning(f"Xvfb failed to start (exit code {xvfb_process.returncode}), using headless mode")
                xvfb_process = None
            else:
                logger.info(f"Started Xvfb on :{display_num}")
        except FileNotFoundError:
            logger.warning("Xvfb not found, using headless mode")
            xvfb_process = None
        except Exception as e:
            logger.warning(f"Failed to start Xvfb: {e}")
            xvfb_process = None

        # Configure browser
        options = ChromiumOptions()
        chromium_paths = [
            "/usr/bin/chromium",
            "/usr/bin/chromium-browser",
            os.environ.get("CHROME_PATH", ""),
        ]
        for path in chromium_paths:
            if path and os.path.exists(path):
                options.binary_location = path
                logger.info(f"Using Chromium at: {path}")
                break

        options.add_argument("--no-sandbox")
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--disable-gpu")
        options.add_argument("--window-size=1920,1080")

        if xvfb_process is None:
            options.add_argument("--headless=new")

        logger.info("Starting Pydoll browser...")
        async with Chrome(options=options) as browser:
            tab = await browser.start()
            logger.info("Pydoll browser started")

            try:
                await tab.enable_auto_solve_cloudflare_captcha()
                logger.info("Cloudflare auto-solve enabled")
            except Exception as cf_err:
                logger.warning(f"Could not enable cloudflare bypass: {cf_err}")

            await tab.go_to(url)
            logger.info(f"Navigated to {url}")

            # Wait for Cloudflare challenge
            await asyncio.sleep(15)

            # Check if still on challenge page
            for attempt in range(3):
                try:
                    title = await tab.execute_script("return document.title")
                    logger.info(f"Page title (attempt {attempt + 1}): {title}")
                    if title and any(
                        ind in str(title).lower() for ind in ["just a moment", "attention required", "checking"]
                    ):
                        logger.info("Still on Cloudflare challenge, waiting...")
                        await asyncio.sleep(10)
                    else:
                        break
                except Exception:
                    break

            # Extract page content
            page_content = await _extract_pydoll_content(tab)

            if page_content and len(page_content) > 500:
                logger.info(f"Pydoll succeeded for {url}: {len(page_content)} chars")
                images = _extract_images_from_html(page_content, url)
                logo_url = select_best_logo(images, url) if images else None
                main_text, method = extract_main_content(page_content) if content_check else ("", "disabled")
                return {
                    "content": page_content,
                    "images": images,
                    "logo_url": logo_url,
                    "error": None,
                    "pages": [{"url": url, "text": page_content, "main_text": main_text, "extraction_method": method}],
                }
            else:
                return {
                    "content": "",
                    "images": [],
                    "logo_url": None,
                    "error": "Pydoll: Content too short (Cloudflare may still be blocking)",
                }

    except ImportError as e:
        logger.warning(f"Pydoll not installed: {e}")
        return {"content": "", "images": [], "logo_url": None, "error": "Pydoll not installed"}
    except Exception as e:
        logger.error(f"Pydoll error for {url}: {e}")
        return {"content": "", "images": [], "logo_url": None, "error": f"Pydoll error: {str(e)}"}
    finally:
        if xvfb_process:
            try:
                xvfb_process.terminate()
                xvfb_process.wait(timeout=5)
            except Exception:
                try:
                    xvfb_process.kill()
                except Exception:
                    pass
        _pydoll_lock.release()


async def _extract_pydoll_content(tab) -> str:
    """Extract page content from Pydoll tab."""

    def extract_cdp_value(result):
        if result is None:
            return ""
        if isinstance(result, str):
            return result
        if isinstance(result, dict):
            try:
                if "result" in result:
                    inner = result["result"]
                    if isinstance(inner, dict) and "result" in inner:
                        inner = inner["result"]
                    if isinstance(inner, dict) and "value" in inner:
                        return str(inner["value"])
                if "value" in result:
                    return str(result["value"])
            except Exception:
                pass
        return str(result)

    page_content = ""

    # Method 1: outerHTML
    try:
        result = await tab.execute_script("return document.documentElement.outerHTML")
        extracted = extract_cdp_value(result)
        if extracted and len(extracted) > 10:
            page_content = extracted
            logger.info(f"Pydoll outerHTML: {len(page_content)} chars")
    except Exception as e:
        logger.warning(f"Pydoll outerHTML failed: {e}")

    # Method 2: innerHTML
    if len(page_content) < 100:
        try:
            result = await tab.execute_script("return document.body.innerHTML")
            extracted = extract_cdp_value(result)
            if extracted and len(extracted) > len(page_content):
                page_content = extracted
                logger.info(f"Pydoll innerHTML: {len(page_content)} chars")
        except Exception as e:
            logger.warning(f"Pydoll innerHTML failed: {e}")

    return page_content


def _extract_images_from_html(html: str, base_url: str) -> List[Dict]:
    """Extract images from HTML for logo detection."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    images = []

    for img in soup.find_all("img"):
        src = img.get("src", "")
        if not src or src.startswith("data:"):
            continue

        # Build description from parent context
        desc_parts = []
        for parent in img.parents:
            if parent.name in ["header", "nav", "footer", "aside"]:
                desc_parts.append(parent.name)
            parent_class = parent.get("class", [])
            if parent_class:
                desc_parts.extend(parent_class if isinstance(parent_class, list) else [parent_class])
            if len(desc_parts) > 5:
                break

        images.append({"src": src, "alt": img.get("alt", ""), "desc": " ".join(desc_parts), "score": 0})

    return images
