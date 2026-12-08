# LLM gateway integration

## Purpose

MHAB-GPT generates answers through a raw OpenAI-compatible chat-completions
API (`POST {MHAB_LLM_BASE_URL}/chat/completions`). Since ADR-0009 the
**engine** (`drive-search/`, `answer.py`) makes both model calls and holds the
only gateway key; the Slack bot has no model client and calls the engine's
`POST /answer/stream`. There is no model SDK: one `httpx` client and the
standard `chat.completion` JSON contract.

The test-phase gateway is the team's **self-hosted endpoint** (its address is
in the private `drive-search.env`), reached with a pre-paid key from the
gateway owner, until a NUC-resident local LLM replaces it. Any standard
OpenAI-compatible base URL works (OpenCode Zen included); a gateway on a
private network may use plain HTTP (loopback, RFC 1918/ULA addresses or a
single-label Compose service name such as `http://llm:8080/v1`).

Two model slots are independently configurable:

| Slot | Default | Role |
| --- | --- | --- |
| `MHAB_LLM_PLANNER_MODEL` | `qwen-flash-next` | Selects up to `MHAB_DRIVE_MAX_DOCUMENTS` file IDs from the shortlist (JSON only) |
| `MHAB_LLM_ANSWER_MODEL` | `qwen-flash-next` | Grounded answer with Drive citations |

The request sends non-streaming JSON with `temperature: 0`, a capped
`max_tokens`, and `reasoning_effort` only when non-empty. `qwen-flash-next`
accepts efforts `none`, `low`, `medium`, `xhigh` (the engine uses `none` for
the planner, `low` for answers) and shares 262,144 context / 32,768 max output
tokens. A model rename only needs an env change and restart.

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

All in `deploy/secrets/drive-search.env`; the full table is in
[the configuration reference](../configuration.md#engine-model-gateway-variables).

| Setting | Value | Notes |
| --- | --- | --- |
| `MHAB_LLM_BASE_URL` | private | Required for answers; ends in `/v1`; https unless on a private network |
| `MHAB_LLM_API_KEY` | secret | Required for answers; sent as `Authorization: Bearer …` |
| `MHAB_LLM_PLANNER_MODEL` / `MHAB_LLM_ANSWER_MODEL` | `qwen-flash-next` | Gateway model ids |
| `MHAB_LLM_PLANNER_REASONING_EFFORT` / `MHAB_LLM_ANSWER_REASONING_EFFORT` | `none` / `low` | Empty string omits the field |
| `MHAB_LLM_TIMEOUT_SECONDS` | `120`; 5–600 | Per call |
| `MHAB_LLM_MAX_RETRIES` | `5`; 0–12 | Retries for 408, 429, 500–504 |
| `MHAB_LLM_RETRY_BASE_SECONDS` / `MHAB_LLM_RETRY_MAX_SECONDS` | `2` / `90` | Exponential backoff with jitter |

Without `MHAB_LLM_BASE_URL` and `MHAB_LLM_API_KEY` the engine's `/health`
reports `answer_configured: false` and `/answer/stream` returns the
`not_configured` error; preflight refuses to deploy in that state.

## Failure behavior

Rate limits and 5xx are retried with exponential backoff plus jitter; each
retry is logged by the engine. After `MHAB_LLM_MAX_RETRIES` the engine sends
the `model_busy` error (with `retries`) and the bot posts a friendly in-thread
notice naming the retry count — never a silent non-reply. Non-retryable
statuses (400, 401, 404) become `model_error`. The self-hosted gateway's own
upstream can blip (`litellm … Connection error` as HTTP 500); the retry policy
covers it.

## Verifying the connection

```bash
docker compose exec -T drive-search python -c "
import json, os, urllib.request
req = urllib.request.Request(
    os.environ['MHAB_LLM_BASE_URL'].rstrip('/') + '/chat/completions',
    data=json.dumps({'model': os.environ.get('MHAB_LLM_ANSWER_MODEL', 'qwen-flash-next'),
                     'messages': [{'role': 'user', 'content': 'Reply with exactly: pong'}],
                     'temperature': 0, 'max_tokens': 64}).encode(),
    headers={'Authorization': 'Bearer ' + os.environ['MHAB_LLM_API_KEY'],
             'Content-Type': 'application/json'})
print(json.load(urllib.request.urlopen(req, timeout=60))['choices'][0]['message']['content'])"
```

`deploy/scripts/smoke-test.sh` runs the same call (with retries) and checks
`answer_configured` on every deploy. A 401 means the key is absent or invalid;
a connection error points at the host's egress policy, not the engine.

## Data boundary

Prompts (conversation history bounded by `MHAB_LLM_MAX_HISTORY_TOKENS`) and
the retrieved evidence text leave the host toward the gateway on every
answered question. Real Drive data is approved for the test phase; revisit at
production review (a NUC-resident local LLM would keep it on-device). The key
lives only in `deploy/secrets/drive-search.env` (mode 0600); model ids belong
in the tracked example file.
