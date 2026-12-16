# ADR-0010: Recent Slack channel context is read with the bot token

- Status: Accepted
- Date: 2026-12-09
- Implementation: `context` in `schemas.AnswerRequest`, `render_context` in
  `drive-search/src/mhab_drive_search/answer.py`, and `_channel_context` in
  `slack-bot/src/mhab_slack_bot/bot.py`

## Context

MHAB-GPT answers from the MHAB Drive folder, and until now the only Slack text
it saw was the current thread (`conversations.replies`). A follow-up that
refers to something discussed a few minutes earlier in the channel therefore
arrives under-specified: the retrieval query is the raw message, and the answer
often asks the asker to repeat what is already on screen.

Reading Slack history needs a decision about identity. Slack also runs a hosted
MCP endpoint (`https://mcp.slack.com/mcp`, verified live 2026-12-09) and
community MCP servers exist, but the hosted endpoint authorises **as a user**
(`oauth.v2_user.access`, PKCE, refresh tokens): the readable history would
depend on one person's memberships, and a headless host would have to issue and
refresh that person's token.

## Decision

1. **Bot-token authentication.** Every Slack read uses the Slack app's own
   `xoxb-` bot token that already answers in Socket Mode. No per-user OAuth, no
   user session to refresh, and the identity that answers is the identity that
   reads.
2. **The bot stays the only Slack client** (the ADR-0009 boundary). The engine
   learns no Slack credential. The bot fetches recent messages with
   `conversations.history` and passes them to `POST /answer/stream` as a new
   optional `context` array of `{author, text}`, oldest first.
3. **MHAB-GPT does not read its own responses.** App-authored messages
   (`bot_id` present, or the app's own user) are excluded from channel context,
   so a previous answer cannot become the evidence for the next one. In the
   thread, where the bot's earlier answer is one side of the dialogue, it is
   kept but clipped to `SLACK_THREAD_BOT_ANSWER_MAX_CHARS`.
4. **Channel context is background, never evidence.** The engine renders it as
   one system message behind a `RECENT_SLACK_CONTEXT` header, inside its own
   budget (`MHAB_LLM_CONTEXT_TOKEN_BUDGET`), and attaches it to both the planner
   and the answer request so file selection sees the conversation too. Drive
   remains the only citable source, and the retrieval question is still the last
   user message.
5. **Context fails open, retrieval still fails closed.** A missing scope, rate
   limit or network error on `conversations.history` is logged and the answer
   proceeds on thread history alone.

Defaults are off (`SLACK_CONTEXT_ENABLED=false`), so merging changes nothing
until the app scopes are installed.

## Consequences

- Coverage is limited to channels the app has joined, which makes availability
  an operational choice (invite the app) rather than a code limit. Public
  channels need `channels:history`; private channels also need
  `groups:history`. `users:read` is optional and only improves the author label:
  without it `users.info` fails and the user ID is used.
- A bot that does not send `context`, and an engine that does not know it, both
  keep working: the field is optional and empty means today's behaviour, so the
  two services can be deployed in any order.
- One extra Web API call per answer, plus cached `users.info` lookups.
  `conversations.history` is rate limited, which is why the limit is a setting
  rather than a constant.
- Context competes with thread history inside one window, so both have separate
  budgets and the answer model is unchanged.
- Slack message text now reaches the model gateway in wider quantity than the
  question alone. The gateway is self-hosted (see
  [LLM gateway integration](../integrations/llm-gateway.md)), so this is more
  text on the same boundary, not a new third party.

## Alternatives considered

- **Hosted Slack MCP (`https://mcp.slack.com/mcp`).** Rejected here because it
  authorises as a user, which is the opposite of decision 1, and MHAB-GPT is a
  fixed retrieve-then-generate pipeline rather than an MCP client. MCP remains
  the right shape for interactive agents that want ad-hoc Slack access under
  their own operator's account.
- **A self-hosted community Slack MCP server** (for example
  `korotovsky/slack-mcp-server`, `ubie-oss/slack-mcp-server`). It would add a
  second runtime holding the same bot token, and no capability the documented
  Web API does not already provide (ADR-0004).
- **A persistent Slack index.** Deferred. The Drive rule of no local mirror
  (ADR-0003) is mirrored here: only an in-memory display-name cache exists. A
  message index is Phase 3, only if rate limits or latency actually bite.
