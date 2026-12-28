# /// script
# dependencies = ["google-cloud-firestore", "requests"]
# ///
"""Read-only: per proposal, what the Slack form pre-fills vs what to enter. Writes $SSG_WORK/prep.json."""
import json
import os
from pathlib import Path
import requests
from google.cloud import firestore

WORK = Path(os.environ.get("SSG_WORK") or Path(__file__).resolve().parents[3] / "data" / "scheme-review")
db = firestore.Client(project="schemessg")


def s(v):
    return ", ".join(v) if isinstance(v, list) else (v or "")


out = {}
for f in sorted((WORK / "proposals").glob("*.json")):
    p = json.loads(f.read_text())
    fl, eid = p["fields"], p["entry_id"]
    e = db.collection("schemeEntries").document(eid).get().to_dict() or {}
    if e.get("Status") in ("approved", "rejected"):
        continue
    llm = e.get("llm_fields") or {}
    pre = {"scheme_name": e.get("scheme_name") or e.get("Scheme"), "scheme_url": e.get("scheme_url") or e.get("Link"),
           "agency": s(llm.get("agency")), "image_url": e.get("logo_url") or "", "address": s(llm.get("address")),
           "phone": s(llm.get("phone")), "email": s(llm.get("email")), "planning_area": s(e.get("planning_area"))}
    cats = {}
    for k in ["who_is_it_for", "what_it_gives", "scheme_type"]:
        a, b = llm.get(k) or [], fl[k] or []
        a = a if isinstance(a, list) else [x.strip() for x in a.split(",")]
        cats[k] = {"remove": [x for x in a if x not in b], "add": [x for x in b if x not in a]}
    # shortcut: a plain GET only hints at reachability; Slack's own fetcher decides, so Preview Image is the real test.
    try:
        r = requests.get(fl["image_url"], timeout=15)
        img = f"{r.status_code} {r.headers.get('content-type', '')[:20]}"
    except Exception as ex:
        img = f"ERR {ex.__class__.__name__}"
    out[eid] = {"type": p["type"], "verdict": p["verdict"], "ts": e.get("slack_message_ts"), "img": img,
                "diff": {k: fl[k] for k in pre if (pre[k] or "") != (fl[k] or "")}, "cats": cats}
(WORK / "prep.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
for eid, o in out.items():
    print(f"{eid} {o['type']:6} {o['verdict']:7} img[{o['img']}] change={list(o['diff'])}")
    for k, c in o["cats"].items():
        if c["remove"] or c["add"]:
            print(f"    {k}: -{c['remove']} +{c['add']}")
