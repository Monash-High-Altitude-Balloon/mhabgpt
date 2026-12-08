from pathlib import Path

import pytest

from mhab_slack_bot.settings import Settings


ENVIRONMENT = {
    "SLACK_BOT_TOKEN": "xoxb-test",
    "SLACK_APP_TOKEN": "xapp-test",
    "MHAB_DRIVE_SERVICE_TOKEN": "t" * 32,
}


def _settings(**overrides: str) -> Settings:
    # Uppercase the override keys so they merge with the env-style defaults.
    values = {**ENVIRONMENT, **{name.upper(): value for name, value in overrides.items()}}
    return Settings(**values)  # type: ignore[arg-type]


def test_defaults():
    settings = _settings()
    assert settings.mhab_drive_service_url == "http://drive-search:8091"
    assert settings.engine_timeout_seconds == 300.0


def test_retired_model_settings_are_ignored():
    # Old slack-bot.env files may still carry LLM_* lines during cutover.
    settings = _settings(LLM_BASE_URL="https://gateway.example.test/v1", LLM_API_KEY="k")
    assert not hasattr(settings, "llm_base_url")


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("slack_bot_token", "xoxp-wrong", "xoxb-"),
        ("slack_app_token", "xoxb-wrong", "xapp-"),
        ("mhab_drive_service_url", "https://drive-search:8091", "loopback or Compose"),
        ("mhab_drive_service_url", "http://example.test:8091", "loopback or Compose"),
        ("slack_non_allowed_behavior", "shout", "silent"),
        ("engine_timeout_seconds", "5", "greater than or equal"),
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


def test_empty_engine_token_is_rejected():
    values = dict(ENVIRONMENT)
    values["MHAB_DRIVE_SERVICE_TOKEN"] = ""
    with pytest.raises(Exception, match="MHAB_DRIVE_SERVICE_TOKEN"):
        Settings(**values)


def test_package_version_matches_the_release_version():
    root = Path(__file__).resolve().parents[2]
    version = (root / "VERSION").read_text(encoding="utf-8").strip()
    from mhab_slack_bot import __version__

    assert __version__ == version
