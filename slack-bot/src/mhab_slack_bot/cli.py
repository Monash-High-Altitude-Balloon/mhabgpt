from __future__ import annotations

import asyncio
import json
import logging
import random
import shutil
from typing import Any

from .settings import Settings
from .zen import ZenError


logger = logging.getLogger(__name__)


class ModelUnavailableError(ZenError):
    """The model backend (CLI or Zen) is not usable; the bot fails closed."""


class OpencodeCliClient:
    """Chat completions through the bundled OpenCode CLI.

    The free `*-free` OpenCode models are an in-OpenCode tier: direct HTTP
    clients are throttled or refused, while the CLI (which *is* OpenCode)
    answers them keyless with the generous quota. This client runs
    ``opencode run`` against a loopback ``opencode serve`` for every call, so
    the process start is a few milliseconds and the model latency dominates.

    It presents the same ``chat_completion``/``aclose`` surface as
    :class:`~mhab_slack_bot.zen.ZenClient`, so the retrieval pipeline does not
    care which backend is configured. ``MODEL_BACKEND=http`` still uses the
    direct Zen HTTP client.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        runner: Any | None = None,
    ) -> None:
        self.settings = settings
        # ``runner`` performs the subprocess call; tests inject a fake. It is
        # an async callable returning (returncode, stdout_text).
        self._runner = runner or self._run_subprocess
        self._binary = shutil.which(settings.opencode_cli_path) or settings.opencode_cli_path

    def build_command(self, *, model: str, prompt: str) -> list[str]:
        cli_model = model if "/" in model else f"opencode/{model}"
        return [
            self._binary,
            "run",
            "--server",
            self.settings.opencode_server_url,
            "--agent",
            self.settings.opencode_agent,
            "--model",
            cli_model,
            "--format",
            "json",
            "--archived",
            "--auto",
            prompt,
        ]

    async def aclose(self) -> None:
        # The shared ``opencode serve`` is a Compose service, not our child.
        return None

    async def _run_subprocess(self, command: list[str]) -> tuple[int, str]:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, _ = await asyncio.wait_for(
                process.communicate(), timeout=self.settings.zen_timeout_seconds
            )
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise
        return process.returncode, stdout.decode("utf-8", "replace")

    async def chat_completion(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        reasoning_effort: str = "",
        temperature: float = 0.0,
        max_tokens: int = 1200,
    ) -> str:
        """Return the assistant text, retrying transient CLI failures.

        The free CLI tier surfaces rate limits and provider hiccups as an
        ``error`` event or a non-zero exit rather than an HTTP status, so the
        retry policy keys off those instead of the HTTP codes the Zen client
        uses. ``reasoning_effort``/``temperature``/``max_tokens`` are Zen HTTP
        knobs; the CLI free models ignore them, so they are accepted and
        dropped to keep the shared call signature.
        """
        prompt = render_prompt(messages)
        command = self.build_command(model=model, prompt=prompt)

        attempts = 0
        retries = 0
        last_error = "unknown error"
        while attempts <= self.settings.zen_max_retries:
            attempts += 1
            try:
                returncode, stdout = await self._runner(command)
            except asyncio.TimeoutError:
                last_error = f"timed out after {self.settings.zen_timeout_seconds:.0f}s"
            except FileNotFoundError:
                # Missing binary is permanent; do not burn the retry budget.
                raise ModelUnavailableError(
                    f"OpenCode CLI not found: {self._binary}",
                    attempts=attempts,
                    retries=retries,
                ) from None
            except OSError as exc:
                last_error = f"process error: {type(exc).__name__}"
            else:
                content, error_detail = parse_cli_output(stdout)
                if returncode == 0 and content is not None:
                    return content
                last_error = error_detail or (
                    f"exit {returncode} with no answer"
                    if returncode != 0
                    else "no answer in CLI output"
                )
                retry_after = extract_retry_after_seconds(stdout)
                if retry_after is not None and retry_after > self.settings.zen_retry_max_seconds:
                    minutes = max(1, int(round(retry_after / 60)))
                    logger.warning(
                        "OpenCode CLI quota exhausted (%s; retryAfter ~%dm) — failing fast without retries",
                        last_error,
                        minutes,
                    )
                    raise ModelUnavailableError(
                        f"OpenCode CLI call failed (retry after ~{minutes}m): {last_error}",
                        attempts=attempts,
                        retries=retries,
                    )

            if attempts > self.settings.zen_max_retries:
                break
            retries += 1
            delay = min(
                self.settings.zen_retry_max_seconds,
                self.settings.zen_retry_base_seconds * (2 ** (retries - 1)),
            )
            delay *= 0.5 + random.random()
            logger.warning(
                "OpenCode CLI call failed (%s); retry %d/%d in %.1fs",
                last_error,
                retries,
                self.settings.zen_max_retries,
                delay,
            )
            await asyncio.sleep(delay)

        raise ModelUnavailableError(
            f"OpenCode CLI call failed after {retries} retries: {last_error}",
            attempts=attempts,
            retries=retries,
        )


def render_prompt(messages: list[dict[str, str]]) -> str:
    """Serialize OpenAI chat turns into one prompt for ``opencode run``.

    The mhab-chat agent is a stateless responder with no conversation of its
    own, so every turn is passed inline with explicit role sections. The
    agent's own system prompt (from ``mhab-chat.md``) is added by OpenCode
    ahead of this text.
    """
    blocks: list[str] = []
    for message in messages:
        role = str(message.get("role") or "user").upper()
        content = str(message.get("content") or "").strip()
        if content:
            blocks.append(f"### {role}\n{content}")
    return "\n\n".join(blocks)


def extract_retry_after_seconds(stdout: str) -> float | None:
    """Return the provider's retryAfterMs in seconds when reported in an error event."""
    retry_after: float | None = None
    for line in stdout.splitlines():
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "error":
            err = event.get("error") or {}
            if isinstance(err, dict):
                ms = err.get("retryAfterMs")
                if isinstance(ms, (int, float)) and ms > 0:
                    retry_after = float(ms) / 1000.0
    return retry_after


def parse_cli_output(stdout: str) -> tuple[str | None, str | None]:
    """Extract the answer text or an error detail from ``--format json`` output.

    Returns ``(text, None)`` on success, ``(None, detail)`` when the stream
    carried only ``error`` events, and ``(None, None)`` when no text part was
    present (a non-answer). The CLI retries transient provider errors (free
    limits, 429s) itself, so a stream can hold an error event *and* a final
    answer: text always wins. Later text parts win over earlier ones.
    """
    text: str | None = None
    error_detail: str | None = None
    for line in stdout.splitlines():
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        etype = event.get("type")
        if etype == "text":
            part = event.get("part") or {}
            candidate = part.get("text") if isinstance(part, dict) else None
            if isinstance(candidate, str):
                text = candidate
        elif etype == "error":
            err = event.get("error") or {}
            if isinstance(err, dict):
                error_detail = str(
                    err.get("message") or err.get("type") or "unknown CLI error"
                )[:200]
            else:
                error_detail = "unknown CLI error"
    return text, error_detail
