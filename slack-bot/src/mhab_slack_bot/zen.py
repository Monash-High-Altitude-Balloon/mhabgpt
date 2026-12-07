from __future__ import annotations

import asyncio
import logging
import random
from typing import Any

import httpx

from .settings import Settings


logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})


class ZenError(RuntimeError):
    """A Zen chat-completion call failed after the retry policy."""

    def __init__(self, message: str, *, attempts: int, retries: int) -> None:
        super().__init__(message)
        self.attempts = attempts
        # attempts actually made beyond the first, for log lines and tests.
        self.retries = retries


class ZenClient:
    """Minimal OpenAI-compatible chat-completions client for OpenCode Zen."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._own_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=settings.zen_base_url,
            timeout=httpx.Timeout(settings.zen_timeout_seconds),
        )
        self._client.base_url = httpx.URL(settings.zen_base_url)
        self._client.headers.setdefault("Authorization", f"Bearer {settings.opencode_api_key}")

    async def aclose(self) -> None:
        if self._own_client:
            await self._client.aclose()

    async def chat_completion(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        reasoning_effort: str = "",
        temperature: float = 0.0,
        max_tokens: int = 1200,
    ) -> str:
        """Return the assistant message content, retrying transient failures."""
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if reasoning_effort:
            payload["reasoning_effort"] = reasoning_effort

        attempts = 0
        retries = 0
        last_error = "unknown error"
        while attempts <= self.settings.zen_max_retries:
            attempts += 1
            try:
                response = await self._client.post("/chat/completions", json=payload)
            except httpx.HTTPError as exc:
                last_error = f"network error: {type(exc).__name__}"
                response = None
            else:
                if response.status_code == 200:
                    data = response.json()
                    try:
                        content = data["choices"][0]["message"]["content"]
                    except (KeyError, IndexError, TypeError) as exc:
                        raise ZenError(
                            "the Zen response did not contain a message",
                            attempts=attempts,
                            retries=retries,
                        ) from exc
                    return content if isinstance(content, str) else str(content or "")
                if response.status_code not in RETRYABLE_STATUS_CODES:
                    raise ZenError(
                        f"Zen rejected the request with HTTP {response.status_code}",
                        attempts=attempts,
                        retries=retries,
                    )
                last_error = f"HTTP {response.status_code}"
                # Surface which limit the free tier reported when it is 429.
                if response.status_code == 429:
                    detail = _error_detail(response)
                    if detail:
                        last_error = f"HTTP 429 ({detail})"

            if attempts > self.settings.zen_max_retries:
                break
            retries += 1
            delay = min(
                self.settings.zen_retry_max_seconds,
                self.settings.zen_retry_base_seconds * (2 ** (retries - 1)),
            )
            delay *= 0.5 + random.random()  # exponential backoff with jitter
            logger.warning(
                "Zen call failed (%s); retry %d/%d in %.1fs",
                last_error,
                retries,
                self.settings.zen_max_retries,
                delay,
            )
            await asyncio.sleep(delay)

        raise ZenError(
            f"Zen call failed after {retries} retries: {last_error}",
            attempts=attempts,
            retries=retries,
        )


def _error_detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        return str(error.get("type") or error.get("message") or "")[:120]
    return ""
