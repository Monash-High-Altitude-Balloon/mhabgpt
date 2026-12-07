#!/usr/bin/env bash
set -euo pipefail

deploy_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$deploy_dir"

required=(.env secrets/drive-search.env secrets/google-oauth-client.json)
for path in "${required[@]}"; do
  if [[ ! -f "$path" ]]; then
    printf 'Missing required file: %s\n' "$deploy_dir/$path" >&2
    exit 1
  fi
done

if grep -Eq 'replace-with|example\.org' .env secrets/drive-search.env; then
  echo "Deployment configuration still contains placeholder values." >&2
  exit 1
fi

if [[ "$(stat -c '%a' .env)" != "600" || "$(stat -c '%a' secrets/drive-search.env)" != "600" ]]; then
  echo "Set deploy/.env and deploy/secrets/drive-search.env to mode 600." >&2
  exit 1
fi

docker compose config --quiet
echo "Preflight passed. No secret values were printed."
