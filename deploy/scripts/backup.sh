#!/usr/bin/env bash
set -euo pipefail

deploy_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$deploy_dir"

project_name="$(sed -n 's/^COMPOSE_PROJECT_NAME=//p' .env | tail -n 1)"
project_name="${project_name:-mhabgpt}"
backup_root="${MHAB_BACKUP_ROOT:-/var/backups/mhabgpt}"
stamp="$(date -u +'%Y%m%dT%H%M%SZ')"
destination="$backup_root/$stamp"

install -d -m 0700 "$destination"
was_running="$(docker compose ps --status running --quiet open-webui)"
if [[ -n "$was_running" ]]; then
  docker compose stop open-webui
fi

restart_webui() {
  if [[ -n "$was_running" ]]; then
    docker compose up -d open-webui
  fi
}
trap restart_webui EXIT

for volume_suffix in open-webui-data drive-search-state drive-search-cache; do
  volume_name="${project_name}_${volume_suffix}"
  docker volume inspect "$volume_name" >/dev/null
  docker run --rm \
    -v "$volume_name:/source:ro" \
    -v "$destination:/backup" \
    alpine:3.22 \
    tar -C /source -czf "/backup/${volume_suffix}.tar.gz" .
done

tar -C "$deploy_dir" -czf "$destination/deployment-secrets.tar.gz" \
  .env secrets/drive-search.env secrets/google-oauth-client.json
docker compose images >"$destination/images.txt"
(cd "$destination" && sha256sum *.tar.gz images.txt >SHA256SUMS)
chmod -R go-rwx "$destination"

echo "Encrypted off-host storage is still required: $destination"
