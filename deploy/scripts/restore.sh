#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: CONFIRM_RESTORE=yes $0 /absolute/path/to/backup" >&2
  exit 2
fi
if [[ "${CONFIRM_RESTORE:-}" != "yes" ]]; then
  echo "Restore replaces current runtime data. Re-run with CONFIRM_RESTORE=yes." >&2
  exit 2
fi

source_dir="$(realpath "$1")"
if [[ ! -f "$source_dir/SHA256SUMS" ]]; then
  echo "Not a recognized backup directory: $source_dir" >&2
  exit 1
fi
(cd "$source_dir" && sha256sum --check SHA256SUMS)

deploy_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$deploy_dir"
project_name="$(sed -n 's/^COMPOSE_PROJECT_NAME=//p' .env | tail -n 1)"
project_name="${project_name:-mhabgpt}"

docker compose down
for volume_suffix in open-webui-data drive-search-state drive-search-cache; do
  archive="$source_dir/${volume_suffix}.tar.gz"
  volume_name="${project_name}_${volume_suffix}"
  docker volume create "$volume_name" >/dev/null
  docker run --rm \
    -v "$volume_name:/target" \
    -v "$source_dir:/backup:ro" \
    alpine:3.22 \
    sh -ceu "find /target -mindepth 1 -delete; tar -C /target -xzf /backup/${volume_suffix}.tar.gz"
done

echo "Data restored. Review image versions and deployment secrets before starting the stack."
