from pathlib import Path

import pytest

from mhab_slack_bot.pipeline import estimated_tokens, trim_history
from mhab_slack_bot.settings import Settings


ENVIRONMENT = {
    "SLACK_BOT_TOKEN": "xoxb-test",
    "SLACK_APP_TOKEN": "xapp-test",
    "OPENCODE_API_KEY": "test-key",
    "MHAB_DRIVE_SERVICE_TOKEN": "t" * 32,
}


def _settings(**overrides: str) -> Settings:
    # Uppercase the override keys so they merge with the env-style defaults.
    values = {**ENVIRONMENT, **{name.upper(): value for name, value in overrides.items()}}
    return Settings(**values)  # type: ignore[arg-type]


def test_defaults_match_the_retired_filter_valves():
    settings = _settings()
    assert settings.mhab_drive_service_url == "http://drive-search:8091"
    assert settings.model_backend == "cli"
    assert settings.opencode_server_url == "http://127.0.0.1:4096"
    assert settings.opencode_agent == "mhab-chat"
    assert settings.zen_base_url == "https://opencode.ai/zen/v1"
    assert settings.planner_reasoning_effort == "none"
    assert settings.answer_reasoning_effort == "low"
    assert settings.max_history_tokens == 6000
    assert settings.candidate_limit == 50
    assert settings.max_selected_files == 5


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("slack_bot_token", "xoxp-wrong", "xoxb-"),
        ("slack_app_token", "xoxb-wrong", "xapp-"),
        ("mhab_drive_service_url", "https://drive-search:8091", "loopback or Compose"),
        ("mhab_drive_service_url", "http://example.test:8091", "loopback or Compose"),
        ("zen_base_url", "not-a-url", "base URL"),
        ("planner_reasoning_effort", "ultra", "reasoning effort"),
        ("slack_non_allowed_behavior", "shout", "silent"),
    ],
)
def test_settings_reject_unsupported_values(name, value, message):
    with pytest.raises(Exception, match=message):
        _settings(**{name: value})


def test_allowlists_accept_comma_separated_ids():
    settings = _settings(
        SLACK_ALLOWED_CHANNEL_IDS="C1, C2 ,",
        SLACK_ALLOWED_USER_IDS="U9",
    )
    assert settings.slack_allowed_channel_ids == ["C1", "C2"]
    assert settings.slack_allowed_user_ids == ["U9"]


def test_empty_tokens_are_rejected_for_retrieval_and_model():
    values = dict(ENVIRONMENT)
    values["MHAB_DRIVE_SERVICE_TOKEN"] = ""
    with pytest.raises(Exception, match="MHAB_DRIVE_SERVICE_TOKEN"):
        Settings(**values)
    # The API key is only required on the direct Zen HTTP backend; the CLI
    # backend reaches the free tier through OpenCode itself, keyless.
    values = dict(ENVIRONMENT)
    values["OPENCODE_API_KEY"] = ""
    values["MODEL_BACKEND"] = "http"
    with pytest.raises(Exception, match="OPENCODE_API_KEY"):
        Settings(**values)
    values["MODEL_BACKEND"] = "cli"
    assert Settings(**values).model_backend == "cli"


def test_unknown_model_backend_is_rejected():
    with pytest.raises(Exception, match="MODEL_BACKEND"):
        _settings(MODEL_BACKEND="proxy")


def test_cli_server_url_must_be_loopback_or_compose():
    with pytest.raises(Exception, match="OPENCODE_SERVER_URL"):
        _settings(OPENCODE_SERVER_URL="https://example.test:4096")
    assert _settings(OPENCODE_SERVER_URL="http://opencode-server:4096").model_backend == "cli"


def test_trim_history_keeps_the_newest_turns_inside_the_budget():
    budget = 1000
    old = "old context " * 1000
    trimmed = trim_history(
        [
            {"role": "user", "content": old},
            {"role": "assistant", "content": "older answer"},
            {"role": "user", "content": "new question"},
        ],
        budget,
    )
    rendered = "\n".join(message["content"] for message in trimmed)
    assert "new question" in rendered
    assert "old context" not in rendered
    total = sum(estimated_tokens(message["content"]) for message in trimmed)
    assert total - estimated_tokens(trimmed[-1]["content"]) <= budget


def test_package_version_matches_the_release_version():
    root = Path(__file__).resolve().parents[2]
    version = (root / "VERSION").read_text(encoding="utf-8").strip()
    from mhab_slack_bot import __version__

    assert __version__ == version
