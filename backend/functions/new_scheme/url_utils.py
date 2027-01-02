"""
URL utilities for duplicate scheme detection.

Provides URL normalization and duplicate checking functionality.
"""

import re
import unicodedata
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from fb_manager.firebaseManager import get_firestore_client
from loguru import logger
from utils.scheme_lifecycle import RETIRED_STATUS


def normalize_url(url: str) -> str:
    """
    Normalize URL for duplicate comparison.

    Normalizes by:
    - Converting to lowercase
    - Removing www. prefix
    - Removing trailing slashes
    - Removing query parameters and fragments
    - Keeping domain + path

    Examples:
        https://www.mtfa.org/darul-ihsan-orphanage/ -> mtfa.org/darul-ihsan-orphanage
        https://MTFA.org/ikcfundraising?ref=123 -> mtfa.org/ikcfundraising
        http://www.example.com -> example.com

    Args:
        url: The URL to normalize

    Returns:
        Normalized URL string (domain + path), or empty string if invalid
    """
    if not url:
        return ""

    url = url.strip().lower()

    # Add scheme if missing (urlparse needs it)
    if not url.startswith(("http://", "https://")):
        url = "https://" + url

    parsed = urlparse(url)
    hostname = parsed.netloc

    # Remove www. prefix
    if hostname.startswith("www."):
        hostname = hostname[4:]

    # Remove port if present
    if ":" in hostname:
        hostname = hostname.split(":")[0]

    # Get path and remove trailing slashes
    path = parsed.path.rstrip("/")

    # Combine domain + path
    normalized = hostname + path

    return normalized


def extract_domain(url: str) -> str:
    """
    Extract domain from URL (for display purposes).

    Args:
        url: The URL to extract domain from

    Returns:
        Lowercase domain without www prefix
    """
    if not url:
        return ""

    url = url.strip().lower()

    if not url.startswith(("http://", "https://")):
        url = "https://" + url

    parsed = urlparse(url)
    hostname = parsed.netloc

    if hostname.startswith("www."):
        hostname = hostname[4:]

    if ":" in hostname:
        hostname = hostname.split(":")[0]

    return hostname


def normalize_name(name: str) -> str:
    """A scheme name without capitals and punctuation. Names that differ in a word, such as a town, stay different."""
    normalized = unicodedata.normalize("NFKC", name or "").casefold()
    return " ".join(re.sub(r"[^\w\s]", " ", normalized).split())


def check_duplicate_scheme(
    url: str, exclude_doc_id: Optional[str] = None, name: str = ""
) -> Optional[Dict[str, Any]]:
    """
    Check if a scheme with the same URL already exists. Several schemes can share one page, so the result also says whether
    one of them has this name.

    Compares normalized URLs (domain + path) to allow multiple schemes
    from the same domain but different pages.

    Examples:
        mtfa.org/darul-ihsan-orphanage != mtfa.org/ikcfundraising (different schemes)
        mtfa.org/orphanage == www.mtfa.org/orphanage/ (same scheme)

    Args:
        url: The URL to check
        exclude_doc_id: when set, matches on this `schemes/` document ID
            are ignored. Used by the update-in-place flow so a scheme's
            own URL (unchanged) doesn't self-flag as a duplicate.
        name: the submitted name

    Returns:
        Dict with existing scheme info if duplicate found, None otherwise. The scheme with this name comes first, and
        then same_name is True. others holds the names of the rest
    """
    submitted_normalized = normalize_url(url)
    if not submitted_normalized:
        return None

    logger.info(f"Checking for duplicate URL: {submitted_normalized}")

    db = get_firestore_client()
    schemes_ref = db.collection("schemes")

    # Query all schemes and check normalized URLs
    docs = schemes_ref.stream()
    found = []

    for doc in docs:
        if exclude_doc_id and doc.id == exclude_doc_id:
            continue
        data = doc.to_dict()
        existing_link = data.get("link", "")
        existing_normalized = normalize_url(existing_link)

        if existing_normalized == submitted_normalized:
            if data.get("status") == RETIRED_STATUS:
                logger.info(
                    f"Ignoring URL collision with retired scheme {doc.id}: "
                    f"{existing_link} (normalized: {existing_normalized})"
                )
                continue
            logger.info(f"Found duplicate: {existing_link} (normalized: {existing_normalized})")
            # Try different field names for scheme name
            scheme_name = (
                data.get("scheme")
                or data.get("Scheme")
                or data.get("scheme_name")
                or data.get("name")
                or extract_domain(existing_link)  # Fallback to domain if no name found
            )
            found.append(
                {
                    "doc_id": doc.id,
                    "scheme": scheme_name,
                    "link": existing_link,
                    "normalized_url": existing_normalized,
                }
            )

    if not found:
        return None
    wanted = normalize_name(name)
    same = [each for each in found if wanted and normalize_name(each["scheme"]) == wanted]
    first = (same or found)[0]
    return {**first, "same_name": bool(same), "others": [each["scheme"] for each in found if each is not first]}
