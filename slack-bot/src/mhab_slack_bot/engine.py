"""Client for the engine's ``POST /answer/stream`` (ADR-0009).

The engine owns retrieval, both model calls, citations and the fail-closed
rule; the bot only sends the conversation and renders what comes back. The
contract (request, ``progress``/``answer``/``error`` events) lives in
``drive-search/src/mhab_drive_search/schemas.py``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
import json
import logging
from typing import Any

import httpx

from .settings import Settings


logger = logging.getLogger(__name__)

# Contract bounds from schemas.AnswerRequest / ChatMessage.
MAX_MESSAGES = 100
MAX_CONTENT_CHARS = 20000
# Contract bounds from schemas.SlackContextMessage (ADR-0010).
MAX_CONTEXT_MESSAGES = 50
MAX_CONTEXT_AUTHOR_CHARS = 80
MAX_CONTEXT_TEXT_CHARS = 4000
# Contract bounds from schemas.SlackSearchMessage (ADR-0013).
MAX_SEARCH_MESSAGES = 20
MAX_SEARCH_CHANNEL_CHARS = 80

Turn = dict[str, str]
ContextTurn = dict[str, str]
SearchTurn = dict[str, str]
ProgressCallback = Callable[[dict[str, Any]], Awaitable[None]]


class EngineError(RuntimeError):
    """The engine (or the path to it) did not produce an answer.

    ``code`` is one of the engine's error codes (``retrieval_unavailable``,
    ``model_busy``, ``model_error``, ``not_configured``, ``bad_request``,
    ``internal_error``) or the bot-side ``engine_unreachable``.
    """

    def __init__(self, code: str, detail: str = "", *, retries: int | None = None) -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail
        self.retries = retries


def bounded_messages(history: list[Turn]) -> list[Turn]:
    """Clip the conversation to the contract bounds; the engine trims tokens."""
    messages = [
        {"role": m["role"], "content": m["content"][:MAX_CONTENT_CHARS]}
        for m in history
        if m.get("role") in {"user", "assistant"} and str(m.get("content", "")).strip()
    ]
    return messages[-MAX_MESSAGES:]


def bounded_context(context: list[ContextTurn] | None) -> list[ContextTurn]:
    """Clip channel background to the contract bounds (ADR-0010).

    Empty entries are dropped, so a bot with the feature off sends exactly the
    payload it sends today.
    """
    kept: list[ContextTurn] = []
    for item in context or []:
        author = str(item.get("author") or "").strip()[:MAX_CONTEXT_AUTHOR_CHARS]
        text = str(item.get("text") or "").strip()[:MAX_CONTEXT_TEXT_CHARS]
        if author and text:
            kept.append({"author": author, "text": text})
    return kept[-MAX_CONTEXT_MESSAGES:]


def bounded_search(search: list[SearchTurn] | None) -> list[SearchTurn]:
    """Clip Slack search hits to the contract bounds (ADR-0013).

    Empty entries are dropped, so a bot with the feature off sends exactly the
    payload it sends today. The most-relevant-first order from the Real-time
    Search API is kept; the engine trims inside its own budget.
    """
    kept: list[SearchTurn] = []
    for item in search or []:
        author = str(item.get("author") or "").strip()[:MAX_CONTEXT_AUTHOR_CHARS]
        channel = str(item.get("channel") or "").strip()[:MAX_SEARCH_CHANNEL_CHARS]
        text = str(item.get("text") or "").strip()[:MAX_CONTEXT_TEXT_CHARS]
        if author and channel and text:
            kept.append({"author": author, "channel": channel, "text": text})
    return kept[:MAX_SEARCH_MESSAGES]


class EngineClient:
    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._own_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(settings.engine_timeout_seconds, connect=10.0)
        )
        self._base = settings.mhab_drive_service_url.rstrip("/")

    async def aclose(self) -> None:
        if self._own_client:
            await self._client.aclose()

    async def health_ok(self) -> bool:
        """Engine reachable, Drive ready and the model gateway configured."""
        try:
            response = await self._client.get(f"{self._base}/health", timeout=5.0)
            body = response.json() if response.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            return False
        return body.get("status") == "ready" and body.get("answer_configured") is not False

    async def answer(
        self,
        history: list[Turn],
        on_progress: ProgressCallback,
        context: list[ContextTurn] | None = None,
        search: list[SearchTurn] | None = None,
    ) -> dict[str, Any]:
        """Return the engine's ``answer`` event, or raise ``EngineError``.

        ``context`` is optional recent-channel background (ADR-0010) and
        ``search`` optional Slack search hits (ADR-0013); each is omitted
        entirely when empty so an older engine sees the same payload.
        """
        messages = bounded_messages(history)
        payload: dict[str, Any] = {"messages": messages}
        rendered_context = bounded_context(context)
        if rendered_context:
            payload["context"] = rendered_context
        rendered_search = bounded_search(search)
        if rendered_search:
            payload["search"] = rendered_search
        try:
            async with self._client.stream(
                "POST",
                f"{self._base}/answer/stream",
                headers={"Authorization": f"Bearer {self.settings.mhab_drive_service_token}"},
                json=payload,
            ) as response:
                if response.status_code != 200:
                    raise EngineError("engine_unreachable", f"HTTP {response.status_code}")
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    event = json.loads(line[5:].strip())
                    kind = event.get("type")
                    if kind == "progress":
                        await on_progress(event)
                    elif kind == "answer":
                        return event
                    elif kind == "error":
                        raise EngineError(
                            str(event.get("code") or "internal_error"),
                            str(event.get("detail") or ""),
                            retries=event.get("retries"),
                        )
                    # Unknown event types are ignored (additive contract).
        except EngineError:
            raise
        except (httpx.HTTPError, ValueError) as exc:
            raise EngineError("engine_unreachable", type(exc).__name__) from exc
        raise EngineError("engine_unreachable", "the stream ended without an answer")


def describe_progress(event: dict[str, Any]) -> str:
    """Status-message text for one engine ``progress`` snapshot."""
    phase = event.get("phase", "starting")
    elapsed = int(event.get("elapsed_seconds") or 0)
    if phase == "metadata_index":
        return (
            f"Building the MHAB Drive metadata index ({elapsed}s elapsed, "
            f"{event.get('indexed_files', 0)} files, {event.get('indexed_folders', 0)} folders indexed)"
        )
    if phase == "metadata_changes":
        return f"Refreshing MHAB Drive changes ({elapsed}s elapsed)"
    if phase == "candidate_search":
        return (
            f"Shortlisting the MHAB Drive index ({elapsed}s elapsed, "
            f"{event.get('candidate_files', 0)} candidates)"
        )
    if phase == "content_search":
        return (
            f"Searching inside MHAB Drive documents ({elapsed}s elapsed, "
            f"{event.get('content_matches', 0)} content matches)"
        )
    if phase == "llm_planning":
        return (
            f"Selecting relevant Drive files ({elapsed}s elapsed, "
            f"{event.get('candidate_files', 0)} candidates reviewed)"
        )
    if phase in {"parsing", "complete"}:
        current = str(event.get("current_file") or "").strip()
        suffix = f": {current[:100]}" if current else ""
        return (
            f"Parsing MHAB Drive files ({elapsed}s elapsed, "
            f"{event.get('parsed_files', 0)}/{event.get('total_files', 0)} files parsed{suffix})"
        )
    if phase == "answering":
        return f"Drafting the answer from {event.get('sources', 0)} Drive source(s) ({elapsed}s elapsed)"
    return f"Searching the MHAB Drive ({elapsed}s elapsed)"
