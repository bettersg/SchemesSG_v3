"""Export Schemes.sg usage data from Firestore (read-only) into flat CSV files.

Writes to a data directory OUTSIDE the repo (default ~/schemes-analytics-data/raw).
The files hold free-text queries, so they never go into git and are never shown
verbatim in the dashboard.

Usage:
    uv run --extra export python -m schemes_analytics.export \
        --creds ../prod-creds.json --project schemessg --out ~/schemes-analytics-data/raw

Collections read:
    userQuery    one doc per legacy search (until Jun 2026)
    llmQuery     one doc per search the v4 agent ran (from Jun 2026)
    chatHistory  one doc per chat session; two storage schemas:
                 - legacy: `messages` list on the root doc (until Jun 2026)
                 - v4: root holds `latest_checkpoint_id`; messages live in
                   chatHistory/{id}/checkpoints/{latest_checkpoint_id}.messages
    schemes      the catalogue (all statuses, so old scheme_ids still resolve)
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

TOP_K = 5


def _client(creds: str, project: str):
    from google.cloud import firestore
    from google.oauth2 import service_account

    credentials = service_account.Credentials.from_service_account_file(creds)
    return firestore.Client(project=project, credentials=credentials)


def _write(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    print(f"wrote {len(rows):>6} rows -> {path}")


def _rec_fields(item: dict, source: str) -> dict:
    """Normalise one recommended scheme across the two response shapes."""
    if source == "userQuery":
        score = item.get("Similarity")
        agency = item.get("Agency")
    else:
        score = item.get("vec_similarity_score")
        agency = item.get("agency")
    return {"scheme_id": item.get("scheme_id") or "", "agency": agency or "", "score": score}


def export_searches(db, source: str) -> tuple[list[dict], list[dict]]:
    searches, recs = [], []
    stream = db.collection(source).select(["query_timestamp", "query_text", "session_id", "schemes_response"]).stream()
    for doc in stream:
        x = doc.to_dict()
        response = x.get("schemes_response") or []
        top = [_rec_fields(item, source) for item in response[:TOP_K] if isinstance(item, dict)]
        searches.append(
            {
                "id": doc.id,
                "source": source,
                "ts": x.get("query_timestamp") or "",
                "session_id": x.get("session_id") or "",
                "query_text": (x.get("query_text") or "").strip(),
                "n_results": len(response),
                "top1_score": top[0]["score"] if top else "",
            }
        )
        for rank, rec in enumerate(top, start=1):
            recs.append({"search_id": doc.id, "source": source, "rank": rank, **rec})
    return searches, recs


def _summarise_messages(messages: list) -> dict:
    users = [m for m in messages if isinstance(m, dict) and m.get("role") == "user"]
    tools: Counter[str] = Counter()
    for m in messages:
        if not isinstance(m, dict):
            continue
        for call in m.get("tool_calls") or []:
            name = (call.get("name") or (call.get("function") or {}).get("name")) if isinstance(call, dict) else None
            # "page_" is the scheme a visitor came from, put in the chat for the agent to read.
            if name and not str(call.get("id") or "").startswith("page_"):
                tools[name] += 1
    texts = [str(m.get("content") or "").strip() for m in users]
    return {
        "n_user": len(users),
        "n_assistant": sum(1 for m in messages if isinstance(m, dict) and m.get("role") == "assistant"),
        "first_user_text": texts[0] if texts else "",
        "user_texts_json": json.dumps(texts, ensure_ascii=False),
        "tools": "|".join(f"{k}:{v}" for k, v in sorted(tools.items())),
    }


def export_chats(db) -> list[dict]:
    rows = []
    for doc in db.collection("chatHistory").stream():
        x = doc.to_dict()
        if x.get("latest_checkpoint_id"):
            ck = doc.reference.collection("checkpoints").document(x["latest_checkpoint_id"]).get().to_dict() or {}
            messages, schema = ck.get("messages") or [], "checkpoint"
        else:
            messages, schema = x.get("messages") or [], "legacy"
        rows.append({"id": doc.id, "ts": x.get("last_updated") or "", "schema": schema, **_summarise_messages(messages)})
    return rows


def export_schemes(db) -> list[dict]:
    rows = []
    for doc in db.collection("schemes").stream():
        x = doc.to_dict()
        rows.append(
            {
                "id": doc.id,
                "scheme": x.get("scheme") or "",
                "agency": x.get("agency") or "",
                "status": x.get("status") or "active",
                "scheme_type": "|".join(x.get("scheme_type") or []),
                "who_is_it_for": "|".join(x.get("who_is_it_for") or []),
                "planning_area": x.get("planning_area") or "",
                "service_area": x.get("service_area") or "",
                "has_address": bool(x.get("address")),
                "created_at": x.get("created_at") or x.get("approved_at") or "",
            }
        )
    return rows


SEARCH_FIELDS = ["id", "source", "ts", "session_id", "query_text", "n_results", "top1_score"]
REC_FIELDS = ["search_id", "source", "rank", "scheme_id", "agency", "score"]
CHAT_FIELDS = ["id", "ts", "schema", "n_user", "n_assistant", "first_user_text", "user_texts_json", "tools"]
SCHEME_FIELDS = [
    "id",
    "scheme",
    "agency",
    "status",
    "scheme_type",
    "who_is_it_for",
    "planning_area",
    "service_area",
    "has_address",
    "created_at",
]


REPO_ROOT = Path(__file__).resolve().parents[2]


def inside_repo(out: Path, root: Path = REPO_ROOT) -> bool:
    """True for the repo root itself and anything under it."""
    return out.expanduser().resolve().is_relative_to(root.resolve())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--creds", required=True, help="service-account JSON with Firestore read access")
    parser.add_argument("--project", default="schemessg")
    parser.add_argument("--out", default=str(Path.home() / "schemes-analytics-data" / "raw"))
    args = parser.parse_args()

    out = Path(args.out).expanduser()
    if inside_repo(out):
        raise SystemExit("Refusing to write usage data inside the repository. Choose a folder outside it.")

    db = _client(args.creds, args.project)
    searches, recs = [], []
    for source in ("userQuery", "llmQuery"):
        s, r = export_searches(db, source)
        searches += s
        recs += r
    _write(out / "searches.csv", searches, SEARCH_FIELDS)
    _write(out / "recommendations.csv", recs, REC_FIELDS)
    _write(out / "chats.csv", export_chats(db), CHAT_FIELDS)
    _write(out / "schemes.csv", export_schemes(db), SCHEME_FIELDS)


if __name__ == "__main__":
    main()
