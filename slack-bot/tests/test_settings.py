from pathlib import Path

import pytest

from mhab_slack_bot.pipeline import estimated_tokens, trim_history
from mhab_slack_bot.settings import Settings


ENVIRONMENT = {
    "SLACK_BOT_TOKEN": "xoxb-test",
    "SLACK_APP_TOKEN": "xapp-test",
    "LLM_BASE_URL": "https://gateway.example.test/v1",
    "LLM_API_KEY": "test-key",
    "MHAB_DRIVE_SERVICE_TOKEN": "t" * 32,
}


def _settings(**overrides: str) -> Settings:
    # Uppercase the override keys so they merge with the env-style defaults.
    values = {**ENVIRONMENT, **{name.upper(): value for name, value in overrides.items()}}
    return Settings(**values)  # type: ignore[arg-type]


def test_defaults_match_the_retired_filter_valves():
    settings = _settings()
    assert settings.mhab_drive_service_url == "http://drive-search:8091"
    assert settings.slack_planner_model == "qwen-flash-next"
    assert settings.slack_answer_model == "qwen-flash-next"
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
        ("llm_base_url", "not-a-url", "base URL"),
        ("llm_base_url", "http://gateway.example.test:8000", "https outside loopback"),
        ("llm_base_url", "https://gateway.example.test/api", "ending in /v1"),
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


def test_empty_credentials_are_rejected_for_retrieval_and_model():
    values = dict(ENVIRONMENT)
    values["MHAB_DRIVE_SERVICE_TOKEN"] = ""
    with pytest.raises(Exception, match="MHAB_DRIVE_SERVICE_TOKEN"):
        Settings(**values)
    values = dict(ENVIRONMENT)
    values["LLM_API_KEY"] = ""
    with pytest.raises(Exception, match="LLM_API_KEY"):
        Settings(**values)
    values = dict(ENVIRONMENT)
    values["LLM_BASE_URL"] = ""
    with pytest.raises(Exception, match="LLM_BASE_URL"):
        Settings(**values)


def test_loopback_llm_base_url_may_use_http():
    assert _settings(LLM_BASE_URL="http://127.0.0.1:8080/v1").llm_base_url == "http://127.0.0.1:8080/v1"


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
