#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
TMP=$(mktemp -d)
TMP=$(cd "$TMP" && pwd -P)
trap 'rm -rf "$TMP"' EXIT INT TERM
export SMOKE_TEST_CHECKOUT="$TMP/fresh checkout"
export SMOKE_TEST_CALLS="$TMP/calls"
export SCHEMESSG_DEV_CONFIG_DIR="$SMOKE_TEST_CHECKOUT/backend/functions"
export SCHEMESSG_FRONTEND_ENV="$SMOKE_TEST_CHECKOUT/frontend/.env.staging"
export DEV_SMOKE_FRONTEND_PORT=3400

mkdir -p "$TMP/bin" "$SMOKE_TEST_CHECKOUT/scripts" \
  "$SCHEMESSG_DEV_CONFIG_DIR" "$SMOKE_TEST_CHECKOUT/frontend"
git init -q -b stg "$SMOKE_TEST_CHECKOUT"
cp "$ROOT/scripts/smoke-dev-search.sh" "$ROOT/scripts/dev-stack.py" "$SMOKE_TEST_CHECKOUT/scripts/"
printf '%s\n' '{"project_id":"schemessg-v3-dev"}' > "$SCHEMESSG_DEV_CONFIG_DIR/creds.json"
printf '%s\n' 'NEXT_PUBLIC_FIREBASE_PROJECT_ID=schemessg-v3-dev' > "$SCHEMESSG_FRONTEND_ENV"

cat > "$TMP/bin/uv" <<'EOF'
#!/bin/sh
set -eu
[ "$1" = run ]
[ "$2" = --no-project ]
[ "$3" = python ]
shift 3
exec python3 "$@"
EOF
cat > "$TMP/bin/docker" <<'EOF'
#!/bin/sh
set -eu
[ "$1" = compose ]
[ "$2" = -f ]
[ "$3" = "$SMOKE_TEST_CHECKOUT/compose.dev-smoke.yml" ]
shift 3
printf '%s\n' "$*" >> "$SMOKE_TEST_CALLS"
if [ "$*" = 'config --format json' ]; then
  exec python3 - <<'PY'
import json
import os
from pathlib import Path

config_dir = Path(os.environ["SCHEMESSG_DEV_CONFIG_DIR"])
frontend_env = Path(os.environ["SCHEMESSG_FRONTEND_ENV"])
backend_project = (config_dir / ".env").read_text().strip().split("=", 1)[1]
frontend_project = frontend_env.read_text().strip().split("=", 1)[1]
credential_target = "/root/.config/firebase/creds.json"
print(json.dumps({"services": {
    "backend": {
        "environment": {
            "FB_PROJECT_ID": backend_project,
            "GOOGLE_APPLICATION_CREDENTIALS": credential_target,
        },
        "volumes": [{"source": str(config_dir / "creds.json"), "target": credential_target}],
    },
    "scheme-processor": {"environment": {"FB_PROJECT_ID": backend_project}},
    "frontend": {"environment": {"NEXT_PUBLIC_FIREBASE_PROJECT_ID": frontend_project}},
}}))
PY
fi
EOF
cat > "$TMP/bin/npx" <<'EOF'
#!/bin/sh
set -eu
[ "$PWD" = "$SMOKE_TEST_CHECKOUT/frontend" ]
[ "$DEV_SMOKE_BASE_URL" = http://localhost:3400 ]
printf '%s\n' "$*" >> "$SMOKE_TEST_CALLS"
exit "${SMOKE_TEST_NPX_STATUS:-0}"
EOF
chmod +x "$TMP/bin/docker" "$TMP/bin/npx" "$TMP/bin/uv"
export PATH="$TMP/bin:$PATH"
runner="$SMOKE_TEST_CHECKOUT/scripts/smoke-dev-search.sh"

printf '%s\n' 'FB_PROJECT_ID=schemessg' > "$SCHEMESSG_DEV_CONFIG_DIR/.env"
if "$runner" > "$TMP/rejected" 2>&1; then
  echo 'Expected the smoke runner to reject a production project ID.' >&2
  exit 1
fi
grep -Fq 'backend requires FB_PROJECT_ID=schemessg-v3-dev' "$TMP/rejected"
[ "$(cat "$SMOKE_TEST_CALLS")" = 'config --format json' ]

: > "$SMOKE_TEST_CALLS"
printf '%s\n' 'FB_PROJECT_ID=schemessg-v3-dev' > "$SCHEMESSG_DEV_CONFIG_DIR/.env"
if SMOKE_TEST_NPX_STATUS=42 "$runner" > "$TMP/failure" 2>&1; then
  echo 'Expected the smoke runner to report the failed browser check.' >&2
  exit 1
else
  [ "$?" -eq 42 ]
fi
grep -Fqx 'up --build --wait --wait-timeout 240' "$SMOKE_TEST_CALLS"
grep -Fqx 'playwright test --config=playwright.dev-smoke.config.ts' "$SMOKE_TEST_CALLS"
grep -Fqx 'logs --no-color' "$SMOKE_TEST_CALLS"
[ "$(tail -n 1 "$SMOKE_TEST_CALLS")" = 'down --remove-orphans' ]

: > "$SMOKE_TEST_CALLS"
"$runner" > "$TMP/success" 2>&1
grep -Fq 'Dev search smoke passed against schemessg-v3-dev.' "$TMP/success"
[ "$(tail -n 1 "$SMOKE_TEST_CALLS")" = 'down --remove-orphans' ]
printf 'Dev search smoke launcher tests passed.\n'
