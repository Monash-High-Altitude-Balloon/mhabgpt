#!/usr/bin/env bash
set -euo pipefail

deploy_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$deploy_dir"

required=(.env secrets/drive-search.env secrets/slack-bot.env secrets/google-oauth-client.json)
for path in "${required[@]}"; do
  if [[ ! -f "$path" ]]; then
    printf 'Missing required file: %s\n' "$deploy_dir/$path" >&2
    exit 1
  fi
done

if grep -Eq 'replace-with|example\.org' .env secrets/drive-search.env secrets/slack-bot.env; then
  echo "Deployment configuration still contains placeholder values." >&2
  exit 1
fi

for path in .env secrets/drive-search.env secrets/slack-bot.env; do
  if [[ "$(stat -c '%a' "$path")" != "600" ]]; then
    printf 'Set %s to mode 600.\n' "$deploy_dir/$path" >&2
    exit 1
  fi
done

if [[ "$(stat -c '%a' secrets)" != "700" ]]; then
  echo "Set deploy/secrets to mode 700." >&2
  exit 1
fi

docker compose config --quiet
echo "Preflight passed. No secret values were printed."
