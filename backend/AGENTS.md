# SchemesSG v3 Backend

Firebase Functions (Python 3.10, `uv`) + scheme-processor (Cloud Run,
Python 3.11). See root `AGENTS.md` for shared worktree, branch, safety, and
evidence policy. Full architecture and API reference: `README.md`.

## Package Manager

Use `uv` only — never bare `python`/`pip`. `uv run --frozen pytest`,
`uv sync`, `uv run python scripts/...`. Canonical pytest config lives in
`pyproject.toml`; tiers are documented in `tests/README.md`.

## Two Dependency Files Must Stay in Sync

`pyproject.toml` (local dev/test, `uv`) and `functions/requirements.txt`
(Firebase Functions deploy) declare overlapping runtime dependencies
independently. When adding/upgrading a dependency used by `functions/`, add
the same package and version to **both** files, then `uv sync`. Firebase
deploy reads only `requirements.txt`; `uv` reads only `pyproject.toml` — one
without the other silently diverges dev from deployed behavior.

## Two Firebase Projects — Never Mix Credentials

- **Production** (`schemessg`): real user data, `functions/.env.prod`. Use
  only for the documented download step; never point local dev, tests, or
  the emulator at it, and never load it into any environment except via
  the download → load workflow in `README.md`.
- **Development** (`schemessg-v3-dev`): `functions/.env` / `.env.dev`.
  Local emulator, development, testing.
- The Firestore emulator runs in single-project mode: importing production
  data while running as `schemessg-v3-dev` writes documents the UI won't
  show. Use the download-to-JSON → load intermediary in `README.md`, never
  a direct cross-project import.
- Never commit `functions/.env*`, `functions/creds*.json`, or
  `prod_schemes_data.json` — see root `.gitignore`.

## Secrets

Dev config comes from the `SCHEMES_APP_CONFIG` Secret Manager entry.
`uv run python scripts/pull_secrets.py dev` fills local backend config and
secrets and writes `frontend/.env.local`. Each deploy workflow reads config from
its project's `SCHEMES_APP_CONFIG` entry.

Individual credentials are declared in `bettersg/schemessg-infra`.

- Functions: `RUNTIME_SECRETS` in `functions/utils/runtime_secrets.py`, which
  every function lists in `secrets=[...]` (a unit test checks). Deployed, they
  must be omitted from the config-only payload, or the deploy fails. Locally, keep
  them in `functions/.env`: the emulator logs that it can't read Secret Manager
  and uses the `.env` value. `uv run python scripts/pull_secrets.py dev` fills
  them from Secret Manager with your gcloud login (needs dev access).
- scheme-processor service and content check job: `SECRETS` in
  `scheme-processor/deploy.sh`, plus `OPTIONAL_SECRETS`, attached only once they
  have a value. Its plain env vars come from `SCHEMES_APP_CONFIG`, minus every
  Secret Manager name.
- One secret per credential: every model is on the SEA resource, so
  `AZURE_OPENAI_API_KEY_SEA` (with `AZURE_OPENAI_ENDPOINT_SEA`) is the app's only
  Azure key, for chat, embeddings, extraction, tagging and the content check.

To move a token: declare it in infra `envs/*/secrets.tf` and add its values,
list it as above, then remove it from the app config allowlist and payload in the
order the runbook gives.
Adding, rotating, moving and access: `docs/secrets-runbook.md` in
`bettersg/schemessg-infra` (contributors only).

## Verification

- Focused pytest file while developing, then `uv run --frozen pytest`
  (secretless suite) before handing off.
- Exercise the changed handler/service on an observable runtime path
  (emulator or unit-level call), not just green tests.
- Scope matrix and evidence fields: `docs/verification.md` (root).

## Pointers

- Architecture, endpoints, scripts, deployment: `README.md`.
- Script details: `scripts/README.md`.
- Test tiers and secretless-suite guarantees: `tests/README.md`.
- Research rules for scheme listings: `scheme-processor/app/skills/scheme-research/SKILL.md`. The deployed agent reads this
  file, so change the rules there and rerun its evaluation cases.
