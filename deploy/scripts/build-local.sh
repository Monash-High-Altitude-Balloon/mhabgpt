#!/usr/bin/env bash
set -euo pipefail

deploy_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$deploy_dir"

"$deploy_dir/scripts/preflight.sh"
docker compose build --pull
docker compose up -d --remove-orphans
docker compose ps
"$deploy_dir/scripts/smoke-test.sh"
