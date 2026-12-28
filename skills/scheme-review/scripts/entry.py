# /// script
# dependencies = ["google-cloud-firestore"]
# ///
"""Read-only: one schemeEntries doc (prod) plus the live scheme an update targets."""
import json
import sys
from google.cloud import firestore

db = firestore.Client(project="schemessg")
e = db.collection("schemeEntries").document(sys.argv[1]).get().to_dict() or {}
print(json.dumps({k: v for k, v in e.items() if k != "scraped_text"}, default=str, indent=1, ensure_ascii=False)[:6000])
if t := e.get("targetSchemeId"):
    s = db.collection("schemes").document(t).get().to_dict() or {}
    keys = ["scheme", "agency", "link", "status", "status_reason", "image", "phone", "email", "address",
            "planning_area", "description", "eligibility", "how_to_apply", "link_check_error"]
    print("#### TARGET", t)
    print(json.dumps({k: s.get(k) for k in keys}, default=str, indent=1, ensure_ascii=False))
