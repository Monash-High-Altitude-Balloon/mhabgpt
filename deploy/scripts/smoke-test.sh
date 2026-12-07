#!/usr/bin/env bash
set -euo pipefail

deploy_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$deploy_dir"

# Both services expose /health only on their container loopback interfaces.
docker compose exec -T drive-search python -c \
  "import json, urllib.request; result=json.load(urllib.request.urlopen('http://127.0.0.1:8091/health', timeout=5)); assert result['status'] in {'ready','verification_pending','authorization_required'}"
docker compose exec -T slack-bot python -c \
  "import json, urllib.request; result=json.load(urllib.request.urlopen('http://127.0.0.1:8092/health', timeout=5)); assert result['status'] in {'ok','degraded'}"

echo "Container health checks passed. Complete the human check: mention the bot in an allowlisted Slack channel with a known nested Drive document question and confirm a cited in-thread answer."
