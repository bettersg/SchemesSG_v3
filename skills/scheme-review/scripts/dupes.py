# /// script
# dependencies = ["google-cloud-firestore"]
# ///
"""Read-only: flag live schemes (prod) sharing a link or a near-identical name with each new-scheme proposal."""
import json
import os
import re
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlparse
from google.cloud import firestore

WORK = Path(os.environ.get("SSG_WORK") or Path(__file__).resolve().parents[3] / "data" / "scheme-review")
db = firestore.Client(project="schemessg")
live = [(d.id, d.to_dict()) for d in db.collection("schemes").select(["scheme", "link", "status"]).stream()]


def norm(u):
    p = urlparse(u or "")
    return re.sub(r"^www\.", "", p.netloc) + p.path.rstrip("/")


for f in sorted((WORK / "proposals").glob("*.json")):
    p = json.loads(f.read_text())
    fl = p["fields"]
    if p["type"] != "new":
        continue
    hits = []
    for sid, s in live:
        if s.get("status") == "retired":
            continue
        sim = SequenceMatcher(None, (s.get("scheme") or "").lower(), fl["scheme_name"].lower()).ratio()
        if norm(s.get("link")) == norm(fl["scheme_url"]) or sim > 0.85:
            hits.append(f"{sid} [{s.get('status')}] {s.get('scheme')!r} {s.get('link')} sim={sim:.2f}")
    print(p["entry_id"], fl["scheme_name"], "->", hits or "no duplicate")
