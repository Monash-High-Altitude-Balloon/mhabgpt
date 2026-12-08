from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
from typing import Any

from .pipeline import RetrievalUnavailableError, StatusCallback, Turn, trim_history
from .settings import Settings
from .llm import ModelError


logger = logging.getLogger(__name__)

RETRIEVAL_FAILURE_NOTICE = (
    "⚠️ MHAB Google Drive retrieval failed, so I did not answer from memory. "
    "Please try again; if it keeps failing, the Drive sidecar needs attention."
)
MODEL_BUSY_NOTICE_TEMPLATE = (
    "⚠️ The model gateway is busy or rate-limited right now, so there is no "
    "grounded answer yet (retried {retries} time(s)). Please try again in a "
    "few minutes."
)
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
        pipeline: Any,
        slack_client: Any,
        state: BotState,
    ) -> None:
        self.settings = settings
        self.pipeline = pipeline
        self.slack = slack_client
        self.state = state
        self.bot_user_id: str | None = None
        self._locks: dict[str, asyncio.Lock] = {}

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
        try:
            history = await self._thread_history(channel, event, thread_ts)
            question = str(event.get("text") or "").strip()
            answer = await self.pipeline.answer(history, status=status.emit)
        except RetrievalUnavailableError:
            await status.finish()
            self.state.drive_service_ok = False
            await self._post(channel, thread_ts, RETRIEVAL_FAILURE_NOTICE)
            return
        except ModelError as exc:
            await status.finish()
            logger.warning("Model gateway failure after retries: %s", exc)
            await self._post(
                channel, thread_ts, MODEL_BUSY_NOTICE_TEMPLATE.format(retries=exc.retries)
            )
            return
        except Exception:
            await status.finish()
            await self._post(channel, thread_ts, GENERIC_FAILURE_NOTICE)
            raise
        await status.finish()
        self.state.drive_service_ok = True
        self.state.last_answer_at = datetime.now(timezone.utc).isoformat()
        await self._post(channel, thread_ts, answer)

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
    ) -> list[Turn]:
        """Bounded thread history (newest-first) ending with the new question."""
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
        for message in replies:
            if message.get("ts") == event.get("ts"):
                continue
            text = str(message.get("text") or "").strip()
            if not text:
                continue
            is_bot = bool(message.get("bot_id")) or message.get("subtype") == "bot_message"
            if is_bot and self.bot_user_id and message.get("user") == self.bot_user_id:
                history.append({"role": "assistant", "content": text})
            elif is_bot:
                continue
            elif message.get("user") == self.bot_user_id:
                history.append({"role": "assistant", "content": text})
            else:
                history.append({"role": "user", "content": self._strip_mentions(text)})
        history = trim_history(history, self.settings.max_history_tokens)
        question = self._strip_mentions(str(event.get("text") or "").strip())
        if question:
            history.append({"role": "user", "content": question})
        return history

    def _strip_mentions(self, text: str) -> str:
        if not self.bot_user_id:
            return text
        return text.replace(f"<@{self.bot_user_id}>", "").strip()

    async def _post(self, channel: str, thread_ts: str | None, text: str) -> None:
        try:
            # The message text stays the plain fallback (notifications, search);
            # the markdown block asks Slack to render the model's Markdown
            # itself, instead of showing ** and raw [label](url) links.
            await self.slack.chat_postMessage(
                channel=channel,
                thread_ts=thread_ts,
                text=text[:39000],
                blocks=[{"type": "markdown", "text": text[:11900]}],
            )
        except Exception:
            logger.exception("Could not post the final reply to %s", channel)


class _StatusMessage:
    """The in-thread status message edited through the retrieval phases."""

    def __init__(self, slack_client: Any, channel: str, ts: str | None) -> None:
        self.slack = slack_client
        self.channel = channel
        self.ts = ts
        self.last_text: str | None = None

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
    """Periodic sidecar probe feeding BotState for the health endpoint."""
    bot.state.drive_service_ok = await bot.pipeline.health_ok()
