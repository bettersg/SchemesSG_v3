#!/bin/sh
# usage: next.sh PREV_ENTRY|- NEXT_ENTRY
# Confirms PREV's review landed in Firestore, prints what to change in NEXT's form, and jumps the Slack app to
# NEXT's message. Reads SLACK_CHANNEL_ID and SLACK_BOT_TOKEN from $SSG_ENV (default backend/functions/.env.prod).
set -eu
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../.." && pwd)
work=${SSG_WORK:-$root/data/scheme-review}
env=${SSG_ENV:-$root/backend/functions/.env.prod}
val() { sed -n "s/^$1=//p" "$env" | tr -d "\"'"; }

[ "$1" = - ] || { sleep 2; uv run -q "$here/status.py" "$1"; }
n=$2
jq -c --arg n "$n" '.[$n] | {type, img, diff, cats}' "$work/prep.json"
jq -c '.fields | {scheme_name, scheme_url, agency, image_url, address, phone, email, planning_area}' "$work/proposals/$n.json"
team=$work/.slack_team
[ -s "$team" ] || printf 'Authorization: Bearer %s\n' "$(val SLACK_BOT_TOKEN)" |
  curl -s -H @- https://slack.com/api/auth.test | jq -r '.team_id // empty' > "$team"
ts=$(jq -r --arg n "$n" '.[$n].ts' "$work/prep.json")
open "slack://channel?team=$(cat "$team")&id=$(val SLACK_CHANNEL_ID)&message=$ts"
