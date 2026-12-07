from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import secrets
import shutil
from typing import Any
from urllib.parse import urlparse

import httpx

from .settings import Settings


logger = logging.getLogger(__name__)

# OpenCode's `run --server` and `serve` both read these from the environment:
# serve to require HTTP basic auth, run to send it. Setting them once in the
# bot process makes both the server child and every `opencode run` child agree.
_SERVER_PASSWORD_ENV = "OPENCODE_SERVER_PASSWORD"
_SERVER_USERNAME_ENV = "OPENCODE_SERVER_USERNAME"
_SERVER_USERNAME = "opencode"


def ensure_server_credentials() -> None:
    """Guarantee the loopback serve/run pair shares a basic-auth password."""
    os.environ.setdefault(_SERVER_USERNAME_ENV, _SERVER_USERNAME)
    if not os.environ.get(_SERVER_PASSWORD_ENV):
        os.environ[_SERVER_PASSWORD_ENV] = secrets.token_urlsafe(24)


class OpenCodeServer:
    """Owns the in-container ``opencode serve`` the CLI backend calls.

    The bot runs the free ``*-free`` models through ``opencode run --server``,
    which needs a reachable ``opencode serve``. Starting one per call is a few
    seconds of process startup, so we keep one shared server as a child of the
    bot for the process lifetime. It binds loopback only and is protected by
    HTTP basic auth (see :func:`ensure_server_credentials`).
    """

    def __init__(
        self,
        settings: Settings,
        *,
        spawner: Any | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        parsed = urlparse(settings.opencode_server_url)
        self.host = parsed.hostname or "127.0.0.1"
        self.port = parsed.port or 4096
        self.base_url = f"http://{self.host}:{self.port}"
        self._binary = (
            shutil.which(settings.opencode_cli_path) or settings.opencode_cli_path
        )
        self._spawner = spawner or self._spawn_process
        self._client = client or httpx.AsyncClient(
            auth=(_SERVER_USERNAME, os.environ.get(_SERVER_PASSWORD_ENV, "")),
            timeout=httpx.Timeout(5.0),
        )
        self._process: Any | None = None
        self._ready = False

    def build_command(self) -> list[str]:
        return [
            self._binary,
            "serve",
            "--hostname",
            self.host,
            "--port",
            str(self.port),
        ]

    async def _spawn_process(self, command: list[str]) -> Any:
        return await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )

    @property
    def running(self) -> bool:
        return self._process is not None and getattr(self._process, "returncode", None) is None

    @property
    def ready(self) -> bool:
        return self._ready and self.running

    async def health(self) -> bool:
        """True when the serve child answers its unauthenticated liveness
        endpoint. The `/api/*` routes speak OpenCode's own basic-auth scheme
        (which `opencode run` handles internally); `/global/health` is the
        stable unauthenticated liveness path, and child liveness is covered
        by the `running` check."""
        if not self.running:
            return False
        try:
            response = await self._client.get(f"{self.base_url}/global/health")
        except httpx.HTTPError:
            return False
        return response.status_code == 200

    async def start(self, *, timeout_seconds: float = 30.0) -> None:
        command = self.build_command()
        self._process = await self._spawner(command)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_seconds
        while loop.time() < deadline:
            if self.running and await self.health():
                self._ready = True
                logger.info("OpenCode CLI server ready at %s", self.base_url)
                return
            if not self.running:
                raise RuntimeError(
                    f"OpenCode CLI server exited during startup (code={self._process.returncode})"
                )
            await asyncio.sleep(0.5)
        raise RuntimeError(f"OpenCode CLI server did not become ready at {self.base_url}")

    async def stop(self) -> None:
        self._ready = False
        process = self._process
        self._process = None
        if process is None:
            return
        if getattr(process, "returncode", None) is None:
            with contextlib.suppress(ProcessLookupError):
                process.terminate()
            with contextlib.suppress(asyncio.TimeoutError, Exception):
                await asyncio.wait_for(process.wait(), timeout=5)
            if getattr(process, "returncode", None) is None:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
        with contextlib.suppress(Exception):
            await self._client.aclose()
