# /// script
# dependencies = ["google-cloud-firestore"]
# ///
"""Read-only: schemeEntries that finished the pipeline and still await review (prod)."""
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

db = firestore.Client(project="schemessg")
rows = []
for d in db.collection("schemeEntries").where(filter=FieldFilter("pipeline_status", "==", "completed")).stream():
    s = d.to_dict()
    if s.get("Status") in ("approved", "rejected"):
        continue
    rows.append((str(s.get("timestamp") or s.get("created_at") or ""), d.id, s.get("typeOfRequest"), s.get("Scheme"),
                 s.get("Link"), s.get("targetSchemeId"), s.get("slack_message_ts")))
for r in sorted(rows):
    print(" | ".join(map(str, r)))
print(len(rows), "pending")
