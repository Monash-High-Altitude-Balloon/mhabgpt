#!/usr/bin/env bash
set -euo pipefail

deploy_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$deploy_dir"

# Both services expose /health only on their container loopback interfaces.
docker compose exec -T drive-search python -c \
  "import json, urllib.request; result=json.load(urllib.request.urlopen('http://127.0.0.1:8091/health', timeout=5)); assert result['status'] in {'ready','verification_pending','authorization_required'}"
docker compose exec -T slack-bot python -c \
  "import json, urllib.request; result=json.load(urllib.request.urlopen('http://127.0.0.1:8092/health', timeout=5)); assert result['status'] in {'ok','degraded'}"

# The CLI model path: the bundled OpenCode binary runs and reaches its
# catalog (outbound 443 to opencode.ai). Catalog fetch, so unlike a
# completion this costs no free-tier quota on every deploy.
docker compose exec -T slack-bot sh -c \
  "opencode models 2>/dev/null | grep -q -- '-free'" || {
  echo "OpenCode CLI check failed: the bundled CLI could not list free models." >&2
  exit 1
}

echo "Container health checks passed. Complete the human check: mention the bot in an allowlisted Slack channel with a known nested Drive document question and confirm a cited in-thread answer."
