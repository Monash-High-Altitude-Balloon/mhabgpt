from __future__ import annotations

from typing import Any

import pytest
from conftest import FakeSidecar, FakeLLM

from mhab_slack_bot.bot import (
    RETRIEVAL_FAILURE_NOTICE,
    STILL_WORKING_NOTICE,
    BotState,
    MhabSlackBot,
    event_disposition,
)
from mhab_slack_bot.pipeline import RetrievalPipeline
from mhab_slack_bot.settings import Settings


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "SLACK_BOT_TOKEN": "xoxb-test",
        "SLACK_APP_TOKEN": "xapp-test",
        "LLM_BASE_URL": "https://gateway.example.test/v1",
        "LLM_API_KEY": "test-key",
        "MHAB_DRIVE_SERVICE_TOKEN": "test-service-token",
    }
    values.update(overrides)
    return Settings(**values)


class FakeSlack:
    def __init__(self) -> None:
        self.thread_messages: list[dict[str, Any]] = []
        self.posts: list[dict[str, Any]] = []
        self.updates: list[dict[str, Any]] = []
        self.deletes: list[dict[str, Any]] = []
        self.replies: list[dict[str, Any]] = []
        self.fail_post = False

    async def chat_postMessage(self, **kwargs: Any) -> dict[str, Any]:
        if self.fail_post:
            raise RuntimeError("slack api error")
        self.posts.append(kwargs)
        return {"ok": True, "ts": f"{len(self.posts)}.000100"}

    async def chat_update(self, **kwargs: Any) -> dict[str, Any]:
        self.updates.append(kwargs)
        return {"ok": True}

    async def chat_delete(self, **kwargs: Any) -> dict[str, Any]:
        self.deletes.append(kwargs)
        return {"ok": True}

    async def conversations_replies(self, **kwargs: Any) -> dict[str, Any]:
        return {"ok": True, "messages": self.replies}


def _bot(
    sidecar: FakeSidecar | None = None,
    llm: FakeLLM | None = None,
    slack: FakeSlack | None = None,
    **settings_overrides: Any,
) -> tuple[MhabSlackBot, FakeSlack]:
    settings = _settings(**settings_overrides)
    slack = slack or FakeSlack()
    pipeline = RetrievalPipeline(
        settings, llm or FakeLLM(), client=(sidecar or FakeSidecar()).transport()
    )
    state = BotState()
    bot = MhabSlackBot(settings, pipeline, slack, state)
    bot.bot_user_id = "UBOT"
    return bot, slack


def _mention(text: str = "what is the purge procedure?", **overrides: Any) -> dict[str, Any]:
    event: dict[str, Any] = {
        "type": "app_mention",
        "channel": "C1",
        "channel_type": "channel",
        "user": "U1",
        "ts": "1.000100",
        "text": f"<@UBOT> {text}",
    }
    event.update(overrides)
    return event


def test_disposition_rules():
    settings = _settings()
    assert event_disposition(_mention(), settings) == "mention"
    assert event_disposition({"type": "message", "channel_type": "im", "channel": "D1", "user": "U1", "text": "hi", "ts": "1"}, settings) == "dm"
    # Bot echoes and subtypes never trigger. An event with empty text is
    # skipped; a bare "<@UBOT>" mention still counts as text and is answered
    # by the pipeline's own "no question found" notice.
    assert event_disposition(_mention(bot_id="B1"), settings) is None
    assert event_disposition(_mention(subtype="message_changed"), settings) is None
    assert event_disposition({**_mention(), "text": ""}, settings) is None
    assert event_disposition({**_mention(), "text": "<@UBOT>"}, settings) == "mention"
    # Plain (non-mention) channel chatter never triggers.
    assert event_disposition({"type": "message", "channel_type": "channel", "channel": "C1", "text": "chat", "user": "U1", "ts": "1"}, settings) is None


def test_disposition_honor_allowlists():
    listed = _settings(SLACK_ALLOWED_CHANNEL_IDS="C1", SLACK_ALLOWED_USER_IDS="U1")
    assert event_disposition(_mention(), listed) == "mention"
    assert event_disposition(_mention(channel="C2"), listed) is None
    assert event_disposition(_mention(channel="C2"), _settings(SLACK_ALLOWED_CHANNEL_IDS="C1", SLACK_NON_ALLOWED_BEHAVIOR="reply")) == "non_allowed"
    assert event_disposition({"type": "message", "channel_type": "im", "channel": "D1", "user": "U9", "text": "hi", "ts": "1"}, listed) is None


@pytest.mark.anyio
async def test_mention_gets_a_thread_reply_and_clean_history():
    slack = FakeSlack()
    slack.replies = [
        {"ts": "0.000100", "user": "U1", "text": "<@UBOT> what is the purge procedure?"},
        {"ts": "0.000200", "user": "UBOT", "bot_id": "B1", "text": "Purge monthly (Procedure v2, 2026-11-01)."},
        {"ts": "1.000100", "user": "U1", "text": "<@UBOT> and the payload mass?"},
    ]
    llm = FakeLLM(
        replies=[
            '{"selected_file_ids":["file-a"],"search_queries":[]}',
            "Payload mass is 2,400 g per Procedure file-a.",
        ]
    )
    bot, slack = _bot(llm=llm, slack=slack)
    await bot.handle_event(_mention("and the payload mass?"))

    texts = [post["text"] for post in slack.posts]
    assert texts[0].startswith("MHAB-GPT is searching")  # status message
    assert texts[-1] == "Payload mass is 2,400 g per Procedure file-a."
    assert all(post.get("thread_ts") == "1.000100" for post in slack.posts)

    # The previous bot answer became assistant history with mentions stripped.
    history = llm.calls[1]["messages"][-2:]
    assert history[0] == {"role": "assistant", "content": "Purge monthly (Procedure v2, 2026-11-01)."}
    assert history[1] == {"role": "user", "content": "and the payload mass?"}
    # The status message is edited during progress and deleted before the answer.
    assert slack.updates and slack.deletes


@pytest.mark.anyio
async def test_final_answer_posts_a_slack_markdown_block():
    # The bot's text is the model's Markdown; a markdown block makes Slack
    # render it (**bold**, [label](url)) instead of showing raw syntax.
    slack = FakeSlack()
    answer = "**HASPP** stands for **High Altitude Student Platform**."
    bot, slack = _bot(llm=FakeLLM(replies=['{"selected_file_ids":["file-a"],"search_queries":[]}', answer]), slack=slack)
    await bot.handle_event(_mention("what is HASP"))

    final = slack.posts[-1]
    assert final["text"] == answer  # plain fallback for notifications/search
    assert final["blocks"] == [{"type": "markdown", "text": answer}]
    # Status/notice messages stay plain text.
    assert all("blocks" not in post for post in slack.posts[:-1])


@pytest.mark.anyio
async def test_sidecar_failure_posts_visible_fail_closed_error():
    bot, slack = _bot(sidecar=FakeSidecar(fail_with=503))
    await bot.handle_event(_mention())
    assert slack.posts[-1]["text"] == RETRIEVAL_FAILURE_NOTICE
    assert bot.state.drive_service_ok is False


@pytest.mark.anyio
async def test_status_message_survives_a_broken_slack_api():
    slack = FakeSlack()
    slack.fail_post = True  # even the status message cannot be created
    llm = FakeLLM(replies=['{"selected_file_ids":["file-a"],"search_queries":[]}', "answer"])
    bot, slack = _bot(llm=llm, slack=slack)
    await bot.handle_event(_mention())  # must not raise
    assert llm.calls  # retrieval and answer still ran


@pytest.mark.anyio
async def test_one_question_per_thread_at_a_time():
    bot, slack = _bot()
    lock = bot._lock_for("C1:1.000100")
    await lock.acquire()
    try:
        await bot.handle_event(_mention())
    finally:
        lock.release()
    assert [post["text"] for post in slack.posts] == [STILL_WORKING_NOTICE]


@pytest.mark.anyio
async def test_health_state_reflects_answer_success():
    bot, slack = _bot()
    bot.state.websocket_connected = True
    await bot.handle_event(_mention())
    payload = bot.state.as_dict()
    assert payload["status"] == "ok"
    assert payload["drive_service_ok"] is True
    assert payload["last_answer_at"] is not None


@pytest.mark.anyio
async def test_non_allowed_channel_replies_when_configured():
    bot, slack = _bot(SLACK_ALLOWED_CHANNEL_IDS="C9", SLACK_NON_ALLOWED_BEHAVIOR="reply")
    await bot.handle_event(_mention())
    assert slack.posts[-1]["text"] == "MHAB-GPT is not enabled in this channel yet."


@pytest.mark.anyio
async def test_bolt_event_registration_and_socket_mode_client_hooks():
    from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
    from slack_bolt.app.async_app import AsyncApp
    from mhab_slack_bot.__main__ import register_handlers

    app = AsyncApp(token="xoxb-test", signing_secret="test")
    bot, _ = _bot()
    register_handlers(app, bot)
    handler = AsyncSocketModeHandler(app, "xapp-test")
    assert hasattr(handler.client, "on_close_listeners")
    assert hasattr(handler.client, "on_error_listeners")
    assert callable(handler.client.is_connected)
