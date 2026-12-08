#!/usr/bin/env bash
set -euo pipefail

deploy_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$deploy_dir"

# Both services expose /health only on their container loopback interfaces.
docker compose exec -T drive-search python -c \
  "import json, urllib.request; result=json.load(urllib.request.urlopen('http://127.0.0.1:8091/health', timeout=5)); assert result['status'] in {'ready','verification_pending','authorization_required'}"
docker compose exec -T slack-bot python -c \
  "import json, urllib.request; result=json.load(urllib.request.urlopen('http://127.0.0.1:8092/health', timeout=5)); assert result['status'] in {'ok','degraded'}"

# The model gateway path: one minimal chat completion from inside the bot
# container proves LLM_BASE_URL reachability, a valid LLM_API_KEY, and a
# resolvable SLACK_ANSWER_MODEL. The gateway's upstream can 500 transiently,
# so retry like the bot itself does. A few tokens' cost per deploy.
docker compose exec -T slack-bot python - <<'PY' || {
import json, os, time, urllib.error, urllib.request

base = os.environ["LLM_BASE_URL"].rstrip("/")
payload = {
    "model": os.environ.get("SLACK_ANSWER_MODEL", "qwen-flash-next"),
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
            "Authorization": f"Bearer {os.environ['LLM_API_KEY']}",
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
  echo "LLM gateway check failed: chat completion through LLM_BASE_URL did not return content." >&2
  exit 1
}

echo "Container health checks passed. Complete the human check: mention the bot in an allowlisted Slack channel with a known nested Drive document question and confirm a cited in-thread answer."
