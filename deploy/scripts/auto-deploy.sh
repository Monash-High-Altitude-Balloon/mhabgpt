#!/usr/bin/env bash
# Poll-merge auto-deploy for the outbound-only MHAB NUC (DMZ) host.
# Runs as a systemd oneshot every couple of minutes, non-blocking: a tick
# that starts while an earlier one is still running is skipped.
#
# Repo layout expected: /opt/mhabgpt (git clone, branch main). The poller
# only ever needs outbound HTTPS: github.com (fetch) and ghcr.io (pull).
set -euo pipefail

deploy_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
repo_dir="$(cd "$deploy_dir/.." && pwd)"
state_file="$deploy_dir/.deploy-state"
pause_file="$deploy_dir/.deploy-paused"
lock_file="$deploy_dir/.deploy.lock"
branch="${MHAB_DEPLOY_BRANCH:-main}"
max_pull_failures="${MHAB_DEPLOY_MAX_PULL_FAILURES:-5}"
health_timeout="${MHAB_DEPLOY_HEALTH_TIMEOUT:-180}"

cd "$deploy_dir"

# Single-instance lock: skip this tick when the previous deploy still runs.
exec 9>"$lock_file"
if ! flock --non-blocking 9; then
  echo "Deploy already running; skipping this tick."
  exit 0
fi

# 1. Maintenance sentinel.
if [[ -e "$pause_file" ]]; then
  exit 0
fi

read_state() {
  local key="$1"
  [[ -f "$state_file" ]] || return 0
  sed -n "s/^${key}=//p" "$state_file" | tail -n 1
}

write_state() {
  local tmp
  tmp="$(mktemp "${state_file}.tmp.XXXXXX")"
  {
    echo "# MHAB-GPT auto-deploy state. Managed by auto-deploy.sh; do not edit."
    echo "deployed_sha=$1"
    echo "bot_digest=$2"
    echo "sidecar_digest=$3"
    echo "pull_fail_count=0"
  } >"$tmp"
  mv "$tmp" "$state_file"
}

bump_pull_fail() {
  local current count
  current="$(read_state pull_fail_count || true)"
  count=$(( ${current:-0} + 1 ))
  if [[ -f "$state_file" ]] && grep -q '^pull_fail_count=' "$state_file"; then
    sed -i "s/^pull_fail_count=.*/pull_fail_count=${count}/" "$state_file"
  else
    printf 'pull_fail_count=%s\n' "$count" >>"$state_file"
  fi
  echo "$count"
}

wait_healthy() {
  local service="$1" deadline container status
  deadline=$(( SECONDS + health_timeout ))
  while (( SECONDS < deadline )); do
    container="$(docker compose ps -q "$service" 2>/dev/null || true)"
    if [[ -n "$container" ]]; then
      status="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$container" 2>/dev/null || true)"
      case "$status" in
        healthy) return 0 ;;
        unhealthy) echo "Service $service reported unhealthy." >&2; return 1 ;;
      esac
    fi
    sleep 5
  done
  echo "Service $service did not become healthy within ${health_timeout}s." >&2
  return 1
}

# 2. Fetch and compare against the recorded state.
git -C "$repo_dir" fetch --quiet origin "$branch"
remote_sha="$(git -C "$repo_dir" rev-parse "origin/$branch")"
deployed_sha="$(read_state deployed_sha || true)"
if [[ "$remote_sha" == "$deployed_sha" ]]; then
  exit 0
fi
short_sha="$(git -C "$repo_dir" rev-parse --short=7 "origin/$branch")"
echo "Deploying origin/$branch ${short_sha} (currently ${deployed_sha:-nothing})."

# Keep the checkout aligned so merged preflight/compose edits are what runs.
git -C "$repo_dir" checkout --quiet "$branch"
if ! git -C "$repo_dir" merge --ff-only --quiet "origin/$branch"; then
  echo "ERROR: local ${branch} has diverged from origin/${branch}; refusing to merge." >&2
  echo "ERROR: resolve /opt/mhabgpt manually or pause with deploy/.deploy-paused." >&2
  exit 1
fi

# 3. Preflight (catches compose/env edits from the merged PR).
"$deploy_dir/scripts/preflight.sh"

# 4. Pull the immutable images for this SHA (exported IMAGE_TAG wins over .env;
#    GHCR credentials come from the operator's docker login, never from Git).
export IMAGE_TAG="main-${short_sha}"
if ! docker compose pull --quiet; then
  fail_count="$(bump_pull_fail)"
  if (( fail_count >= max_pull_failures )); then
    echo "ERROR: origin/$branch ${short_sha} images still not pullable after $fail_count ticks; the publish workflow may have failed." >&2
    sed -i 's/^pull_fail_count=.*/pull_fail_count=0/' "$state_file"
  else
    echo "Images for ${short_sha} not published yet (attempt ${fail_count}/${max_pull_failures}); retrying next tick." >&2
  fi
  exit 0
fi

# 5/6. Start, wait for both healthchecks, then run the smoke test.
deploy_ok() {
  docker compose up -d --remove-orphans || return 1
  wait_healthy drive-search || return 1
  wait_healthy slack-bot || return 1
  "$deploy_dir/scripts/smoke-test.sh"
}

if deploy_ok; then
  # 7. Record the successful deploy and the immutable image digests.
  bot_digest="$(docker inspect --format '{{index .RepoDigests 0}}' "$(docker compose ps -q slack-bot)" 2>/dev/null || true)"
  sidecar_digest="$(docker inspect --format '{{index .RepoDigests 0}}' "$(docker compose ps -q drive-search)" 2>/dev/null || true)"
  write_state "$remote_sha" "$bot_digest" "$sidecar_digest"
  echo "Deployed ${short_sha}; state recorded."
  exit 0
fi

# Failure: roll back to the last-good images when we know them.
echo "Deploy of ${short_sha} failed health or smoke checks; rolling back." >&2
docker compose stop || true
last_good="$(read_state deployed_sha || true)"
if [[ -n "$last_good" ]]; then
  export IMAGE_TAG="main-$(git -C "$repo_dir" rev-parse --short=7 "$last_good")"
  docker compose up -d --remove-orphans || true
  if wait_healthy drive-search && wait_healthy slack-bot; then
    echo "Rolled back to IMAGE_TAG=${IMAGE_TAG}. Investigate origin/${branch} ${short_sha} before the next merge." >&2
  else
    echo "ERROR: rollback to IMAGE_TAG=${IMAGE_TAG} did not become healthy." >&2
  fi
else
  echo "ERROR: no last-good state to roll back to; services remain stopped." >&2
fi
exit 1
