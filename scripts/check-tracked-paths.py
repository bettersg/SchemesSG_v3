"""Reject tracked paths reserved for local credentials, exports, or alternate lockfiles."""

import os
from pathlib import Path, PurePosixPath
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LOCAL_DATA_DIRECTORIES = (
    "data/",
    "backend/firestore-backup/",
    "backend/functions/reports/",
)
LOCAL_DATA_FILES = {"backend/dev_schemes_data.json", "backend/prod_schemes_data.json"}
ALTERNATE_FRONTEND_LOCKFILES = {"bun.lock", "bun.lockb", "pnpm-lock.yaml", "yarn.lock"}


def forbidden_path(path):
    name = PurePosixPath(path).name.lower()
    if ".env" in name and name != ".env.example":
        return True
    if ("creds" in name and name.endswith(".json")) or name == "google_sheets_credentials.json" or name.endswith(".pem"):
        return True
    if path.startswith(LOCAL_DATA_DIRECTORIES) or path in LOCAL_DATA_FILES:
        return True
    if path.startswith("frontend/") and name in ALTERNATE_FRONTEND_LOCKFILES:
        return True
    return False


def main():
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT)
    paths = (os.fsdecode(path) for path in tracked.split(b"\0") if path)
    rejected = [path for path in paths if forbidden_path(path)]
    if rejected:
        print("Remove local credentials, exports, or alternate frontend lockfiles from the index:", file=sys.stderr)
        for path in rejected:
            print(f"  {path!r}", file=sys.stderr)
    return bool(rejected)


if __name__ == "__main__":
    sys.exit(main())
