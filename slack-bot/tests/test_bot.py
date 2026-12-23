from __future__ import annotations

from typing import Any

import pytest
from conftest import FakeEngine, answer_event, progress_event

from mhab_slack_bot.bot import (
    ENGINE_UNREACHABLE_NOTICE,
    GENERIC_FAILURE_NOTICE,
    NO_QUESTION_NOTICE,
    RETRIEVAL_FAILURE_NOTICE,
    STILL_WORKING_NOTICE,
    BotState,
    MhabSlackBot,
    event_disposition,
)
from mhab_slack_bot.engine import EngineClient
from mhab_slack_bot.settings import Settings


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "SLACK_BOT_TOKEN": "xoxb-test",
        "SLACK_APP_TOKEN": "xapp-test",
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
        # Channel history for ADR-0010 context, newest first as Slack returns it.
        self.channel_messages: list[dict[str, Any]] = []
        self.history_error: Exception | None = None
        self.history_calls: list[dict[str, Any]] = []
        # Display names; a missing entry stands for the optional users:read scope.
        self.names: dict[str, str] = {}
        # Slack message search for ADR-0013, most relevant first as the
        # Real-time Search API returns it.
        self.search_matches: list[dict[str, Any]] = []
        self.search_error: Exception | None = None
        self.search_calls: list[dict[str, Any]] = []
        # Channel names for search labels; a missing entry stands for a channel
        # whose name cannot be read, so the ID is used instead.
        self.channels: dict[str, str] = {}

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

    async def conversations_history(self, **kwargs: Any) -> dict[str, Any]:
        self.history_calls.append(kwargs)
        if self.history_error is not None:
            raise self.history_error
        return {"ok": True, "messages": self.channel_messages}

    async def users_info(self, *, user: str) -> dict[str, Any]:
        if user not in self.names:
            raise RuntimeError("missing scope: users:read")
        return {"ok": True, "user": {"profile": {"display_name": self.names[user]}}}

    async def assistant_search_context(self, **kwargs: Any) -> dict[str, Any]:
        self.search_calls.append(kwargs)
        if self.search_error is not None:
            raise self.search_error
        return {"ok": True, "results": {"messages": self.search_matches}}

    async def conversations_info(self, *, channel: str) -> dict[str, Any]:
        if channel not in self.channels:
            raise RuntimeError("channel not visible")
        return {"ok": True, "channel": {"name": self.channels[channel]}}


def _bot(
    engine: FakeEngine | None = None,
    slack: FakeSlack | None = None,
    **settings_overrides: Any,
) -> tuple[MhabSlackBot, FakeSlack]:
    settings = _settings(**settings_overrides)
    slack = slack or FakeSlack()
    client = EngineClient(settings, client=(engine or FakeEngine()).client())
    state = BotState()
    bot = MhabSlackBot(settings, client, slack, state)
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
    engine = FakeEngine(events=[progress_event("starting"), progress_event("answering", 4, sources=1),
                                answer_event("Payload mass is 2,400 g per Procedure file-a.")])
    bot, slack = _bot(engine=engine, slack=slack)
    await bot.handle_event(_mention("and the payload mass?"))

    texts = [post["text"] for post in slack.posts]
    assert texts[0].startswith("MHAB-GPT is searching")  # status message
    assert texts[-1] == "Payload mass is 2,400 g per Procedure file-a."
    assert all(post.get("thread_ts") == "1.000100" for post in slack.posts)

    # The engine receives the whole conversation, mentions stripped, ending
    # with the new question; the previous bot answer is assistant history.
    messages = engine.requests[0]["messages"]
    assert messages == [
        {"role": "user", "content": "what is the purge procedure?"},
        {"role": "assistant", "content": "Purge monthly (Procedure v2, 2026-11-01)."},
        {"role": "user", "content": "and the payload mass?"},
    ]
    # The status message is edited from progress events and deleted before the answer.
    assert any("Drafting the answer" in u["text"] for u in slack.updates)
    assert slack.deletes


@pytest.mark.anyio
async def test_final_answer_posts_a_slack_markdown_block():
    # The engine's Markdown goes into a markdown block so Slack renders it.
    answer = "**HASPP** stands for **High Altitude Student Platform**."
    bot, slack = _bot(engine=FakeEngine(events=[answer_event(answer)]))
    await bot.handle_event(_mention("what is HASP"))

    final = slack.posts[-1]
    assert final["text"] == answer  # plain fallback for notifications/search
    assert final["blocks"] == [{"type": "markdown", "text": answer}]
    assert all("blocks" not in post for post in slack.posts[:-1])


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("event", "notice", "drive_ok"),
    [
        ({"type": "error", "code": "retrieval_unavailable", "detail": "Drive down"}, RETRIEVAL_FAILURE_NOTICE, False),
        ({"type": "error", "code": "model_busy", "detail": "429", "retries": 5}, "retried 5 time(s)", None),
        ({"type": "error", "code": "model_error", "detail": "401"}, GENERIC_FAILURE_NOTICE, None),
        ({"type": "error", "code": "not_configured", "detail": "no gateway"}, GENERIC_FAILURE_NOTICE, None),
        ({"type": "error", "code": "bad_request", "detail": "no question"}, NO_QUESTION_NOTICE, None),
        ({"type": "error", "code": "a_future_code", "detail": "?"}, GENERIC_FAILURE_NOTICE, None),
    ],
)
async def test_engine_errors_map_to_fail_closed_notices(event, notice, drive_ok):
    bot, slack = _bot(engine=FakeEngine(events=[progress_event("starting"), event]))
    await bot.handle_event(_mention())
    assert notice in slack.posts[-1]["text"]
    if drive_ok is not None:
        assert bot.state.drive_service_ok is drive_ok


@pytest.mark.anyio
@pytest.mark.parametrize(
    "engine",
    [
        FakeEngine(status_code=503),
        FakeEngine(raise_error=__import__("httpx").ConnectError("refused")),
        FakeEngine(events=[progress_event("starting")]),  # stream ends without an answer
    ],
)
async def test_unreachable_engine_fails_closed(engine):
    bot, slack = _bot(engine=engine)
    await bot.handle_event(_mention())
    assert slack.posts[-1]["text"] == ENGINE_UNREACHABLE_NOTICE
    assert bot.state.drive_service_ok is False


@pytest.mark.anyio
async def test_bare_mention_asks_for_a_question_without_calling_the_engine():
    engine = FakeEngine()
    bot, slack = _bot(engine=engine)
    await bot.handle_event({**_mention(), "text": "<@UBOT>"})
    assert slack.posts[-1]["text"] == NO_QUESTION_NOTICE
    assert engine.requests == []


@pytest.mark.anyio
async def test_status_message_survives_a_broken_slack_api():
    slack = FakeSlack()
    slack.fail_post = True  # even the status message cannot be created
    engine = FakeEngine()
    bot, slack = _bot(engine=engine, slack=slack)
    await bot.handle_event(_mention())  # must not raise
    assert engine.requests  # the engine still ran


@pytest.mark.anyio
async def test_long_threads_are_clipped_to_the_contract_bounds():
    slack = FakeSlack()
    slack.replies = [{"ts": f"0.{i:06d}", "user": "U1", "text": "x" * 30000} for i in range(150)]
    engine = FakeEngine()
    bot, slack = _bot(engine=engine, slack=slack)
    await bot.handle_event(_mention("latest question"))
    messages = engine.requests[0]["messages"]
    assert len(messages) == 100
    assert messages[-1] == {"role": "user", "content": "latest question"}
    assert max(len(m["content"]) for m in messages) <= 20000


@pytest.mark.anyio
async def test_engine_health_requires_ready_and_answer_configured():
    ready, _ = _bot()
    assert await ready.engine.health_ok() is True
    unconfigured, _ = _bot(engine=FakeEngine(health={"status": "ready", "authorized": True, "root_verified": True, "answer_configured": False}))
    assert await unconfigured.engine.health_ok() is False
    pending, _ = _bot(engine=FakeEngine(health={"status": "verification_pending", "authorized": True, "root_verified": False}))
    assert await pending.engine.health_ok() is False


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


@pytest.mark.anyio
async def test_cpd_command_acknowledges_with_fixed_form_link():
    from mhab_slack_bot.__main__ import handle_cpd_command

    responses = []

    async def ack(response):
        responses.append(response)

    await handle_cpd_command(ack)

    expected_url = (
        "https://docs.google.com/forms/d/e/"
        "1FAIpQLSf7uz_rk3g2wNB9dvH6V4GIufPUuD_8svtPHJRDMHTDQUIE9g/viewform"
    )
    assert responses == [{"text": expected_url, "response_type": "ephemeral"}]


def test_cpd_command_is_registered():
    from mhab_slack_bot.__main__ import handle_cpd_command, register_handlers

    class Registry:
        def __init__(self):
            self.commands = {}

        def event(self, _name):
            return lambda handler: handler

        def command(self, name):
            def register(handler):
                self.commands[name] = handler
                return handler

            return register

    registry = Registry()
    bot, _ = _bot()
    register_handlers(registry, bot)

    assert registry.commands == {"/cpd": handle_cpd_command}


# --- Recent channel context for grounded answers (ADR-0010) ----------------

NOW_TS = 1_700_000_000.0


def _ts(seconds_ago: float = 0.0) -> str:
    """A Slack-style timestamp relative to the question."""
    return f"{NOW_TS - seconds_ago:.6f}"


def _channel_message(text: str, *, user: str = "U9", ts: str, **extra: Any) -> dict[str, Any]:
    message: dict[str, Any] = {"text": text, "user": user, "ts": ts}
    message.update(extra)
    return message


@pytest.mark.anyio
async def test_context_is_off_by_default_and_never_reads_channel_history():
    engine = FakeEngine()
    bot, slack = _bot(engine=engine)
    await bot.handle_event(_mention(ts=_ts()))

    assert engine.requests[0].get("context") is None  # payload unchanged for old engines
    assert slack.history_calls == []


@pytest.mark.anyio
async def test_context_excludes_the_bots_own_messages_and_keeps_oldest_first():
    engine = FakeEngine()
    slack = FakeSlack()
    slack.names = {"U2": "Ada", "U3": "Grace"}
    # Newest first, exactly as conversations.history returns them.
    slack.channel_messages = [
        _channel_message("<@UBOT> how heavy is the fill?", user="U1", ts=_ts(0)),
        _channel_message("Purge monthly per the procedure", user="UBOT", bot_id="B1", ts=_ts(60)),
        _channel_message("the payload door is the heavy one", user="U3", ts=_ts(120)),
        _channel_message("build passed", bot_id="B2", ts=_ts(180)),
        _channel_message("we renamed the harness today", user="U2", ts=_ts(240)),
    ]
    bot, _ = _bot(engine=engine, slack=slack, SLACK_CONTEXT_ENABLED="true")
    await bot.handle_event(_mention("how heavy is the fill?", ts=_ts()))

    assert engine.requests[0]["context"] == [
        {"author": "Ada", "text": "we renamed the harness today"},
        {"author": "Grace", "text": "the payload door is the heavy one"},
    ]


@pytest.mark.anyio
async def test_context_honours_the_age_window_and_skips_the_current_thread():
    engine = FakeEngine()
    slack = FakeSlack()
    slack.channel_messages = [
        _channel_message("older than the window", ts=_ts(600)),
        _channel_message("root of this thread", ts=_ts(30), thread_ts=_ts()),
        _channel_message("recent chatter", ts=_ts(10)),
    ]
    bot, _ = _bot(
        engine=engine,
        slack=slack,
        SLACK_CONTEXT_ENABLED="true",
        SLACK_CONTEXT_MAX_AGE_MINUTES="5",
    )
    await bot.handle_event(_mention(ts=_ts()))

    # No users:read scope in the fake, so the author falls back to the user ID.
    assert engine.requests[0]["context"] == [{"author": "U9", "text": "recent chatter"}]


@pytest.mark.anyio
async def test_a_failed_channel_history_read_still_answers_without_context():
    engine = FakeEngine()
    slack = FakeSlack()
    slack.history_error = RuntimeError("missing scope: channels:history")
    bot, _ = _bot(engine=engine, slack=slack, SLACK_CONTEXT_ENABLED="true")
    await bot.handle_event(_mention(ts=_ts()))

    assert engine.requests[0].get("context") is None
    assert engine.requests  # retrieval and the answer were unaffected


@pytest.mark.anyio
async def test_a_direct_message_never_reads_channel_history():
    engine = FakeEngine()
    bot, slack = _bot(engine=engine, SLACK_CONTEXT_ENABLED="true")
    await bot.handle_event(
        {"type": "message", "channel_type": "im", "channel": "D1", "user": "U1", "text": "hi there", "ts": _ts()}
    )

    assert slack.history_calls == []


# --- Slack message search for grounded answers (ADR-0013) ------------------


def _search_match(
    text: str, *, user: str = "U9", channel: str = "C2", ts: str, **extra: Any
) -> dict[str, Any]:
    """A Real-time Search API message hit, as assistant.search.context returns it."""
    match: dict[str, Any] = {
        "content": text,
        "author_user_id": user,
        "channel_id": channel,
        "message_ts": ts,
        "is_author_bot": False,
    }
    match.update(extra)
    return match


@pytest.mark.anyio
async def test_search_is_off_by_default_and_never_calls_the_search_api():
    engine = FakeEngine()
    bot, slack = _bot(engine=engine)
    await bot.handle_event(_mention(action_token="at-1"))

    assert engine.requests[0].get("search") is None  # payload unchanged for old engines
    assert slack.search_calls == []


@pytest.mark.anyio
async def test_search_needs_the_action_token_the_event_carries():
    engine = FakeEngine()
    bot, slack = _bot(engine=engine, SLACK_SEARCH_ENABLED="true")
    await bot.handle_event(_mention())  # no action_token on the event

    assert engine.requests[0].get("search") is None
    assert slack.search_calls == []


@pytest.mark.anyio
async def test_search_sends_hits_with_channel_and_author():
    engine = FakeEngine()
    slack = FakeSlack()
    slack.names = {"U2": "Ada"}
    # Most relevant first, as the Real-time Search API returns them. The bot's
    # own hit is dropped twice over (flag and user ID); C3 has no readable
    # name, so it falls back to the channel ID.
    slack.search_matches = [
        _search_match(
            "the door carries the payload mass",
            user="U3",
            channel_name="payload-log",
            author_name="Grace",
            ts=_ts(86_400),
        ),
        _search_match(
            "MHAB-GPT: purge monthly",
            user="UBOT",
            ts=_ts(86_000),
            is_author_bot=True,
            author_name="MHAB-GPT",
        ),
        _search_match("we weighed the harness at 4.2 kg", user="U2", channel="C3", ts=_ts(43_200)),
    ]
    bot, _ = _bot(engine=engine, slack=slack, SLACK_SEARCH_ENABLED="true")
    await bot.handle_event(_mention("how heavy is the fill?", action_token="at-1"))

    assert engine.requests[0]["search"] == [
        {"author": "Grace", "channel": "payload-log", "text": "the door carries the payload mass"},
        {"author": "Ada", "channel": "C3", "text": "we weighed the harness at 4.2 kg"},
    ]
    call = slack.search_calls[0]
    assert call["query"] == "how heavy is the fill?"
    assert call["action_token"] == "at-1"
    assert call["limit"] == 10
    assert call["content_types"] == ["messages"] and call["include_bots"] is False


@pytest.mark.anyio
async def test_search_skips_the_asking_conversation_and_honours_the_limit():
    engine = FakeEngine()
    slack = FakeSlack()
    slack.channels = {"C2": "payload-log"}
    slack.search_matches = [
        # The asking message itself (_mention uses channel C1, ts 1.000100).
        _search_match("the asking message", channel="C1", ts="1.000100"),
        _search_match("most relevant other-channel hit", ts=_ts(86_400)),
        _search_match("less relevant other-channel hit", ts=_ts(172_800)),
    ]
    bot, _ = _bot(
        engine=engine, slack=slack, SLACK_SEARCH_ENABLED="true", SLACK_SEARCH_LIMIT="1"
    )
    await bot.handle_event(_mention(action_token="at-1"))

    assert engine.requests[0]["search"] == [
        {"author": "U9", "channel": "payload-log", "text": "most relevant other-channel hit"}
    ]


@pytest.mark.anyio
async def test_a_failed_search_still_answers_without_results():
    engine = FakeEngine()
    slack = FakeSlack()
    slack.search_error = RuntimeError("missing scope: search:read.public")
    bot, _ = _bot(engine=engine, slack=slack, SLACK_SEARCH_ENABLED="true")
    await bot.handle_event(_mention(action_token="at-1"))

    assert engine.requests[0].get("search") is None
    assert engine.requests  # retrieval and the answer were unaffected


@pytest.mark.anyio
async def test_the_bots_own_earlier_thread_answer_is_clipped():
    slack = FakeSlack()
    slack.replies = [
        _channel_message("what is the purge procedure?", user="U1", ts=_ts(300)),
        _channel_message("x" * 900, user="UBOT", bot_id="B1", ts=_ts(120)),
        _channel_message("<@UBOT> and the mass?", user="U1", ts=_ts()),
    ]
    engine = FakeEngine()
    bot, _ = _bot(engine=engine, slack=slack)
    await bot.handle_event(_mention("and the mass?", ts=_ts()))

    messages = engine.requests[0]["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant", "user"]
    assert len(messages[1]["content"]) < 900
    assert messages[1]["content"].endswith("[…]")


@pytest.mark.anyio
async def test_a_zero_clip_setting_drops_the_bots_own_earlier_answers():
    slack = FakeSlack()
    slack.replies = [
        _channel_message("what is the purge procedure?", user="U1", ts=_ts(300)),
        _channel_message("Purge monthly.", user="UBOT", bot_id="B1", ts=_ts(120)),
        _channel_message("<@UBOT> and the mass?", user="U1", ts=_ts()),
    ]
    engine = FakeEngine()
    bot, _ = _bot(
        engine=engine, slack=slack, SLACK_THREAD_BOT_ANSWER_MAX_CHARS="0"
    )
    await bot.handle_event(_mention("and the mass?", ts=_ts()))

    assert [m["role"] for m in engine.requests[0]["messages"]] == ["user", "user"]
