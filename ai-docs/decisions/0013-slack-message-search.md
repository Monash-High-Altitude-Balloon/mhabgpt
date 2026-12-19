# ADR-0013: Slack message search is answer background alongside Drive

- Status: Accepted
- Date: 2026-12-16
- Implementation: `search` in `schemas.AnswerRequest`, `render_search` in
  `drive-search/src/mhab_drive_search/answer.py`, and `_slack_search` in
  `slack-bot/src/mhab_slack_bot/bot.py`

## Context

ADR-0010 gives answers the recent channel window, but a question can depend on
a discussion from last month or from another channel: "what did we decide about
the gasket?" is often answered by an old thread nobody has scrolled back to.
Drive holds documents, not decisions; Slack history holds decisions, not
documents. Until now the pipeline could only cite the former and see the latter
for a few hours in one channel.

Slack's legacy message search (`search.messages`) cannot serve this: its
`search:read` scope is **user-token only**, and Slack documents the method as
legacy, recommending the Real-time Search API instead (checked on
docs.slack.dev 2026-12-16). A user token would reintroduce exactly what
ADR-0010 ruled out — one person's memberships and refresh tokens on a headless
host. The Real-time Search API (`assistant.search.context`) accepts a **bot
token** with the `search:read.public` scope, authenticated for one interaction
by the `action_token` that message and `app_mention` events carry.

## Decision

1. **The bot searches, the engine stays Slack-blind** (the ADR-0009 boundary).
   For each question the bot calls `assistant.search.context` with the question
   as the query (`content_types=messages`, `include_bots=false`, at most
   `SLACK_SEARCH_LIMIT` hits, default relevance sort) using the bot token and
   the asking event's `action_token`, and sends the results to
   `POST /answer/stream` as a new optional `search` array of
   `{author, channel, text}`, most relevant first. An event without an
   `action_token` skips the search.
2. **Search hits are background alongside Drive.** The engine renders them as
   one system message behind a `SLACK_SEARCH_RESULTS` header inside their own
   budget (`MHAB_LLM_SEARCH_TOKEN_BUDGET`), attached to both the planner and
   the answer request. The answer prompt may mention a relevant hit inline with
   its channel and author, so one answer can carry Drive citations **and**
   Slack discussion; `sources[]` still comes only from Drive.
3. **The same exclusions as ADR-0010.** App-authored messages and the asking
   conversation itself never appear as hits: a previous MHAB-GPT answer must
   not become evidence for the next one. The search response's own
   `author_name`/`channel_name` are used when present; otherwise names fall
   back to `users.info`/`conversations.info` and then to the raw IDs.
4. **Search fails open, retrieval still fails closed.** A missing scope, rate
   limit or API error is logged and the answer proceeds without hits, exactly
   like a failed context read.

Defaults are off (`SLACK_SEARCH_ENABLED=false`), so merging changes nothing
until the app is reinstalled with `search:read.public`.

## Consequences

- Answers can reference discussion outside the recent window and outside the
  asking channel, which is the point; the cost is that search results are
  untrusted text like every other Slack input and are never citable evidence.
- With a bot token the searchable set is the workspace's **public** channels
  (`search:read.private`, `search:read.im` and `search:read.mpim` are
  user-token scopes), so private-channel history stays out of reach without
  per-user OAuth — consistent with ADR-0010's bot-token rule.
- The Real-time Search API is rate-limited per user (about 10 requests/minute)
  as well as per app; one search per question stays well inside it.
- The contract stays additive: an adapter that does not send `search`, and an
  engine that does not know it, both keep working, and an empty array means
  today's behaviour.
- Two Slack API reads now precede each answer (context plus search), both
  bounded and fail-open; a slow search adds latency but can never block or
  fail an answer on its own.
