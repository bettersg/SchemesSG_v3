#!/bin/bash
#
# Deploy scheme-processor to Cloud Run: the service, then the content check job on the same image.
# GitHub Actions runs this on every push to stg (dev) and main (prod): .github/workflows/deploy_scheme_processor.yml.
# Run it by hand only to redeploy:
#   ./deploy.sh dev    # schemessg-v3-dev
#   ./deploy.sh prod   # schemessg
#
# Config comes from the project's SCHEMES_APP_CONFIG secret, never a local env file. The new revision starts with
# no traffic, and gets it only after it refuses an unsigned call and its models answer.
# The Cloud Scheduler job and the invoker grants are one-time setup: backend/README.md, Deployment.

set -euo pipefail

case "${1:-}" in
    dev) PROJECT_ID="schemessg-v3-dev" ;;
    prod) PROJECT_ID="schemessg" ;;
    *) echo "Usage: ./deploy.sh [dev|prod]"; exit 1 ;;
esac
ENV=$1
SERVICE_NAME="scheme-processor"
JOB_NAME="scheme-content-check"
# For this script only, so it never changes your gcloud default project and never stops at a prompt.
export CLOUDSDK_CORE_PROJECT="$PROJECT_ID" CLOUDSDK_RUN_REGION="asia-southeast1" CLOUDSDK_CORE_DISABLE_PROMPTS=1
cd "$(dirname "$0")"
echo "Deploying $SERVICE_NAME to $PROJECT_ID"

# The service and the job read these from Secret Manager (bettersg/schemessg-infra), never the env file.
# ENV_NAME=SECRET_ID. Every model it calls is on the SEA resource, so AZURE_OPENAI_API_KEY_SEA is its only Azure key.
SECRETS="FB_PRIVATE_KEY=FB_PRIVATE_KEY AZURE_OPENAI_API_KEY_SEA=AZURE_OPENAI_API_KEY_SEA ONEMAP_EMAIL_PASSWORD=ONEMAP_EMAIL_PASSWORD SLACK_BOT_TOKEN=SLACK_BOT_TOKEN"

# Optional: web search for the research agent. Added only once the secret has a value: Cloud Run rejects an empty one.
OPTIONAL_SECRETS="EXA_API_KEY"
for s in $OPTIONAL_SECRETS; do
    state=$(gcloud secrets versions describe latest --secret "$s" --format='value(state)' 2>/dev/null) || state=""
    if [[ "$state" =~ ^(ENABLED|enabled)$ ]]; then
        SECRETS+=" $s=$s"
    else
        echo "Note: $s has no value in $PROJECT_ID, deploying without it"
    fi
done
SET_SECRETS=$(for s in $SECRETS; do printf '%s:latest,' "$s"; done)
SET_SECRETS=${SET_SECRETS%,}

# Plain env vars: the backend section of SCHEMES_APP_CONFIG, minus every name in the project's Secret Manager.
ENV_FILE=$(mktemp)
BODY=$(mktemp)
trap 'rm -f "$ENV_FILE" "$BODY"' EXIT
uv run --no-project python ../scripts/pull_secrets.py "$ENV" --deploy processor --out "$ENV_FILE"

PREVIOUS=$(gcloud run services describe "$SERVICE_NAME" --flatten=status.traffic \
    --format='value(status.traffic.percent,status.traffic.revisionName)' | awk '$1 == 100 { print $2 }')
PREVIOUS_IMAGE=$(gcloud run jobs describe "$JOB_NAME" --format='value(spec.template.spec.template.spec.containers[0].image)')

# Build from source and start a revision with no traffic, reachable only at the "candidate" tag URL.
# One request per instance: each scrape runs a headless browser, and three at once
# exceeded 2Gi and killed the instance (503s). One heavy site needs about 2.7Gi, and
# the research agent then opens more pages and PDFs, so 8Gi leaves ample room.
# Up to 10 scrapes run in parallel. A research run takes up to about 240 seconds, within the 300-second timeout.
gcloud run deploy "$SERVICE_NAME" \
    --source . \
    --no-traffic \
    --tag candidate \
    --port 8081 \
    --memory 8Gi \
    --cpu 4 \
    --timeout 300 \
    --concurrency 1 \
    --min-instances 0 \
    --max-instances 10 \
    --env-vars-file "$ENV_FILE" \
    --set-secrets "$SET_SECRETS"

REVISION=$(gcloud run services describe "$SERVICE_NAME" --flatten=status.traffic \
    --format='value(status.traffic.tag,status.traffic.revisionName)' | awk '$1 == "candidate" { print $2 }')
IMAGE=$(gcloud run revisions describe "$REVISION" --format='value(status.imageDigest)')
SERVICE_URL=$(gcloud run services describe "$SERVICE_NAME" --format='value(status.url)')
CANDIDATE_URL="https://candidate---${SERVICE_URL#https://}"

fail() {
    echo "Error: $REVISION $1"
    echo "Traffic stays on ${PREVIOUS:-the current revision}, and the job on its current image."
    exit 1
}
check() {  # check STATUS PATH [CURL_ARGS...]: the candidate must answer PATH with STATUS
    local expected=$1 path=$2 status
    shift 2
    status=$(curl -sS -o "$BODY" -w '%{http_code}' --max-time 180 "$@" "$CANDIDATE_URL$path") || true
    [ "$status" = "$expected" ] || fail "answered $path with $status, not $expected: $(head -c 300 "$BODY")"
}

# Cloud Run's own gate must refuse an unsigned call, before it reaches the app.
check 403 /health
grep -q "does not have permission" "$BODY" || fail "refused an unsigned call, but not with Cloud Run's IAM page"
# GitHub Actions impersonates the deploy account; its token's audience is the service URL, even for a tag URL.
# A person's own login takes no audience.
DEPLOYER=${CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT:-}
if [ -n "$DEPLOYER" ]; then
    TOKEN=$(gcloud auth print-identity-token --impersonate-service-account "$DEPLOYER" --audiences "$SERVICE_URL")
else
    TOKEN=$(gcloud auth print-identity-token)
fi
check 200 /health -H "Authorization: Bearer $TOKEN"
check 200 /health/model -H "Authorization: Bearer $TOKEN"
echo "$REVISION passed its checks"

gcloud run services update-traffic "$SERVICE_NAME" --to-revisions "$REVISION=100"

# Monthly content check job, on the image that just passed. It runs two headless browsers at once,
# so it gets the same memory and CPU.
gcloud run jobs deploy "$JOB_NAME" \
    --image "$IMAGE" \
    --command "uv" \
    --args "run,python,-m,app.run_content_check" \
    --memory 8Gi \
    --cpu 4 \
    --task-timeout 86400 \
    --max-retries 1 \
    --env-vars-file "$ENV_FILE" \
    --set-secrets "$SET_SECRETS"

echo ""
echo "Deployed $REVISION ($IMAGE) to $PROJECT_ID."
echo "To roll back:"
echo "  gcloud run services update-traffic $SERVICE_NAME --to-revisions ${PREVIOUS:-REVISION}=100 --region $CLOUDSDK_RUN_REGION --project $PROJECT_ID"
echo "  gcloud run jobs update $JOB_NAME --image ${PREVIOUS_IMAGE:-IMAGE} --region $CLOUDSDK_RUN_REGION --project $PROJECT_ID"
