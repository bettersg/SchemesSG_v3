"""Run the local Compose stack with development Firebase configuration."""

import argparse
import json
import os
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ("docker", "compose", "-f", str(ROOT / "compose.dev-smoke.yml"))
DEV_PROJECT = "schemessg-v3-dev"


def check_project() -> None:
    try:
        # Use the same env-file parsing and overrides as `compose up`.
        config = subprocess.check_output(
            (*COMPOSE, "config", "--format", "json"), stderr=subprocess.DEVNULL
        )
        services = json.loads(config)["services"]
    except FileNotFoundError:
        raise SystemExit("Install Docker with Compose before starting the development stack.")
    except (subprocess.CalledProcessError, ValueError, KeyError):
        raise SystemExit(
            "Could not resolve the Compose config. Check Docker Compose and run the development setup in the README."
        )

    for service, key in (
        ("backend", "FB_PROJECT_ID"),
        ("scheme-processor", "FB_PROJECT_ID"),
        ("frontend", "NEXT_PUBLIC_FIREBASE_PROJECT_ID"),
    ):
        if services[service]["environment"].get(key) != DEV_PROJECT:
            raise SystemExit(
                f"{service} requires {key}={DEV_PROJECT}. Run the development setup in the README."
            )

    backend = services["backend"]
    credential_target = backend["environment"]["GOOGLE_APPLICATION_CREDENTIALS"]
    credential_source = next(
        (volume["source"] for volume in backend["volumes"] if volume["target"] == credential_target),
        None,
    )
    if credential_source is None:
        raise SystemExit("The Compose config needs a mounted Firebase credential.")
    try:
        credential = json.loads(Path(credential_source).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SystemExit("Could not read the Firebase credential. Run the development setup in the README.")
    if not isinstance(credential, dict) or credential.get("project_id") != DEV_PROJECT:
        raise SystemExit(
            f"The Firebase credential must belong to {DEV_PROJECT}. Run the development setup in the README."
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("up", "down", "check"))
    action = parser.parse_args().action
    if action != "down":
        check_project()
    if action == "up":
        os.execvp(COMPOSE[0], (*COMPOSE, "up", "--build", "--wait", "--wait-timeout", "240"))
    if action == "down":
        os.execvp(COMPOSE[0], (*COMPOSE, "down"))


if __name__ == "__main__":
    main()
