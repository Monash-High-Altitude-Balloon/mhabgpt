from __future__ import annotations

import asyncio
import logging
import random
from typing import Any

import httpx

from .settings import Settings


logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})


class ModelError(RuntimeError):
    """A model chat-completion call failed after the retry policy."""

    def __init__(self, message: str, *, attempts: int, retries: int) -> None:
        super().__init__(message)
        self.attempts = attempts
        # attempts actually made beyond the first, for log lines and tests.
        self.retries = retries


class LLMClient:
    """Minimal OpenAI-compatible chat-completions client.

    The production gateway is the team's self-hosted OpenAI-compatible
    endpoint (`LLM_BASE_URL`, Bearer `LLM_API_KEY`); any standard
    implementation works, including OpenCode Zen, so the bot can switch to a
    NUC-resident local LLM with env changes only.
    """

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._own_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=settings.llm_base_url,
            timeout=httpx.Timeout(settings.llm_timeout_seconds),
        )
        self._client.base_url = httpx.URL(settings.llm_base_url)
        self._client.headers.setdefault("Authorization", f"Bearer {settings.llm_api_key}")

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
        while attempts <= self.settings.llm_max_retries:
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
                        raise ModelError(
                            "the model response did not contain a message",
                            attempts=attempts,
                            retries=retries,
                        ) from exc
                    return content if isinstance(content, str) else str(content or "")
                if response.status_code not in RETRYABLE_STATUS_CODES:
                    raise ModelError(
                        f"the LLM gateway rejected the request with HTTP {response.status_code}",
                        attempts=attempts,
                        retries=retries,
                    )
                last_error = f"HTTP {response.status_code}"
                # Surface which limit the gateway reported when it is 429.
                if response.status_code == 429:
                    detail = _error_detail(response)
                    if detail:
                        last_error = f"HTTP 429 ({detail})"

            if attempts > self.settings.llm_max_retries:
                break
            retries += 1
            delay = min(
                self.settings.llm_retry_max_seconds,
                self.settings.llm_retry_base_seconds * (2 ** (retries - 1)),
            )
            delay *= 0.5 + random.random()  # exponential backoff with jitter
            logger.warning(
                "LLM call failed (%s); retry %d/%d in %.1fs",
                last_error,
                retries,
                self.settings.llm_max_retries,
                delay,
            )
            await asyncio.sleep(delay)

        raise ModelError(
            f"LLM call failed after {retries} retries: {last_error}",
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
