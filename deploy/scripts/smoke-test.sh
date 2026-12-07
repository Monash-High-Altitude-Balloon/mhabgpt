#!/usr/bin/env bash
set -euo pipefail

deploy_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$deploy_dir"

webui_port="${WEBUI_HOST_PORT:-}"
webui_host="${WEBUI_BIND_ADDRESS:-}"
if [[ -z "$webui_port" ]]; then
  webui_port="$(sed -n 's/^WEBUI_HOST_PORT=//p' .env | tail -n 1)"
fi
if [[ -z "$webui_host" ]]; then
  webui_host="$(sed -n 's/^WEBUI_BIND_ADDRESS=//p' .env | tail -n 1)"
fi
webui_port="${webui_port:-3000}"
webui_host="${webui_host:-127.0.0.1}"
if [[ "$webui_host" == "0.0.0.0" ]]; then
  webui_host="127.0.0.1"
fi

curl --fail --silent --show-error "http://${webui_host}:${webui_port}/health" >/dev/null
docker compose exec -T drive-search python -c \
  "import json, urllib.request; result=json.load(urllib.request.urlopen('http://127.0.0.1:8091/health', timeout=5)); assert result['status'] in {'ready','verification_pending','authorization_required'}"

echo "Container health checks passed. Complete the authenticated MHAB-GPT retrieval check in the UI."
