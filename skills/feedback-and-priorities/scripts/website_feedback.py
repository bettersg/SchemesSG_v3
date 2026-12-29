# /// script
# requires-python = ">=3.11"
# dependencies = ["google-cloud-firestore", "tzdata; sys_platform == 'win32'"]
# ///
"""Print website feedback sent on or after a date, contact details masked. Reads production, never writes.

Usage: uv run --script website_feedback.py YYYY-MM-DD
       uv run --script website_feedback.py --self-check
Uses the signed-in gcloud account, which needs read access to production. Only feedbackText and timestamp are requested, never names or emails.
Dates are Singapore dates. Masking is a safety net, not a guarantee: names in the text stay.
"""
import json
import re
import shutil
import subprocess
import sys
from datetime import date
from zoneinfo import ZoneInfo

MASKS = (
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[email]"),
    (re.compile(r"\b[STFGM]\d{7}[A-Z]\b", re.I), "[id number]"),
    (re.compile(r"(?:\+?65[\s-]?)?\b[3689]\d{3}[\s-]?\d{4}\b"), "[phone]"),
)


def mask(text):
    for pattern, label in MASKS:
        text = pattern.sub(label, text)
    return " ".join(text.split())


def self_check():
    got = mask("Mail a.b+c@x.com.sg or +65 9123 4567,\n 61234567. NRIC s1234567d. Pay $1100, postal 560123, id 6t85QCak")
    assert got == "Mail [email] or [phone], [phone]. NRIC [id number]. Pay $1100, postal 560123, id 6t85QCak", got
    print("self-check passed")


def main(since):
    from google.api_core.exceptions import PermissionDenied
    from google.cloud import firestore
    from google.oauth2.credentials import Credentials

    gcloud = shutil.which("gcloud")
    if not gcloud:
        sys.exit("Google Cloud CLI not found. Install it from https://cloud.google.com/sdk/docs/install, then run: gcloud auth login")
    login = subprocess.run([gcloud, "auth", "print-access-token"], capture_output=True, text=True)
    if login.returncode:
        sys.exit("Not signed in to Google, or the login expired. Run: gcloud auth login")
    db = firestore.Client(project="schemessg", credentials=Credentials(login.stdout.strip()))
    try:
        docs = list(db.collection("userFeedback").select(["feedbackText", "timestamp"]).stream())
    except PermissionDenied:
        sys.exit("This Google account can't read production feedback. Ask a maintainer to run the import, or to give you "
                 "the Cloud Datastore Viewer role on the schemessg project.")
    rows, skipped = [], 0
    for doc in docs:
        data = doc.to_dict()
        if not data.get("timestamp") or not isinstance(data.get("feedbackText"), str):  # the API stores any non-empty value
            skipped += 1
            continue
        day = data["timestamp"].astimezone(ZoneInfo("Asia/Singapore")).date()
        if day >= since:
            rows.append({"date": day.isoformat(), "text": mask(data["feedbackText"])})
    for row in sorted(rows, key=lambda r: r["date"]):
        print(json.dumps(row, ensure_ascii=False))
    print(f"{len(rows)} message(s) since {since}; {skipped} skipped with no date or text", file=sys.stderr)


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-check"]:
        self_check()
    elif len(sys.argv) == 2:
        try:
            since = date.fromisoformat(sys.argv[1])
        except ValueError:
            sys.exit(f"Not a date: {sys.argv[1]}. Use YYYY-MM-DD")
        sys.stdout.reconfigure(encoding="utf-8")
        main(since)
    else:
        sys.exit(__doc__)
