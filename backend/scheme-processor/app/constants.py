"""
Domain Constants for Scheme Processing.

Contains category lists, patterns, and prompts used throughout the pipeline.
"""

# =============================================================================
# Categorization Constants
# =============================================================================

# Vocabulary is generated from the canonical taxonomy (scripts/ncss_eval/taxonomy.py -> export_taxonomy.py)
# and vendored as taxonomy_data.json next to this module. Do not edit the lists by hand.
import json
from pathlib import Path

TAXONOMY = json.loads((Path(__file__).parent / "taxonomy_data.json").read_text())
WHO_IS_IT_FOR = [t["name"] for t in TAXONOMY["who_is_it_for"]]
WHAT_IT_GIVES = [t["name"] for t in TAXONOMY["what_it_gives"]]
SCHEME_TYPE = [t["name"] for t in TAXONOMY["scheme_type"]]


# URA planning areas the site can filter by. Same list as frontend/src/lib/catalog-filters.ts (a test compares them).
PLANNING_AREAS = {
    "ANG MO KIO", "BEDOK", "BISHAN", "BOON LAY", "BUKIT BATOK", "BUKIT MERAH", "BUKIT PANJANG", "BUKIT TIMAH",
    "CENTRAL WATER CATCHMENT", "CHANGI", "CHANGI BAY", "CHOA CHU KANG", "CLEMENTI", "DOWNTOWN CORE", "GEYLANG",
    "HOUGANG", "JURONG EAST", "JURONG WEST", "KALLANG", "LIM CHU KANG", "MANDAI", "MARINA EAST", "MARINA SOUTH",
    "MARINE PARADE", "MUSEUM", "NEWTON", "NORTH-EASTERN ISLANDS", "NOVENA", "ORCHARD", "OUTRAM", "PASIR RIS",
    "PAYA LEBAR", "PIONEER", "PUNGGOL", "QUEENSTOWN", "RIVER VALLEY", "ROCHOR", "SELETAR", "SEMBAWANG", "SENGKANG",
    "SERANGOON", "SIMPANG", "SINGAPORE RIVER", "SOUTHERN ISLANDS", "STRAITS VIEW", "SUNGEI KADUT", "TAMPINES",
    "TANGLIN", "TENGAH", "TOA PAYOH", "TUAS", "WESTERN ISLANDS", "WESTERN WATER CATCHMENT", "WOODLANDS", "YISHUN",
}


# =============================================================================
# Logo Detection Patterns
# =============================================================================

LOGO_PATTERNS = ["logo", "brand", "icon", "emblem"]

HEADER_PATTERNS = ["header", "nav", "navbar", "footer", "masthead", "top-bar", "topbar"]

NEGATIVE_PATTERNS = [
    "banner",
    "hero",
    "background",
    "social",
    "facebook",
    "twitter",
    "linkedin",
    "instagram",
    "youtube",
    "ad-",
    "promo",
    "slider",
    "carousel",
    "gallery",
    "thumbnail",
    "avatar",
    "profile",
]

# =============================================================================
# Cloudflare/Bot Protection Detection
# =============================================================================

CLOUDFLARE_INDICATORS = [
    "cloudflare",
    "challenge",
    "ray id",
    "cf-browser-verification",
    "just a moment",
    "checking your browser",
    "enable javascript",
]

BOT_PROTECTION_INDICATORS = [
    "err_blocked",
    "cloudflare",
    "captcha",
    "challenge",
    "forbidden",
    "403",
    "bot",
    "blocked_by_client",
]

# =============================================================================
# LLM Extraction Prompt
# =============================================================================

EXTRACTION_INSTRUCTION = """You are an expert extraction algorithm for Singapore social service schemes.
Extract the requested attributes accurately from the given website text.

For who_is_it_for: select ALL applicable values from the allowed options that describe the target audience.
For what_it_gives: select ALL applicable values from the allowed options that describe the benefits/services provided.
For scheme_type: select ALL applicable values from the allowed options that categorize this scheme.

For agency: extract the organization name that provides this scheme/service.
For search_booster: generate relevant keywords that people might use to search for this scheme (comma-separated).

If a value cannot be determined from the content, return null for that field."""
