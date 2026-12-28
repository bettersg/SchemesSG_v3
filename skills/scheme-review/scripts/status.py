# /// script
# dependencies = ["google-cloud-firestore"]
# ///
"""Read-only: review status of schemeEntries (prod) and key fields of the scheme each produced."""
import sys
from google.cloud import firestore

db = firestore.Client(project="schemessg")
for eid in sys.argv[1:]:
    e = db.collection("schemeEntries").document(eid).get().to_dict() or {}
    sid = e.get("approved_scheme_id")
    s = (db.collection("schemes").document(sid).get().to_dict() if sid else None) or {}
    print(eid, "|", e.get("Status") or "pending", "|", e.get("approved_by") or e.get("rejected_by"), "| scheme:", sid,
          "|", s.get("scheme"), "|", s.get("image"), "|", s.get("planning_area"), "|", s.get("phone"))
