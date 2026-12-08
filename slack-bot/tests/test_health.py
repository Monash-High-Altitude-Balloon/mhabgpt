import pytest
from aiohttp.test_utils import TestClient, TestServer

from mhab_slack_bot.bot import BotState
from mhab_slack_bot.health import create_health_app


@pytest.mark.anyio
async def test_health_endpoint_reports_component_state():
    state = BotState()
    client = TestClient(TestServer(create_health_app(state)))
    await client.start_server()
    try:
        response = await client.get("/health")
        assert response.status == 503  # degraded until socket + sidecar are up
        payload = await response.json()
        assert payload["status"] == "degraded"
        assert payload["websocket_connected"] is False
        assert payload["drive_service_ok"] is False
        assert payload["last_answer_at"] is None

        state.websocket_connected = True
        state.drive_service_ok = True
        state.last_answer_at = "2026-12-07T00:00:00+00:00"
        response = await client.get("/health")
        assert response.status == 200
        payload = await response.json()
        assert payload["status"] == "ok"
        assert payload["last_answer_at"] == "2026-12-07T00:00:00+00:00"
    finally:
        await client.close()
