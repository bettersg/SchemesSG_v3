"""What's new: plain-language app updates and recently added schemes.

- `scheduled_whats_new_sync` (daily) has the LLM rewrite each new GitHub release's
  developer notes into short entries in the site's four languages for visitors, stored in
  Firestore `whatsNew/{tag}`. A release with nothing visitors would notice is stored
  with no entries, so it is never sent to the LLM again.
- `whats_new` (GET, public) returns those updates and the schemes added in the last
  `NEW_SCHEME_DAYS` days, each dated by the weekly reindex that made it searchable.

Run the sync locally with:
    uv run python -c "from whats_new.whats_new import sync_whats_new_core; sync_whats_new_core()"
"""

import html
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Literal

import requests
from fb_manager.firebaseManager import get_firestore_client
from firebase_functions import https_fn, options, scheduler_fn
from google.cloud.firestore_v1 import FieldFilter, Query
from integrations.llm_manager import LLMManager
from loguru import logger
from pydantic import BaseModel, Field
from utils.cors_config import get_cors_headers, handle_cors_preflight
from utils.json_utils import safe_json_dumps
from utils.runtime_secrets import RUNTIME_SECRETS
from utils.scheme_lifecycle import NON_SEARCHABLE_STATUSES


# The Atom feed, not the REST API: the API allows 60 anonymous calls an hour per IP, and
# Cloud Functions share their egress IPs. The feed lists the 10 latest published releases.
RELEASES_FEED = "https://github.com/bettersg/SchemesSG_v3/releases.atom"
ATOM = {"a": "http://www.w3.org/2005/Atom"}
COLLECTION = "whatsNew"
MODEL_NAME = "gpt-6-luna"
MAX_ENTRIES = 5
MAX_UPDATES = 20
# About eight weekly updates: the page shows four, the rest behind "Show earlier updates".
NEW_SCHEME_DAYS = 60
# shortcut: a safety cap well above two months of additions (about 20 a week); lower DAYS if it ever binds.
NEW_SCHEME_LIMIT = 300
# Public fields only: scheme docs also hold reviewer emails and scraped page text.
NEW_SCHEME_FIELDS = ["scheme", "agency", "summary", "scheme_type", "created_at", "status"]
# Search reads this collection, and only the reindex job writes it (utils/reindex_embeddings.py).
EMBEDDINGS = "schemes_embeddings"

PROMPT = """You write the "What's new" page for Schemes.sg, a website that helps people in \
Singapore find government and community support schemes. Readers are members of the public, \
often in a stressful moment and reading on a phone, and the social workers who help them.

You get one release's developer notes. Keep only changes a visitor would notice on the website: \
new features, visible improvements, and fixed problems they might have hit. Leave out tests, \
scripts, tooling, data pipelines, admin and reviewer workflows, Slack, Notion, the partner API, \
infrastructure and refactors. Merge related changes into one entry. Return at most 5 entries, \
and an empty list when nothing is visible to visitors.

For each entry, give a short title (under 8 words) and one or two plain sentences on what \
changed for the visitor. Use everyday words a 12-year-old understands. No jargon, hype, \
exclamation marks, emoji or em dashes. Never call people "beneficiaries" or "those in need". \
Do not add details the notes do not support. Set kind to new, improved or fixed. Write each \
text in English (en), Simplified Chinese (zh), Malay (ms) and Tamil (ta), matching the site's \
words for a scheme: 援助计划, skim, திட்டம். Use each language's own punctuation. In refs, \
list at most 3 pull request or issue numbers the notes cite for that entry, as #N; never \
invent one, and leave refs empty when the notes cite none."""


class LocalizedText(BaseModel):
    en: str
    zh: str
    ms: str
    ta: str


class Entry(BaseModel):
    kind: Literal["new", "improved", "fixed"]
    title: LocalizedText
    body: LocalizedText
    refs: list[int] = Field(
        description="Pull request or issue numbers (N in #N) the notes cite for this entry; empty if none"
    )


class Entries(BaseModel):
    entries: list[Entry]


def _fetch_releases() -> list[dict]:
    """Latest releases as {tag, published_at, notes}, notes as plain text."""
    response = requests.get(RELEASES_FEED, timeout=10)
    response.raise_for_status()
    releases = []
    for entry in ET.fromstring(response.content).findall("a:entry", ATOM):
        text = html.unescape(re.sub(r"<[^>]+>", "\n", entry.findtext("a:content", "", ATOM)))
        releases.append(
            {
                # The id ends in the tag; the title is the release name, which can differ.
                "tag": entry.findtext("a:id", "", ATOM).rsplit("/", 1)[-1],
                "published_at": entry.findtext("a:updated", namespaces=ATOM),
                "notes": "\n".join(line.strip() for line in text.splitlines() if line.strip()),
            }
        )
    return releases


def _rewrite(notes: str) -> list[dict]:
    llm = LLMManager(MODEL_NAME).get_llm().with_structured_output(Entries)
    result = llm.invoke([("system", PROMPT), ("user", notes)])
    entries = [entry.model_dump() for entry in result.entries[:MAX_ENTRIES]]
    for entry in entries:
        # A ref becomes a public link, so keep only numbers the notes really contain.
        entry["refs"] = [n for n in entry["refs"] if re.search(rf"#{n}(?!\d)", notes)][:3]
    return entries


def sync_whats_new_core() -> int:
    """Store plain-language entries for every release not yet in Firestore. Returns how many were stored."""
    collection = get_firestore_client().collection(COLLECTION)
    stored = 0
    for release in _fetch_releases():
        tag = release["tag"]
        doc = collection.document(tag)
        if doc.get().exists:
            continue
        try:
            entries = _rewrite(release["notes"])
        except Exception:
            # Left unstored, so tomorrow's run tries this release again.
            logger.exception(f"Could not rewrite release {tag}")
            continue
        doc.set(
            {
                "tag": tag,
                "published_at": release["published_at"],
                # When visitors could first see it: the unread dot compares against this, not the release time.
                "added_at": datetime.now(timezone.utc).isoformat(),
                "entries": entries,
            }
        )
        stored += 1
    logger.info(f"What's new sync stored {stored} release(s)")
    return stored


@scheduler_fn.on_schedule(
    schedule="0 10 * * *",  # 10am every day
    timezone=scheduler_fn.Timezone("Asia/Singapore"),
    region="asia-southeast1",
    memory=options.MemoryOption.MB_512,
    timeout_sec=300,
    retry_count=1,
    secrets=RUNTIME_SECRETS,
)
def scheduled_whats_new_sync(event: scheduler_fn.ScheduledEvent) -> None:
    sync_whats_new_core()


def _recent_schemes(db) -> list[dict]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=NEW_SCHEME_DAYS)
    docs = (
        db.collection("schemes")
        .where(filter=FieldFilter("created_at", ">=", cutoff))
        .order_by("created_at", direction=Query.DESCENDING)
        .select(NEW_SCHEME_FIELDS)
        .limit(NEW_SCHEME_LIMIT)
        .stream()
    )
    candidates = []
    for doc in docs:
        data = doc.to_dict()
        if data.pop("status", None) in NON_SEARCHABLE_STATUSES:
            continue
        candidates.append({"scheme_id": doc.id, **data})

    # An approved scheme is searchable only once the reindex job writes its embedding, so the
    # embedding's create_time is the date of the run that added it. Not indexed yet: wait.
    refs = [db.collection(EMBEDDINGS).document(s["scheme_id"]) for s in candidates]
    indexed = {snap.id: snap.create_time for snap in db.get_all(refs, field_paths=[]) if snap.exists} if refs else {}
    schemes = [{**s, "added_on": indexed[s["scheme_id"]]} for s in candidates if s["scheme_id"] in indexed]
    schemes.sort(key=lambda s: s["added_on"], reverse=True)
    return schemes[:NEW_SCHEME_LIMIT]


def _schemes_updated_at(db):
    """When the last reindex ran: it rewrites every embedding, so any one carries that time."""
    sample = next(db.collection(EMBEDDINGS).select([]).limit(1).stream(), None)
    return sample.update_time if sample else None


def _recent_updates(db) -> list[dict]:
    # shortcut: streams every release doc (a few a month); add order_by + limit past a few hundred.
    updates = [doc.to_dict() for doc in db.collection(COLLECTION).stream()]
    updates = [u for u in updates if u.get("entries")]
    updates.sort(key=lambda u: u["published_at"], reverse=True)
    return updates[:MAX_UPDATES]


@https_fn.on_request(region="asia-southeast1", memory=options.MemoryOption.GB_1, secrets=RUNTIME_SECRETS)
def whats_new(req: https_fn.Request) -> https_fn.Response:
    """Public: the same release notes and scheme names every visitor can already see."""
    if req.method == "OPTIONS":
        return handle_cors_preflight(req, allowed_methods="GET, OPTIONS")

    headers = get_cors_headers(req)
    if req.method != "GET":
        return https_fn.Response(
            response=json.dumps({"error": "Invalid request method; only GET is supported"}),
            status=405,
            mimetype="application/json",
            headers=headers,
        )

    if req.args.get("is_warmup", "false").lower() == "true":
        return https_fn.Response(
            response=json.dumps({"message": "Warmup request received"}),
            status=200,
            mimetype="application/json",
            headers=headers,
        )

    try:
        db = get_firestore_client()
        payload = {
            "updates": _recent_updates(db),
            "new_schemes": _recent_schemes(db),
            "schemes_updated_at": _schemes_updated_at(db),
        }
    except Exception:
        logger.exception("Unable to read what's new from Firestore")
        return https_fn.Response(
            response=json.dumps({"error": "Internal server error"}),
            status=500,
            mimetype="application/json",
            headers=headers,
        )

    return https_fn.Response(
        response=safe_json_dumps(payload),
        status=200,
        mimetype="application/json",
        # Changes at most daily, so browsers can reuse it across page views.
        # Vary: the allowed origin is echoed back, so a shared cache must key on it.
        headers={**headers, "Cache-Control": "public, max-age=3600", "Vary": "Origin"},
    )
