"""Fill local env files from Secret Manager, with your own gcloud login.

    uv run python scripts/pull_secrets.py dev    # backend config and secrets, frontend config
    uv run python scripts/pull_secrets.py dev --docker  # also prepare the local Firebase credential
    uv run python scripts/pull_secrets.py prod   # secrets in functions/.env.prod, project owners only

CI uses --deploy with dev or prod to render one consumer's config and masks its values in GitHub Actions.
scheme-processor/deploy.sh uses --deploy processor --out FILE for the service's env vars file.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Set
from pathlib import Path

from app_config import APP_CONFIG_SECRET, FUNCTIONS_OPTIONAL, PROCESSOR_ONLY, parse_app_config


FUNCTIONS = Path(__file__).resolve().parents[1] / "functions"
FRONTEND = FUNCTIONS.parents[1] / "frontend"
TARGETS = {"dev": ("schemessg-v3-dev", [".env", ".env.dev"]), "prod": ("schemessg", [".env.prod"])}
KEY_LINE = re.compile(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)")


def quote(value: str) -> str:
    """Double-quote a value so dotenv and the Firebase emulator read it back exactly."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r") + '"'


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


def merge(text: str, secrets: dict[str, str], *, remove: Set[str] = frozenset()) -> str:
    """Set managed values and drop obsolete keys. Treat multiline quoted values as one assignment."""
    lines, out, written, i = text.split("\n"), [], set(), 0
    if lines and lines[-1] == "":
        lines.pop()
    while i < len(lines):
        line = lines[i]
        i += 1
        m = KEY_LINE.match(line)
        if not m:
            out.append(line)
            continue
        name, value, block = m.group(1), m.group(2), [line]
        if value and value[0] in "\"'" and not _closes(value[1:], value[0]):
            while i < len(lines):
                block.append(lines[i])
                i += 1
                if _closes(block[-1], value[0]):
                    break
        if name not in secrets:
            if name not in remove:
                out += block
            continue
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


def access_secret(project: str, name: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["gcloud", "secrets", "versions", "access", "latest", "--secret", name, "--project", project],
        capture_output=True,  # bytes: text mode would turn CR and CRLF into LF
    )


def read_config(project: str) -> tuple[dict[str, str], dict[str, str]]:
    result = access_secret(project, APP_CONFIG_SECRET)
    if result.returncode:
        sys.exit(f"Could not read {APP_CONFIG_SECRET} in {project}; check access and the enabled version.")
    try:
        return parse_app_config(result.stdout, project)
    except ValueError as error:
        sys.exit(f"Invalid {APP_CONFIG_SECRET} in {project}: {error}")


def write_private_file(path: Path, text: str) -> None:
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(text)
        os.replace(temp_name, path)
    finally:
        Path(temp_name).unlink(missing_ok=True)


def mask_ci_config(config: dict[str, str]) -> None:
    if os.environ.get("GITHUB_ACTIONS") == "true":
        for value in sorted(set(config.values()) - {""}):
            print("::add-mask::" + value.replace("%", "%25"))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Fill env files from Secret Manager.")
    parser.add_argument("env", choices=TARGETS)
    parser.add_argument("--deploy", choices=("functions", "frontend", "processor"), help="render config for a deployment")
    parser.add_argument("--out", type=Path, help="with --deploy processor: the Cloud Run env vars file to write")
    parser.add_argument("--docker", action="store_true", help="also generate the local development Firebase credential")
    args = parser.parse_args(argv)
    if args.docker and (args.env != "dev" or args.deploy):
        parser.error("--docker is only for local dev")
    if (args.deploy == "processor") != bool(args.out):
        parser.error("--out goes with --deploy processor, and only with it")
    project, files = TARGETS[args.env]
    backend, frontend = read_config(project) if args.env == "dev" or args.deploy else ({}, {})
    if args.deploy == "functions":
        functions = {key: value for key, value in backend.items() if key not in PROCESSOR_ONLY}
        mask_ci_config(functions)
        write_private_file(FUNCTIONS / ".env", merge("", functions))
        return
    if args.deploy == "processor":
        # Never send a Secret Manager name as a plain env var (Cloud Run also rejects a name set as both).
        # Fail closed: without the list, a config key that became a secret would go out in plain text.
        names = set(gcloud("secrets", "list", "--project", project, "--format=value(name)").split())
        if not names:
            sys.exit(f"Could not list Secret Manager secrets in {project}")
        processor = {key: value for key, value in backend.items() if key not in names}
        mask_ci_config(processor)
        write_private_file(args.out, json.dumps(processor, indent=2) + "\n")  # JSON is YAML, for --env-vars-file
        return
    if args.deploy == "frontend":
        github_env = os.environ.get("GITHUB_ENV")
        if not github_env:
            parser.error("--deploy frontend requires GITHUB_ENV")
        mask_ci_config(frontend)
        with Path(github_env).open("a", encoding="utf-8") as file:
            file.writelines(f"{key}={value}\n" for key, value in frontend.items())
        return

    names = [
        name for name in gcloud("secrets", "list", "--project", project, "--format=value(name)").split()
        if name != APP_CONFIG_SECRET
    ]
    if not names:
        sys.exit(f"No Secret Manager secrets found in {project}")
    # Read everything before writing anything, so a failure leaves every file untouched.
    secrets, skipped, unsafe = {}, [], []
    for n in names:
        r = access_secret(project, n)
        err = r.stderr.decode(errors="replace")
        if r.returncode == 0:
            value = r.stdout.decode()
            if "${" in value:
                unsafe.append(n)  # dotenv would expand it; set this one by hand, single-quoted
            else:
                secrets[n] = value
        elif any(code in err for code in ("PERMISSION_DENIED", "NOT_FOUND", "FAILED_PRECONDITION")):
            skipped.append(n)  # not granted to you, or no enabled version
        else:
            sys.exit(f"gcloud secrets versions access {n} failed: {(err.strip().splitlines() or ['no output'])[-1]}")
    if skipped:
        print(f"skipped, no access or no value: {', '.join(skipped)}")
    if unsafe:
        print(
            f"skipped, value contains '${{' that dotenv would expand (set by hand, single-quoted): {', '.join(unsafe)}"
        )
    if not secrets:
        sys.exit(f"You can't read any secret in {project}; no file changed")

    settings = backend | secrets
    remove = {APP_CONFIG_SECRET}
    if args.env == "dev":
        remove.update(FUNCTIONS_OPTIONAL - settings.keys())

    pending = {}
    if args.docker:
        if backend["FB_TYPE"] != "service_account" or not secrets.get("FB_PRIVATE_KEY"):
            sys.exit("Docker setup requires a readable development Firebase service account key.")
        credential = {
            field.lower(): backend[f"FB_{field}"]
            for field in (
                "TYPE", "PROJECT_ID", "PRIVATE_KEY_ID", "CLIENT_EMAIL", "CLIENT_ID",
                "AUTH_URI", "TOKEN_URI", "AUTH_PROVIDER_X509_CERT_URL",
                "CLIENT_X509_CERT_URL", "UNIVERSE_DOMAIN",
            )
        }
        credential["private_key"] = secrets["FB_PRIVATE_KEY"].replace("\\n", "\n")
        pending[FUNCTIONS / "creds.json"] = json.dumps(credential, indent=2) + "\n"
    for name in files:
        path = FUNCTIONS / name
        if not path.exists() and name != ".env":
            print(f"{name}: not found, skipped")
            continue
        source = path if path.exists() else FUNCTIONS / ".env.example"
        pending[path] = merge(source.read_text(encoding="utf-8"), settings, remove=remove)
    if frontend:
        path = FRONTEND / ".env.local"
        pending[path] = merge(path.read_text(encoding="utf-8") if path.exists() else "", frontend)
    for path, text in pending.items():
        write_private_file(path, text)
        print(f"{path.parent.name}/{path.name}: updated from Secret Manager")


if __name__ == "__main__":
    main()
