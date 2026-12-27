#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
PRIMARY=$(git -C "$ROOT" worktree list --porcelain | sed -n '1s/^worktree //p')
export SCHEMESSG_DEV_CONFIG_DIR=${SCHEMESSG_DEV_CONFIG_DIR:-"$PRIMARY/backend/functions"}
frontend_env="$PRIMARY/frontend/.env.local"
[ -s "$frontend_env" ] || frontend_env="$PRIMARY/frontend/.env.staging"
export SCHEMESSG_FRONTEND_ENV=${SCHEMESSG_FRONTEND_ENV:-"$frontend_env"}
slug=$(git -C "$ROOT" branch --show-current | tr '/_' '--' | tr -cd '[:alnum:]-')
export COMPOSE_PROJECT_NAME=${COMPOSE_PROJECT_NAME:-"schemessg-dev-${slug:-smoke}"}
export DEV_SMOKE_FRONTEND_PORT=${DEV_SMOKE_FRONTEND_PORT:-3000}
export DEV_SMOKE_BACKEND_PORT=${DEV_SMOKE_BACKEND_PORT:-15001}
compose() {
  docker compose -f "$ROOT/compose.dev-smoke.yml" "$@"
}
logs="$ROOT/.smoke-logs"
mkdir -p "$logs"

for required in "$SCHEMESSG_DEV_CONFIG_DIR/.env" "$SCHEMESSG_DEV_CONFIG_DIR/creds.json" "$SCHEMESSG_FRONTEND_ENV"; do
  [ -s "$required" ] || { printf 'Missing dev smoke prerequisite: %s\n' "$required" >&2; exit 1; }
done

# Check the effective container settings using Compose's env-file parser.
compose config --format json | node -e '
  const { readFileSync } = require("node:fs");
  let config;
  try {
    config = JSON.parse(readFileSync(0, "utf8"));
  } catch {
    console.error("Could not read the resolved Compose config; refusing smoke.");
    process.exit(1);
  }

  const devProject = "schemessg-v3-dev";
  for (const [service, key] of [
    ["backend", "FB_PROJECT_ID"],
    ["scheme-processor", "FB_PROJECT_ID"],
    ["frontend", "NEXT_PUBLIC_FIREBASE_PROJECT_ID"],
  ]) {
    if (config?.services?.[service]?.environment?.[key] !== devProject) {
      console.error(`${service} config is not for ${devProject}; refusing smoke.`);
      process.exit(1);
    }
  }
'

cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then
    compose logs --no-color > "$logs/dev-search-compose.log" 2>&1 || true
    printf 'Dev search smoke failed; diagnostics: %s/dev-search-compose.log\n' "$logs" >&2
  fi
  compose down --remove-orphans >/dev/null 2>&1 || true
  exit "$status"
}
trap cleanup EXIT INT TERM

compose up --build --wait --wait-timeout 240
(
  cd "$ROOT/frontend"
  DEV_SMOKE_BASE_URL="http://localhost:$DEV_SMOKE_FRONTEND_PORT" \
    npx playwright test --config=playwright.dev-smoke.config.ts
)
printf 'Dev search smoke passed against schemessg-v3-dev.\n'
