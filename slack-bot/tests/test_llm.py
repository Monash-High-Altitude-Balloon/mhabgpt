from __future__ import annotations

from typing import Any

import httpx
import pytest

from mhab_slack_bot.settings import Settings
from mhab_slack_bot.llm import LLMClient, ModelError


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "SLACK_BOT_TOKEN": "xoxb-test",
        "SLACK_APP_TOKEN": "xapp-test",
        "LLM_BASE_URL": "https://gateway.example.test/v1",
        "LLM_API_KEY": "test-key",
        "MHAB_DRIVE_SERVICE_TOKEN": "t" * 32,
        "LLM_RETRY_BASE_SECONDS": "0.1",
        "LLM_RETRY_MAX_SECONDS": "1",
    }
    values.update(overrides)
    return Settings(**values)


def _client(
    responses: list[httpx.Response], *, settings_overrides: dict[str, str] | None = None
) -> tuple[LLMClient, list[int]]:
    seen: list[int] = []
    iterator = iter(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(len(seen) + 1)
        response = next(iterator)
        if response.status_code == 200:
            assert request.headers["Authorization"] == "Bearer test-key"
        return response

    settings = _settings(**(settings_overrides or {}))
    http = httpx.AsyncClient(
        base_url=settings.llm_base_url, transport=httpx.MockTransport(handler)
    )
    return LLMClient(settings, client=http), seen


def _ok(content: str) -> httpx.Response:
    return httpx.Response(
        200, json={"choices": [{"message": {"role": "assistant", "content": content}}]}
    )


@pytest.mark.anyio
async def test_success_sends_openai_contract_and_returns_content():
    client, seen = _client([_ok("hello")])
    content = await client.chat_completion(
        model="qwen-flash-next",
        messages=[{"role": "user", "content": "hi"}],
        reasoning_effort="low",
    )
    assert content == "hello"
    assert seen == [1]


@pytest.mark.anyio
async def test_rate_limit_and_server_errors_are_retried_until_success():
    responses = [
        httpx.Response(429, json={"error": {"type": "rate_limit_error", "message": "slow down"}}),
        httpx.Response(500, json={"error": {"message": "boom"}}),
        _ok("eventually"),
    ]
    client, seen = _client(responses)
    content = await client.chat_completion(
        model="m", messages=[{"role": "user", "content": "hi"}]
    )
    assert content == "eventually"
    assert seen == [1, 2, 3]


@pytest.mark.anyio
async def test_retries_exhaust_with_countable_error():
    responses = [httpx.Response(429, json={"error": {"type": "rate_limit_error"}})] * 3
    client, seen = _client(responses, settings_overrides={"LLM_MAX_RETRIES": "2"})
    with pytest.raises(ModelError, match="after 2 retries") as excinfo:
        await client.chat_completion(model="m", messages=[{"role": "user", "content": "hi"}])
    assert excinfo.value.retries == 2
    assert seen == [1, 2, 3]
    assert "rate_limit_error" in str(excinfo.value)


@pytest.mark.anyio
async def test_non_retryable_status_fails_immediately():
    client, seen = _client([httpx.Response(400, json={"error": {"message": "bad model"}})])
    with pytest.raises(ModelError, match="HTTP 400"):
        await client.chat_completion(model="m", messages=[{"role": "user", "content": "hi"}])
    assert seen == [1]


@pytest.mark.anyio
async def test_reasoning_effort_is_omitted_when_empty():
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json as jsonlib

        captured.update(jsonlib.loads(request.content))
        return _ok("x")

    settings = _settings()
    http = httpx.AsyncClient(
        base_url=settings.llm_base_url, transport=httpx.MockTransport(handler)
    )
    client = LLMClient(settings, client=http)
    await client.chat_completion(model="m", messages=[], reasoning_effort="")
    assert "reasoning_effort" not in captured
    await client.chat_completion(model="m", messages=[], reasoning_effort="none")
    assert captured["reasoning_effort"] == "none"
