from __future__ import annotations

import asyncio
from contextlib import suppress
import logging

from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_bolt.app.async_app import AsyncApp

from .bot import BotState, MhabSlackBot, refresh_drive_health
from .cli import OpencodeCliClient
from .health import serve_health
from .pipeline import RetrievalPipeline
from .server import OpenCodeServer, ensure_server_credentials
from .settings import get_settings
from .zen import ZenClient


logger = logging.getLogger(__name__)

HEALTH_PROBE_INTERVAL_SECONDS = 30.0


def register_handlers(app: AsyncApp, bot: MhabSlackBot) -> None:
    """Wire Slack Events API handlers into the Bolt app.

    Bolt rejects subtype-qualified ``message.im``; register ``message`` and
    let ``event_disposition`` filter DMs (``channel_type == "im"``).
    """

    async def handle_payload(body: dict) -> None:
        event = body.get("event") or {}
        await bot.handle_event(event)

    app.event("app_mention")(handle_payload)
    app.event("message")(handle_payload)


async def run() -> None:
    settings = get_settings()
    state = BotState()

    server: OpenCodeServer | None = None
    if settings.model_backend == "cli":
        ensure_server_credentials()
        server = OpenCodeServer(settings)
        await server.start()
        state.model_backend = "cli"
        state.model_backend_ok = True
        model_client: object = OpencodeCliClient(settings)
    else:
        model_client = ZenClient(settings)
    pipeline = RetrievalPipeline(settings, model_client)  # type: ignore[arg-type]

    app = AsyncApp(
        token=settings.slack_bot_token,
        # ACK Socket Mode envelopes immediately so Slack does not retry after 3s
        # and trigger duplicate "Still working..." notices during Drive searches.
        process_before_response=False,
    )
    bot = MhabSlackBot(settings, pipeline, app.client, state)
    register_handlers(app, bot)

    # Probe the sidecar before connecting so a healthy stack can pass its
    # Compose healthcheck even while Slack is slow to accept the socket.
    await refresh_drive_health(bot)

    runner = await serve_health(state, settings.health_host, settings.health_port)
    handler = AsyncSocketModeHandler(app, settings.slack_app_token)

    async def on_close(code: object = None, reason: object = None) -> None:
        state.websocket_connected = False
        logger.warning("Socket Mode closed (code=%r, reason=%r)", code, reason)

    async def on_error(error: object) -> None:
        logger.error("Socket Mode error: %r", error)

    handler.client.on_close_listeners.append(on_close)
    handler.client.on_error_listeners.append(on_error)

    async def health_probe() -> None:
        while True:
            await asyncio.sleep(HEALTH_PROBE_INTERVAL_SECONDS)
            try:
                state.websocket_connected = await handler.client.is_connected()
            except Exception:
                state.websocket_connected = False
            try:
                await refresh_drive_health(bot)
            except Exception:
                state.drive_service_ok = False
            if server is not None:
                state.model_backend_ok = server.ready and await server.health()

    probe = asyncio.create_task(health_probe())
    try:
        await handler.connect_async()
        state.websocket_connected = await handler.client.is_connected()
        if bot.bot_user_id is None:
            try:
                auth = await app.client.auth_test()
                bot.bot_user_id = auth.get("user_id")
                logger.info("Authenticated as Slack user %s", bot.bot_user_id)
            except Exception:
                logger.exception("auth_test failed; mentions will keep their <@...> form")
        await refresh_drive_health(bot)
        logger.info(
            "Socket Mode connected; answering %s",
            "allowlisted events"
            if settings.slack_allowed_channel_ids or settings.slack_allowed_user_ids
            else "all channels and DMs (test phase)",
        )
        await asyncio.sleep(float("inf"))
    finally:
        probe.cancel()
        with suppress(asyncio.CancelledError):
            await probe
        with suppress(Exception):
            await handler.close_async()
        await runner.cleanup()
        await pipeline.aclose()
        await model_client.aclose()  # type: ignore[attr-defined]
        if server is not None:
            await server.stop()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("slack_bolt").setLevel(logging.WARNING)
    logging.getLogger("slack_sdk.socket_mode").setLevel(logging.WARNING)
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
