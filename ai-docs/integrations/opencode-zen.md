# OpenCode Zen integration

## Purpose

MHAB-GPT calls OpenCode Zen directly from the Slack bot through its
OpenAI-compatible API (`POST /chat/completions`). Zen replaces the
self-hosted LiteLLM gateway, which the outbound-only DMZ posture could not
reach (the rack gateway is a private address). Two model slots are
independently configurable:

| Slot | Default | Role |
| --- | --- | --- |
| `SLACK_PLANNER_MODEL` | `mimo-v2.6-flash-free` | Selects ≤5 file IDs from the shortlist (JSON only) |
| `SLACK_ANSWER_MODEL` | `mimo-v2.6-flash-free` | Grounded answer with Drive citations |

The LiteLLM proxy is sunset for this deployment; a NUC-internal proxy may
return later purely for usage tracking.

Official references:

- <https://opencode.ai/docs/zen/>
- <https://platform.openai.com/docs/api-reference/chat>

## Connection settings

| Setting | Value | Notes |
| --- | --- | --- |
| `ZEN_BASE_URL` | `https://opencode.ai/zen/v1` | API base URL; do not append `/chat/completions` |
| `OPENCODE_API_KEY` | required secret | Sent as `Authorization: Bearer …` |
| `ZEN_TIMEOUT_SECONDS` | `120` | Per call |
| `ZEN_MAX_RETRIES` | `5` | Applies to 408, 429, 500, 502, 503, 504 |
| `PLANNER_REASONING_EFFORT` | `none` | The planner only picks IDs; reasoning wastes the output budget |
| `ANSWER_REASONING_EFFORT` | `low` | Measured best quality/latency balance on the 2026-12-06 benchmark |

Requests are non-streaming JSON with `temperature: 0`, capped
`max_tokens`, and `reasoning_effort` included only when non-empty. The
`/v1/models` list is informational; the bot never enumerates models at
runtime, so a free-model id rename only needs an env change and restart.

## Free-tier behavior

Free `*-free` models share a usage limit. When it is exceeded Zen answers
HTTP 429 with a `FreeUsageLimitError`; the bot retries with exponential
backoff plus jitter (base `ZEN_RETRY_BASE_SECONDS`, ceiling
`ZEN_RETRY_MAX_SECONDS`), logs each retry, and after `ZEN_MAX_RETRIES`
posts a friendly in-thread error naming the retry count — never a silent
non-reply. The answer path failing closed this way is deliberate: the free
tier's rate limits are not an excuse to skip retrieval or fabricate.

## Verifying the connection

From the NUC (outbound 443 to `opencode.ai` must pass):

```bash
curl -sS "$ZEN_BASE_URL/models" | head -c 200
```

A successful live check is an answered @mention. A 401 means the key is
absent or invalid; a 429 storm means the free limit, not a configuration
error; a connection error points at the DMZ egress policy, not the bot.

## Data boundary

Prompts (thread history bounded by `MAX_HISTORY_TOKENS`) and the retrieved
evidence JSON leave the NUC toward `opencode.ai` on every answered question.
Real Drive data is approved for the test phase; revisit at production review.
Model IDs, not the key, belong in the tracked example file.
