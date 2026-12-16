#!/usr/bin/env bash
set -euo pipefail

deploy_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$deploy_dir"

# Both services expose /health only on their container loopback interfaces.
# The engine must also report answer_configured, or the bot cannot answer.
docker compose exec -T drive-search python -c \
  "import json, urllib.request; result=json.load(urllib.request.urlopen('http://127.0.0.1:8091/health', timeout=5)); assert result['status'] in {'ready','verification_pending','authorization_required'}, result; assert result.get('answer_configured') is True, 'MHAB_LLM_* is missing or invalid in secrets/drive-search.env'"
docker compose exec -T slack-bot python - <<'PY'
# The bot answers HTTP 503 whenever it is degraded, and urllib raises on 503,
# so read the payload from the error as well. A degraded bot is expected when
# the engine cannot report `ready` (for example while the Drive root is still
# unverified) and must not fail a deploy: auto-deploy.sh rolls back on a
# non-zero smoke test, which would otherwise reject a good release because of
# an external permission.
import json
import urllib.error
import urllib.request

try:
    body = urllib.request.urlopen("http://127.0.0.1:8092/health", timeout=5).read()
except urllib.error.HTTPError as error:
    body = error.read()
result = json.loads(body)
assert result["status"] in {"ok", "degraded"}, result
print("slack-bot health:", result["status"])
PY

# The model gateway path: one minimal chat completion from inside the engine
# container proves MHAB_LLM_BASE_URL reachability, a valid MHAB_LLM_API_KEY,
# and a resolvable MHAB_LLM_ANSWER_MODEL. The gateway's upstream can 500
# transiently, so retry like the engine itself does. A few tokens per deploy.
docker compose exec -T drive-search python - <<'PY' || {
import json, os, time, urllib.error, urllib.request

base = os.environ["MHAB_LLM_BASE_URL"].rstrip("/")
payload = {
    "model": os.environ.get("MHAB_LLM_ANSWER_MODEL", "qwen-flash-next"),
    "messages": [{"role": "user", "content": "Reply with exactly: ok"}],
    "temperature": 0,
    "max_tokens": 64,
    "reasoning_effort": "none",
}
content = ""
detail = ""
for attempt in range(4):
    request = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {os.environ['MHAB_LLM_API_KEY']}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = json.load(response)
        content = body["choices"][0]["message"]["content"] or ""
        if content:
            break
        detail = "empty content"
    except urllib.error.HTTPError as exc:
        detail = f"HTTP {exc.code} {exc.read()[:120].decode(errors='replace')}"
        if exc.code not in {408, 429, 500, 502, 503, 504} or attempt == 3:
            raise
    print(f"gateway attempt {attempt + 1} not usable yet ({detail[:90]}), retrying...")
    time.sleep(2 * (attempt + 1))
assert content, f"empty completion after retries ({detail[:120]})"
print(f"LLM gateway check passed ({len(content)} chars).")
PY
  echo "LLM gateway check failed: chat completion through MHAB_LLM_BASE_URL did not return content." >&2
  exit 1
}

echo "Container health checks passed. Complete the human check: mention the bot in an allowlisted Slack channel with a known nested Drive document question and confirm a cited in-thread answer."
