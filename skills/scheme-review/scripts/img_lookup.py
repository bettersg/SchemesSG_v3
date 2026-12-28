# /// script
# dependencies = ["google-cloud-firestore"]
# ///
"""Read-only: logo URLs already used by live schemes whose agency or name contains a term (prod)."""
import sys
from google.cloud import firestore

db = firestore.Client(project="schemessg")
term, seen = sys.argv[1].lower(), set()
for d in db.collection("schemes").select(["scheme", "agency", "image", "status"]).stream():
    s = d.to_dict()
    if term in f"{s.get('agency')} {s.get('scheme')}".lower() and s.get("image") not in seen:
        seen.add(s.get("image"))
        print(s.get("status"), "|", s.get("agency"), "|", s.get("image"))
