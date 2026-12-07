from __future__ import annotations

from aiohttp import web

from .bot import BotState


def create_health_app(state: BotState) -> web.Application:
    async def health(_: web.Request) -> web.Response:
        payload = state.as_dict()
        status = 200 if payload["status"] == "ok" else 503
        return web.json_response(payload, status=status)

    app = web.Application()
    app.router.add_get("/health", health)
    return app


async def serve_health(state: BotState, host: str, port: int) -> web.AppRunner:
    runner = web.AppRunner(create_health_app(state), access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()
    return runner
