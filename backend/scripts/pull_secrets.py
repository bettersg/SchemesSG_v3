"""Fill the secret lines of your local env files from Secret Manager, with your own gcloud login.

    uv run python scripts/pull_secrets.py dev    # functions/.env (created from .env.example) and .env.dev
    uv run python scripts/pull_secrets.py prod   # functions/.env.prod, project owners only

bettersg/schemessg-infra declares the secrets and holds their values; this only reads them. It writes
every secret in the project and keeps every other line as it is. It never prints a value.
"""

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


FUNCTIONS = Path(__file__).resolve().parents[1] / "functions"
TARGETS = {"dev": ("schemessg-v3-dev", [".env", ".env.dev"]), "prod": ("schemessg", [".env.prod"])}
KEY_LINE = re.compile(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)")


def quote(value: str) -> str:
    """Double-quote a value so dotenv and the Firebase emulator read it back exactly."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _closes(text: str, q: str) -> bool:
    """Whether text holds an unescaped closing quote q."""
    i = 0
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == q:
            return True
        i += 1
    return False


def merge(text: str, secrets: dict[str, str]) -> str:
    """Set each secret's line (replacing a multi-line quoted value whole), drop repeats, append missing ones."""
    lines, out, written, i = text.splitlines(), [], set(), 0
    while i < len(lines):
        line = lines[i]
        i += 1
        m = KEY_LINE.match(line)
        if not m or m.group(1) not in secrets:
            out.append(line)
            continue
        value = m.group(2)
        if value and value[0] in "\"'" and not _closes(value[1:], value[0]):
            while i < len(lines) and not _closes(lines[i], value[0]):
                i += 1
            i += 1
        name = m.group(1)
        if name not in written:
            out.append(f"{name}={quote(secrets[name])}")
            written.add(name)
    missing = [n for n in secrets if n not in written]
    if missing:
        if out and out[-1].strip():
            out.append("")
        out.append("# From Secret Manager: backend/scripts/pull_secrets.py")
        out += [f"{n}={quote(secrets[n])}" for n in missing]
    return "\n".join(out) + "\n"


def gcloud(*args: str) -> str:
    r = subprocess.run(["gcloud", *args], capture_output=True, text=True)
    if r.returncode != 0:
        detail = (r.stderr.strip().splitlines() or ["no output"])[-1]
        sys.exit(f"gcloud {' '.join(args[:3])} failed: {detail}")
    return r.stdout


def main() -> None:
    parser = argparse.ArgumentParser(description="Fill local env files from Secret Manager.")
    parser.add_argument("env", choices=TARGETS)
    project, files = TARGETS[parser.parse_args().env]

    names = gcloud("secrets", "list", "--project", project, "--format=value(name)").split()
    if not names:
        sys.exit(f"No Secret Manager secrets found in {project}")
    # Read everything before writing anything, so a failure leaves every file untouched.
    secrets, skipped = {}, []
    for n in names:
        r = subprocess.run(
            ["gcloud", "secrets", "versions", "access", "latest", "--secret", n, "--project", project],
            capture_output=True,
            text=True,
        )
        if r.returncode == 0:
            secrets[n] = r.stdout
        elif any(code in r.stderr for code in ("PERMISSION_DENIED", "NOT_FOUND", "FAILED_PRECONDITION")):
            skipped.append(n)  # not granted to you, or no enabled version
        else:
            sys.exit(
                f"gcloud secrets versions access {n} failed: {(r.stderr.strip().splitlines() or ['no output'])[-1]}"
            )
    if skipped:
        print(f"skipped, no access or no value: {', '.join(skipped)}")
    if not secrets:
        sys.exit(f"You can't read any secret in {project}; no file changed")

    for name in files:
        path = FUNCTIONS / name
        if not path.exists() and name != ".env":
            print(f"{name}: not found, skipped")
            continue
        text = merge((path if path.exists() else FUNCTIONS / ".env.example").read_text(), secrets)
        fd, tmp = tempfile.mkstemp(dir=FUNCTIONS, prefix=f".{name}.")  # mode 600
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)
        print(f"{name}: wrote {len(secrets)} secrets ({', '.join(sorted(secrets))})")


if __name__ == "__main__":
    main()
