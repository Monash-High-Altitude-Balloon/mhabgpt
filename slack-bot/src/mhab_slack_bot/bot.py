from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
import time
from typing import Any

from .engine import (
    ContextTurn,
    EngineError,
    MAX_CONTEXT_AUTHOR_CHARS,
    MAX_CONTEXT_TEXT_CHARS,
    MAX_SEARCH_CHANNEL_CHARS,
    SearchTurn,
    Turn,
    describe_progress,
)
from .mathblocks import build_answer_blocks
from .settings import Settings


logger = logging.getLogger(__name__)

# Display names are resolved once per user for the process; the cache is a
# bounded convenience, not an index (ADR-0010 keeps no persistent Slack state).
MAX_CACHED_DISPLAY_NAMES = 500


def _timestamp(value: object) -> float:
    """Slack message timestamps as seconds since the epoch; 0.0 when unusable."""
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return 0.0


RETRIEVAL_FAILURE_NOTICE = (
    "⚠️ MHAB Google Drive retrieval failed, so I did not answer from memory. "
    "Please try again; if it keeps failing, the Drive sidecar needs attention."
)
MODEL_BUSY_NOTICE_TEMPLATE = (
    "⚠️ The model gateway is busy or rate-limited right now, so there is no "
    "grounded answer yet (retried {retries} time(s)). Please try again in a "
    "few minutes."
)
ENGINE_UNREACHABLE_NOTICE = (
    "⚠️ The MHAB-GPT engine could not be reached, so I did not answer from memory. "
    "Please try again; if it keeps failing, the engine needs attention."
)
NO_QUESTION_NOTICE = "I did not find a question in this thread."
GENERIC_FAILURE_NOTICE = "⚠️ Something went wrong while answering this question. Please try again."
STILL_WORKING_NOTICE = "Still working on the previous question in this thread — one moment."


@dataclass
class BotState:
    """Shared state for the loopback health endpoint."""

    websocket_connected: bool = False
    drive_service_ok: bool = False
    last_answer_at: str | None = None
    _drive_probe_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    def as_dict(self) -> dict[str, Any]:
        healthy = self.websocket_connected and self.drive_service_ok
        return {
            "status": "ok" if healthy else "degraded",
            "websocket_connected": self.websocket_connected,
            "drive_service_ok": self.drive_service_ok,
            "last_answer_at": self.last_answer_at,
        }


def event_disposition(event: dict[str, Any], settings: Settings) -> str | None:
    """Return "dm"/"mention" when the event should be answered, else None.

    Pure filtering so the handler rules are testable without Slack:
    bot echoes and subtypes are ignored; channels answer only mentions and
    only inside the optional allowlists; DMs honor the optional user list.
    """
    if event.get("bot_id") or event.get("subtype"):
        return None
    text = str(event.get("text") or "").strip()
    if not text:
        return None
    channel_type = event.get("channel_type")
    if channel_type == "im":
        if settings.slack_allowed_user_ids and event.get("user") not in settings.slack_allowed_user_ids:
            return None
        return "dm"
    if event.get("type") == "app_mention":
        if settings.slack_allowed_channel_ids and event.get("channel") not in settings.slack_allowed_channel_ids:
            if settings.slack_non_allowed_behavior == "reply":
                return "non_allowed"
            return None
        return "mention"
    return None


class MhabSlackBot:
    """One grounded answer per qualifying Slack event, edited status included."""

    def __init__(
        self,
        settings: Settings,
        engine: Any,
        slack_client: Any,
        state: BotState,
        upload_client: Any = None,
    ) -> None:
        self.settings = settings
        self.engine = engine
        self.slack = slack_client
        self.state = state
        # Separate client for equation-PNG uploads (multipart POSTs to the
        # signed files upload URL, not the engine).
        self.uploads = upload_client
        self.bot_user_id: str | None = None
        self._locks: dict[str, asyncio.Lock] = {}
        self._display_names: dict[str, str] = {}
        self._channel_names: dict[str, str] = {}

    def _lock_for(self, key: str) -> asyncio.Lock:
        return self._locks.setdefault(key, asyncio.Lock())

    async def handle_event(self, event: dict[str, Any]) -> None:
        """Process one events-api event; never raise into the socket handler."""
        disposition = event_disposition(event, self.settings)
        if disposition is None:
            return
        channel = event.get("channel")
        if not channel:
            return
        if disposition == "non_allowed":
            with suppress(Exception):
                await self.slack.chat_postMessage(
                    channel=channel,
                    thread_ts=event.get("thread_ts") or event.get("ts"),
                    text="MHAB-GPT is not enabled in this channel yet.",
                )
            return

        thread_ts = event.get("thread_ts") or event.get("ts")
        lock = self._lock_for(f"{channel}:{thread_ts}")
        if lock.locked():
            with suppress(Exception):
                await self.slack.chat_postMessage(
                    channel=channel,
                    thread_ts=thread_ts,
                    text=STILL_WORKING_NOTICE,
                )
            return
        async with lock:
            try:
                await self._answer(channel=channel, event=event, thread_ts=thread_ts)
            except Exception:  # pragma: no cover - defensive top level
                logger.exception("Unhandled error while answering in %s", channel)
                with suppress(Exception):
                    await self.slack.chat_postMessage(
                        channel=channel, thread_ts=thread_ts, text=GENERIC_FAILURE_NOTICE
                    )

    async def _answer(
        self,
        *,
        channel: str,
        event: dict[str, Any],
        thread_ts: str | None,
    ) -> None:
        status = await self._create_status_message(channel, thread_ts)
        history, conversation_ts = await self._thread_history(channel, event, thread_ts)
        if not history or history[-1]["role"] != "user" or len(history[-1]["content"]) < 2:
            await status.finish()
            await self._post(channel, thread_ts, NO_QUESTION_NOTICE)
            return
        context = await self._channel_context(channel, event, thread_ts)
        search = await self._slack_search(history, channel, conversation_ts, event)
        try:
            result = await self.engine.answer(history, status.progress, context, search)
        except EngineError as exc:
            await status.finish()
            await self._post(channel, thread_ts, self._failure_notice(exc))
            return
        except Exception:
            await status.finish()
            await self._post(channel, thread_ts, GENERIC_FAILURE_NOTICE)
            raise
        await status.finish()
        self.state.drive_service_ok = True
        self.state.last_answer_at = datetime.now(timezone.utc).isoformat()
        await self._post(channel, thread_ts, str(result.get("markdown") or NO_QUESTION_NOTICE))

    def _failure_notice(self, exc: EngineError) -> str:
        """Map engine error codes to user-facing text; never answer instead."""
        logger.warning("Engine returned %s: %s", exc.code, exc.detail)
        if exc.code == "retrieval_unavailable":
            self.state.drive_service_ok = False
            return RETRIEVAL_FAILURE_NOTICE
        if exc.code == "engine_unreachable":
            self.state.drive_service_ok = False
            return ENGINE_UNREACHABLE_NOTICE
        if exc.code == "model_busy":
            return MODEL_BUSY_NOTICE_TEMPLATE.format(retries=exc.retries or 0)
        if exc.code == "bad_request":
            return NO_QUESTION_NOTICE
        return GENERIC_FAILURE_NOTICE

    async def _create_status_message(
        self, channel: str, thread_ts: str | None
    ) -> _StatusMessage:
        try:
            response = await self.slack.chat_postMessage(
                channel=channel,
                thread_ts=thread_ts,
                text="MHAB-GPT is searching the MHAB Drive…",
            )
            message_ts = (response or {}).get("ts")
        except Exception:
            message_ts = None
        return _StatusMessage(self.slack, channel, message_ts)

    async def _thread_history(
        self, channel: str, event: dict[str, Any], thread_ts: str | None
    ) -> tuple[list[Turn], set[str]]:
        """Thread history ending with the new question, plus its message IDs.

        The second value is the set of Slack message timestamps the
        conversation consumed (the asking event included), so the caller can
        tell a search hit from this conversation to one from elsewhere
        (ADR-0013). The engine trims the history itself.
        """
        replies: list[dict[str, Any]] = []
        if thread_ts:
            try:
                response = await self.slack.conversations_replies(
                    channel=channel, ts=thread_ts, limit=200
                )
                replies = list((response or {}).get("messages", []))
            except Exception as exc:
                logger.warning("Thread history failed for %s:%s (%s)", channel, thread_ts, exc)
        history: list[Turn] = []
        seen_ts: set[str] = {str(event.get("ts") or "")}
        for message in replies:
            seen_ts.add(str(message.get("ts") or ""))
            if message.get("ts") == event.get("ts"):
                continue
            text = str(message.get("text") or "").strip()
            if not text:
                continue
            is_bot = bool(message.get("bot_id")) or message.get("subtype") == "bot_message"
            if is_bot and self.bot_user_id and message.get("user") == self.bot_user_id:
                self._append_own_answer(history, text)
            elif is_bot:
                continue
            elif message.get("user") == self.bot_user_id:
                self._append_own_answer(history, text)
            else:
                history.append({"role": "user", "content": self._strip_mentions(text)})
        question = self._strip_mentions(str(event.get("text") or "").strip())
        if question:
            history.append({"role": "user", "content": question})
        return history, seen_ts

    def _append_own_answer(self, history: list[Turn], text: str) -> None:
        """Add MHAB-GPT's own earlier answer, clipped so it cannot dominate."""
        limit = self.settings.slack_thread_bot_answer_max_chars
        if limit <= 0:
            return
        clipped = text if len(text) <= limit else f"{text[:limit].rstrip()} […]"
        history.append({"role": "assistant", "content": clipped})

    async def _channel_context(
        self, channel: str, event: dict[str, Any], thread_ts: str | None
    ) -> list[ContextTurn]:
        """Recent channel messages as background for the answer (ADR-0010).

        Read with the bot token, so only channels this app has joined can
        appear. App-authored messages are excluded, which keeps MHAB-GPT's own
        answers out of its background: a previous answer must never become the
        evidence for the next one. Any failure yields no context, because
        context is optional while Drive retrieval stays mandatory.
        """
        if not self.settings.slack_context_enabled or event.get("channel_type") == "im":
            return []
        try:
            response = await self.slack.conversations_history(
                channel=channel, limit=self.settings.slack_context_limit
            )
        except Exception as exc:
            logger.warning("Channel history failed for %s (%s)", channel, exc)
            return []

        newest = _timestamp(event.get("ts"))
        oldest_allowed = newest - self.settings.slack_context_max_age_minutes * 60
        question_ts = str(event.get("ts") or "")
        context: list[ContextTurn] = []
        # Slack returns newest first; the engine expects oldest first.
        for message in reversed(list((response or {}).get("messages", []))):
            text = str(message.get("text") or "").strip()
            if not text or message.get("subtype") or message.get("bot_id"):
                continue
            author = str(message.get("user") or "")
            if not author or author == self.bot_user_id:
                continue
            ts = _timestamp(message.get("ts"))
            if str(message.get("ts") or "") == question_ts:
                continue  # the question itself is already the last history turn
            if newest and ts and ts < oldest_allowed:
                continue
            if thread_ts and str(message.get("thread_ts") or message.get("ts")) == thread_ts:
                continue  # the current thread is already the conversation
            context.append(
                {
                    "author": await self._display_name(author),
                    "text": self._strip_mentions(text)[:MAX_CONTEXT_TEXT_CHARS],
                }
            )
        return context[-self.settings.slack_context_limit :]

    async def _slack_search(
        self,
        history: list[Turn],
        channel: str,
        conversation_ts: set[str],
        event: dict[str, Any],
    ) -> list[SearchTurn]:
        """Slack messages matching the question, as answer background (ADR-0013).

        Runs the Real-time Search API (``assistant.search.context``) with the
        bot token and the ``action_token`` the asking event carries, so the
        workspace's public channels are searched most-relevant-first — Slack
        restricts the legacy ``search.messages`` to user tokens. App-authored
        messages and the asking conversation itself are excluded: like the
        channel context, a previous MHAB-GPT answer must never become the
        evidence for the next one. Any failure yields no hits, because search
        is optional while Drive retrieval stays mandatory.
        """
        if not self.settings.slack_search_enabled:
            return []
        question = history[-1]["content"].strip() if history else ""
        if len(question) < 3:
            return []
        action_token = str(event.get("action_token") or "")
        if not action_token:
            # A bot-token RTS call is only allowed for the interaction that
            # issued the token; without one there is nothing to search with.
            logger.debug("Slack event carried no action_token; skipping search")
            return []
        try:
            response = await self.slack.assistant_search_context(
                query=question,
                action_token=action_token,
                content_types=["messages"],
                include_bots=False,
                limit=self.settings.slack_search_limit,
            )
        except Exception as exc:
            logger.warning("Slack message search failed (%s)", exc)
            return []

        results = (response or {}).get("results") or {}
        hits: list[SearchTurn] = []
        seen: set[tuple[str, str]] = set()
        for match in list(results.get("messages", [])):
            text = str(match.get("content") or "").strip()
            if not text or match.get("is_author_bot"):
                continue
            author_id = str(match.get("author_user_id") or "")
            if not author_id or author_id == self.bot_user_id:
                continue
            channel_id = str(match.get("channel_id") or "")
            ts = str(match.get("message_ts") or "")
            if not channel_id or (channel_id, ts) in seen:
                continue
            if channel_id == channel and ts in conversation_ts:
                continue  # the asking conversation is already the history
            seen.add((channel_id, ts))
            author = str(match.get("author_name") or "").strip()
            label = str(match.get("channel_name") or "").strip().lstrip("#")
            hits.append(
                {
                    "author": (author or await self._display_name(author_id))[
                        :MAX_CONTEXT_AUTHOR_CHARS
                    ],
                    "channel": (label or await self._channel_label(channel_id))[
                        :MAX_SEARCH_CHANNEL_CHARS
                    ],
                    "text": self._strip_mentions(text)[:MAX_CONTEXT_TEXT_CHARS],
                }
            )
            if len(hits) >= self.settings.slack_search_limit:
                break
        return hits

    async def _channel_label(self, channel_id: str) -> str:
        """Channel name for a search hit, falling back to the channel ID.

        ``conversations.info`` needs the same scopes the history read already
        uses; without it the engine still gets a stable label. The value has
        no leading ``#`` — the engine renders ``#`` itself.
        """
        cached = self._channel_names.get(channel_id)
        if cached:
            return cached
        name = channel_id
        try:
            response = await self.slack.conversations_info(channel=channel_id)
            info = (response or {}).get("channel") or {}
            raw = str(info.get("name") or "").strip().lstrip("#")
            if raw:
                name = raw
        except Exception as exc:
            logger.debug(
                "conversations.info failed for %s (%s); using the channel ID", channel_id, exc
            )
        if len(self._channel_names) >= MAX_CACHED_DISPLAY_NAMES:
            self._channel_names.clear()
        self._channel_names[channel_id] = name[:MAX_SEARCH_CHANNEL_CHARS]
        return self._channel_names[channel_id]

    async def _display_name(self, user_id: str) -> str:
        """Display name for a channel message, falling back to the user ID.

        ``users.info`` needs the optional ``users:read`` scope; without it the
        engine still gets a stable, if less readable, author label.
        """
        cached = self._display_names.get(user_id)
        if cached:
            return cached
        name = user_id
        try:
            response = await self.slack.users_info(user=user_id)
            user = (response or {}).get("user") or {}
            profile = user.get("profile") or {}
            name = str(profile.get("display_name") or user.get("real_name") or "").strip() or user_id
        except Exception as exc:
            logger.debug("users.info failed for %s (%s); using the user ID", user_id, exc)
        if len(self._display_names) >= MAX_CACHED_DISPLAY_NAMES:
            self._display_names.clear()
        self._display_names[user_id] = name[:MAX_CONTEXT_AUTHOR_CHARS]
        return self._display_names[user_id]

    def _strip_mentions(self, text: str) -> str:
        if not self.bot_user_id:
            return text
        return text.replace(f"<@{self.bot_user_id}>", "").strip()

    async def _post(self, channel: str, thread_ts: str | None, text: str) -> None:
        try:
            # Slack renders no LaTeX anywhere (not even in markdown blocks),
            # so display math becomes small uploaded PNG image blocks and
            # inline math becomes Unicode text; the message text stays the
            # plain fallback (notifications, search).
            try:
                blocks, fallback = await build_answer_blocks(
                    text,
                    self.slack,
                    self.uploads,
                    images_enabled=self.settings.slack_math_images,
                )
            except Exception:  # pragma: no cover - defensive: never lose the answer
                logger.exception("Math layout failed; posting plain Markdown to %s", channel)
                blocks, fallback = [{"type": "markdown", "text": text[:11900]}], text
            await self.slack.chat_postMessage(
                channel=channel,
                thread_ts=thread_ts,
                text=fallback[:39000],
                blocks=blocks,
            )
        except Exception:
            logger.exception("Could not post the final reply to %s", channel)


class _StatusMessage:
    """The in-thread status message edited through the engine's progress phases."""

    # Slack's chat.update is rate limited; within one phase, edit at most this often.
    MIN_EDIT_INTERVAL_SECONDS = 3.0

    def __init__(self, slack_client: Any, channel: str, ts: str | None) -> None:
        self.slack = slack_client
        self.channel = channel
        self.ts = ts
        self.last_text: str | None = None
        self._last_phase: str | None = None
        self._last_edit = 0.0

    async def progress(self, event: dict[str, Any]) -> None:
        phase = str(event.get("phase", ""))
        now = time.monotonic()
        if phase == self._last_phase and now - self._last_edit < self.MIN_EDIT_INTERVAL_SECONDS:
            return
        self._last_phase = phase
        self._last_edit = now
        await self.emit(describe_progress(event))

    async def emit(self, description: str) -> None:
        if self.ts is None or description == self.last_text:
            return
        self.last_text = description
        try:
            await self.slack.chat_update(
                channel=self.channel, ts=self.ts, text=f"_{description}_"
            )
        except Exception:
            # Progress reporting must never change retrieval behavior.
            self.ts = None

    async def finish(self) -> None:
        if self.ts is None:
            return
        try:
            await self.slack.chat_delete(channel=self.channel, ts=self.ts)
        except Exception:
            with suppress(Exception):
                await self.slack.chat_update(
                    channel=self.channel, ts=self.ts, text="_MHAB Drive search finished._"
                )
        self.ts = None


async def refresh_drive_health(bot: MhabSlackBot) -> None:
    """Periodic engine probe feeding BotState for the health endpoint."""
    bot.state.drive_service_ok = await bot.engine.health_ok()
