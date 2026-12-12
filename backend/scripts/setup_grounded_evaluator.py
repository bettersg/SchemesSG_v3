"""Register the `grounded` LLM-as-judge evaluator and its trace rule in Langfuse.

The judge prompt lives in grounded_judge_prompt.md next to this script, so changes to
it go through review. Rerunning updates the evaluator in place; Langfuse versions it,
and the rule always uses the latest version. An existing rule is left alone.

Prerequisite: an Azure OpenAI LLM connection in the Langfuse project (Settings > LLM
Connections). Pass its provider name with --provider.

Dry run (default) prints the requests. --apply sends them:
    cd backend
    uv run --with python-dotenv --with requests scripts/setup_grounded_evaluator.py \\
        --env-file functions/.env --environment production --provider azure --apply
"""

import argparse
import json
from pathlib import Path

import requests
from dotenv import dotenv_values


EVALUATOR_NAME = "grounded"
TRACE_NAME = "schemes-agent"  # set by agent/engine.py through Langfuse metadata
PROMPT_FILE = Path(__file__).with_name("grounded_judge_prompt.md")


def evaluator_definition(provider: str, model: str) -> dict:
    system, user = PROMPT_FILE.read_text().split("\n---\n", 1)
    return {
        "name": EVALUATOR_NAME,
        "type": "llm_as_judge",
        "description": "Is the last answer grounded in what the tools returned? See backend/scripts/grounded_judge_prompt.md.",
        "prompt": [{"role": "system", "content": system.strip()}, {"role": "user", "content": user.strip()}],
        "modelConfig": {"provider": provider, "model": model},
        "variableMapping": [{"variable": "messages", "source": "threads", "jsonPath": "$[0].messages"}],
        "outputDefinition": {"dataType": "BOOLEAN"},
    }


def rule_definition(evaluator_id: str, environment: str) -> dict:
    return {
        "name": f"{EVALUATOR_NAME}: {TRACE_NAME} ({environment})",
        "target": "trace",
        "enabled": True,
        "filter": [
            {"type": "stringOptions", "column": "traceName", "operator": "any of", "value": [TRACE_NAME]},
            {"type": "stringOptions", "column": "environment", "operator": "any of", "value": [environment]},
        ],
        "evaluatorAssignments": [{"evaluatorId": evaluator_id}],
    }


def list_all(session: requests.Session, url: str, **params) -> list[dict]:
    items, cursor = [], None
    while True:
        response = session.get(
            url, params={**params, "limit": 100, **({"cursor": cursor} if cursor else {})}, timeout=30
        )
        response.raise_for_status()
        body = response.json()
        items += body.get("data", [])
        cursor = (body.get("meta") or {}).get("cursor")
        if not cursor:
            return items


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--env-file", required=True, help="File with LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_BASE_URL"
    )
    parser.add_argument("--environment", required=True, choices=["production", "development"])
    parser.add_argument("--provider", required=True, help="Provider name of the Langfuse LLM connection")
    parser.add_argument("--model", default="gpt-6-luna", help="Azure deployment name of the judge model")
    parser.add_argument("--apply", action="store_true", help="Send the requests instead of printing them")
    args = parser.parse_args()

    env = dotenv_values(args.env_file)
    base = f"{env['LANGFUSE_BASE_URL'].rstrip('/')}/api/public/v2"
    session = requests.Session()
    session.auth = (env["LANGFUSE_PUBLIC_KEY"], env["LANGFUSE_SECRET_KEY"])
    evaluator = evaluator_definition(args.provider, args.model)

    existing = next((e for e in list_all(session, f"{base}/evaluators") if e.get("name") == EVALUATOR_NAME), None)
    if not args.apply:
        verb = f"PATCH {base}/evaluators/{existing['id']}" if existing else f"POST {base}/evaluators"
        print(verb, json.dumps(evaluator, indent=2))
        print(
            f"POST {base}/evaluation-rules (if missing)",
            json.dumps(rule_definition("<evaluator id>", args.environment), indent=2),
        )
        return

    if existing:
        response = session.patch(f"{base}/evaluators/{existing['id']}", json=evaluator, timeout=30)
    else:
        response = session.post(f"{base}/evaluators", json=evaluator, timeout=30)
    response.raise_for_status()
    evaluator_id = response.json()["id"]
    print(f"evaluator {EVALUATOR_NAME}: {evaluator_id} ({'updated' if existing else 'created'})")

    rule = rule_definition(evaluator_id, args.environment)
    rules = list_all(session, f"{base}/evaluation-rules", target="trace")
    if any(r.get("name") == rule["name"] for r in rules):
        print(f"rule '{rule['name']}' already exists, left unchanged")
        return
    response = session.post(f"{base}/evaluation-rules", json=rule, timeout=30)
    response.raise_for_status()
    print(f"rule '{rule['name']}': {response.json()['id']} (created)")


if __name__ == "__main__":
    main()
