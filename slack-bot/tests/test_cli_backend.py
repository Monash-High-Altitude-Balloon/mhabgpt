import asyncio
import json

import pytest

from mhab_slack_bot.cli import (
    ModelUnavailableError,
    OpencodeCliClient,
    parse_cli_output,
    render_prompt,
)
from mhab_slack_bot.server import OpenCodeServer, ensure_server_credentials
from mhab_slack_bot.settings import Settings


ENVIRONMENT = {
    "SLACK_BOT_TOKEN": "xoxb-test",
    "SLACK_APP_TOKEN": "xapp-test",
    "MHAB_DRIVE_SERVICE_TOKEN": "t" * 32,
    "ZEN_RETRY_BASE_SECONDS": "0.1",
    "ZEN_RETRY_MAX_SECONDS": "1",
}


def _settings(**overrides: str) -> Settings:
    return Settings(**{**ENVIRONMENT, **overrides})  # type: ignore[arg-type]


def _text_event(text: str) -> str:
    return json.dumps({"type": "text", "part": {"type": "text", "text": text}})


def _error_event(message: str) -> str:
    return json.dumps({"type": "error", "error": {"type": "unknown", "message": message}})


class FakeRunner:
    """Async stand-in for the subprocess call: yields scripted outcomes."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.commands: list[list[str]] = []

    async def __call__(self, command):
        self.commands.append(command)
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    @property
    def calls(self) -> int:
        return len(self.commands)


def test_build_command_uses_server_agent_and_free_model_prefix():
    client = OpencodeCliClient(_settings())
    command = client.build_command(model="mimo-v2.6-flash-free", prompt="hello")
    assert "run" in command
    assert "--server" in command and "http://127.0.0.1:4096" in command
    assert "--agent" in command and "mhab-chat" in command
    # Bare Zen ids get the opencode/ provider prefix the CLI requires.
    index = command.index("--model")
    assert command[index + 1] == "opencode/mimo-v2.6-flash-free"
    already_prefixed = client.build_command(model="opencode/big-pickle", prompt="x")
    assert already_prefixed[already_prefixed.index("--model") + 1] == "opencode/big-pickle"


def test_render_prompt_serializes_roles_as_sections():
    prompt = render_prompt(
        [
            {"role": "system", "content": "Answer only from evidence."},
            {"role": "user", "content": "How heavy is the payload?"},
            {"role": "assistant", "content": "Unknown yet."},
            {"role": "user", "content": "And the antenna?"},
        ]
    )
    assert prompt.startswith("### SYSTEM\nAnswer only from evidence.")
    assert "### ASSISTANT\nUnknown yet." in prompt
    assert prompt.endswith("### USER\nAnd the antenna?")


def test_parse_cli_output_last_text_wins_and_errors_are_surfaced():
    stdout = "\n".join([_text_event("first"), '{"type":"step_finish","part":{}}', _text_event("final")])
    assert parse_cli_output(stdout) == ("final", None)
    assert parse_cli_output("not json\n" + _error_event("ECONNREFUSED")) == (None, "ECONNREFUSED")
    # The CLI retries provider errors itself: an error event before the
    # final answer must not mask the answer (observed with free-limit 429s).
    mixed = "\n".join([_error_event("Free usage limit reached"), _text_event("pw-ok")])
    assert parse_cli_output(mixed) == ("pw-ok", "Free usage limit reached")
    assert parse_cli_output("") == (None, None)


@pytest.mark.anyio
async def test_chat_completion_returns_text_and_reuses_shared_client_shape():
    runner = FakeRunner([(0, _text_event("42 kg"))])
    client = OpencodeCliClient(_settings(), runner=runner)
    answer = await client.chat_completion(
        model="mimo-v2.6-flash-free",
        messages=[{"role": "user", "content": "weight?"}],
    )
    assert answer == "42 kg"
    assert runner.calls == 1
    await client.aclose()


@pytest.mark.anyio
async def test_error_events_retry_then_succeed():
    runner = FakeRunner([(1, _error_event("429 rate limited")), (0, _text_event("ok"))])
    client = OpencodeCliClient(_settings(ZEN_MAX_RETRIES="2"), runner=runner)
    assert await client.chat_completion(model="big-pickle", messages=[]) == "ok"
    assert runner.calls == 2


@pytest.mark.anyio
async def test_persistent_errors_fail_closed_with_retried_notice():
    runner = FakeRunner([(1, _error_event("provider overloaded"))])
    client = OpencodeCliClient(_settings(ZEN_MAX_RETRIES="2"), runner=runner)
    with pytest.raises(ModelUnavailableError, match="after 2 retries") as excinfo:
        await client.chat_completion(model="big-pickle", messages=[])
    assert excinfo.value.retries == 2
    assert "provider overloaded" in str(excinfo.value)
    assert runner.calls == 3


@pytest.mark.anyio
async def test_nonzero_exit_without_events_is_retried():
    runner = FakeRunner([(2, ""), (0, _text_event("recovered"))])
    client = OpencodeCliClient(_settings(ZEN_MAX_RETRIES="1"), runner=runner)
    assert await client.chat_completion(model="big-pickle", messages=[]) == "recovered"


@pytest.mark.anyio
async def test_timeout_is_retried_and_reported():
    runner = FakeRunner([asyncio.TimeoutError(), (0, _text_event("late ok"))])
    client = OpencodeCliClient(_settings(ZEN_MAX_RETRIES="1"), runner=runner)
    assert await client.chat_completion(model="big-pickle", messages=[]) == "late ok"


@pytest.mark.anyio
async def test_long_retry_after_fails_fast_without_burning_retry_budget():
    quota_err = json.dumps(
        {
            "type": "error",
            "error": {
                "type": "provider.free-limit",
                "message": "Free usage limit reached.",
                "retryAfterMs": 6_400_000,
            },
        }
    )
    runner = FakeRunner([(0, quota_err)])
    client = OpencodeCliClient(_settings(ZEN_MAX_RETRIES="5"), runner=runner)
    with pytest.raises(ModelUnavailableError, match="retry after ~107m") as excinfo:
        await client.chat_completion(model="mimo-v2.6-flash-free", messages=[])
    assert excinfo.value.retries == 0
    assert runner.calls == 1


@pytest.mark.anyio
async def test_missing_binary_fails_immediately_without_retries():
    client = OpencodeCliClient(_settings(), runner=FakeRunner([FileNotFoundError()]))
    client._binary = "/nonexistent/opencode"
    with pytest.raises(ModelUnavailableError, match="not found"):
        await client.chat_completion(model="big-pickle", messages=[])


def test_ensure_server_credentials_sets_shared_basic_auth(monkeypatch):
    monkeypatch.delenv("OPENCODE_SERVER_PASSWORD", raising=False)
    monkeypatch.delenv("OPENCODE_SERVER_USERNAME", raising=False)
    ensure_server_credentials()
    assert len(__import__("os").environ["OPENCODE_SERVER_PASSWORD"]) >= 24
    assert __import__("os").environ["OPENCODE_SERVER_USERNAME"] == "opencode"


class FakeProcess:
    returncode = None

    def terminate(self) -> None:
        self.returncode = 0

    async def wait(self) -> None:
        return None


@pytest.mark.anyio
async def test_server_command_and_stop_lifecycle():
    ensure_server_credentials()
    server = OpenCodeServer(_settings(), spawner=lambda command: _ok_process())
    assert server.build_command()[:2][-1] == "serve"
    assert "--port" in server.build_command()
    await server.stop()  # never started: no error


async def _ok_process():
    return FakeProcess()
