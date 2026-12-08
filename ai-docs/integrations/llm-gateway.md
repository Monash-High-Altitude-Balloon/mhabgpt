# LLM gateway integration

## Purpose

MHAB-GPT answers Slack questions through a raw OpenAI-compatible
chat-completions API (`POST {LLM_BASE_URL}/chat/completions`). The bot has no
model SDK and no bundled runtime: one `httpx` client (`llm.py`), the standard
`chat.completion` JSON contract, nothing else.

The production gateway for the test phase is the team's **self-hosted
endpoint** (`https://api.weiweiwei.net/v1`), reached with a pre-paid key from
the gateway owner, until a NUC-resident local LLM replaces it. Any standard
OpenAI-compatible base URL works — OpenCode Zen included — so the swap is an
env change.

Two model slots are independently configurable:

| Slot | Default | Role |
| --- | --- | --- |
| `SLACK_PLANNER_MODEL` | `qwen-flash-next` | Selects ≤5 file IDs from the shortlist (JSON only) |
| `SLACK_ANSWER_MODEL` | `qwen-flash-next` | Grounded answer with Drive citations |

The request sends non-streaming JSON with `temperature: 0`, a capped
`max_tokens`, and `reasoning_effort` only when non-empty. `qwen-flash-next`
accepts efforts `none`, `low`, `medium`, `xhigh` (the bot uses `none` for the
planner, `low` for answers) and shares 262,144 context / 32,768 max output
tokens. A `/v1/models` list is informational; a model rename only needs an
env change and restart.

Answers may use plain Markdown (`**bold**`, `[title](url)`, lists): the bot
posts the final answer as a Slack `markdown` block, so Slack itself renders
the model's Markdown rather than the bot translating it to mrkdwn.

## Why not the OpenCode tiers

Considered and dropped 2026-12 (measured from this deployment's shape):

- The free `*-free` OpenCode models are gated to genuine coding-session
  traffic: a proxy-shaped call (custom system prompt, no tools, small step
  cap) 429'd on the first attempt every time, with `retryAfterMs` up to ~96
  minutes, and the daily cap is finite and unpublished. Unacceptable for a
  business Slack bot.
- OpenCode Go ($10/month) can pay for the same models, and pay-as-you-go
  credit works for external clients, but model spend needs a finance
  decision; the self-hosted key (a one-time $100 USD pre-payment) is the
  interim answer that needs no new contract.

## Connection settings

| Setting | Value | Notes |
| --- | --- | --- |
| `LLM_BASE_URL` | `https://api.weiweiwei.net/v1` | Required; https outside loopback; path must be empty or end in `/v1` |
| `LLM_API_KEY` | secret | Required; sent as `Authorization: Bearer …` |
| `SLACK_PLANNER_MODEL` | `qwen-flash-next` | Gateway model id |
| `SLACK_ANSWER_MODEL` | `qwen-flash-next` | Gateway model id |
| `PLANNER_REASONING_EFFORT` | `none` | Empty string omits the field entirely |
| `ANSWER_REASONING_EFFORT` | `low` | Gateway-supported efforts: none, low, medium, xhigh |
| `LLM_TIMEOUT_SECONDS` | `120`; 5–600 | Per call |
| `LLM_MAX_RETRIES` | `5`; 0–12 | Retries for 408, 429, 500–504 |
| `LLM_RETRY_BASE_SECONDS` | `2`; 0.1–60 | Exponential backoff base (jittered) |
| `LLM_RETRY_MAX_SECONDS` | `90`; 1–600 | Backoff ceiling |

## Failure behavior

Rate limits and 5xx are retried with exponential backoff plus jitter; each
retry is logged; after `LLM_MAX_RETRIES` the bot posts a friendly in-thread
error naming the retry count — never a silent non-reply. Non-retryable
statuses (400, 401, 404) fail immediately with the gateway's error message.
The self-hosted gateway's own upstream can blip (`litellm … Connection
error` as HTTP 500); the retry policy covers it, as verified by the smoke
test surviving a 500 then succeeding on attempt two.

## Verifying the connection

From the NUC (outbound 443 to the gateway host must pass):

```bash
docker compose exec -T slack-bot python -c "
import json, os, urllib.request
req = urllib.request.Request(
    os.environ['LLM_BASE_URL'].rstrip('/') + '/chat/completions',
    data=json.dumps({'model': os.environ['SLACK_ANSWER_MODEL'],
                     'messages': [{'role': 'user', 'content': 'Reply with exactly: pong'}],
                     'temperature': 0, 'max_tokens': 64}).encode(),
    headers={'Authorization': 'Bearer ' + os.environ['LLM_API_KEY'],
             'Content-Type': 'application/json'})
print(json.load(urllib.request.urlopen(req, timeout=60))['choices'][0]['message']['content'])"
```

`deploy/scripts/smoke-test.sh` runs the same call (with retries) as part of
every deploy check. A 401 means the key is absent or invalid; a connection
error points at the DMZ egress policy, not the bot.

## Data boundary

Prompts (thread history bounded by `MAX_HISTORY_TOKENS`) and the retrieved
evidence text leave the NUC toward the gateway host on every answered
question. Real Drive data is approved for the test phase; revisit at
production review (a NUC-resident local LLM would keep it on-device). The
key lives only in `deploy/secrets/slack-bot.env` (mode 0600); model ids
belong in the tracked example file.
