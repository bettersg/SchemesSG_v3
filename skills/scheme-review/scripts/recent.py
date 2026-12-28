# /// script
# dependencies = ["google-cloud-firestore"]
# ///
"""Read-only: the latest approved schemes (prod), to copy their format and house style."""
import sys
from google.cloud import firestore

db = firestore.Client(project="schemessg")
q = db.collection("schemes").order_by("approved_at", direction=firestore.Query.DESCENDING)
for d in q.limit(int(sys.argv[1]) if len(sys.argv) > 1 else 6).stream():
    s = d.to_dict()
    print("=" * 80, d.id, s.get("approved_at"))
    for k in ["scheme", "agency", "link", "image", "phone", "email", "address", "planning_area",
              "who_is_it_for", "what_it_gives", "scheme_type", "summary"]:
        print(f"{k}: {s.get(k)!r}")
    for k in ["description", "eligibility", "how_to_apply"]:
        print(f"--- {k}:\n{s.get(k)}")
