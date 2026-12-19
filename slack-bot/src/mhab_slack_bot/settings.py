from __future__ import annotations

from functools import lru_cache
from typing import Annotated
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-only configuration for the MHAB-GPT Slack bot."""

    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False)

    # Slack (both tokens are secrets and are never logged).
    slack_bot_token: str = Field(min_length=1)
    slack_app_token: str = Field(min_length=1)
    # Empty allowlists mean "allow all" during the test phase. Comma-separated
    # in the environment (NoDecode keeps pydantic-settings from JSON parsing).
    slack_allowed_channel_ids: Annotated[list[str], NoDecode] = []
    slack_allowed_user_ids: Annotated[list[str], NoDecode] = []
    # "reply" answers non-allowlisted channels in-thread; "silent" ignores them.
    slack_non_allowed_behavior: str = "silent"
    # Render display LaTeX as small PNG image blocks in answers (Slack shows
    # no math). Off falls back to Unicode text only; any render or upload
    # failure degrades one answer the same way without disabling anything.
    slack_math_images: bool = True

    # Drive sidecar (retrieval adapter on the Compose network).
    mhab_drive_service_url: str = "http://drive-search:8091"
    mhab_drive_service_token: str = ""
    # End-to-end /answer/stream budget: retrieval plus two model calls with
    # retries, so much longer than a single retrieval call.
    engine_timeout_seconds: float = Field(default=300.0, ge=30.0, le=900.0)

    # Recent channel context for grounded answers (ADR-0010). Reading history
    # needs the channels:history bot scope (plus groups:history for private
    # channels), so it stays off until the app is reinstalled with them.
    slack_context_enabled: bool = False
    slack_context_limit: int = Field(default=20, ge=1, le=50)
    slack_context_max_age_minutes: int = Field(default=180, ge=5, le=1440)
    # Slack message search as extra answer background (ADR-0013). The Real-
    # time Search API needs the search:read.public bot scope (an app
    # reinstall) and runs with the action_token of the asking event, so it
    # stays off until operators grant it. Hits from the workspace's public
    # channels are sent to the engine as untrusted discussion; failures fail
    # open like the context.
    slack_search_enabled: bool = False
    slack_search_limit: int = Field(default=10, ge=1, le=20)
    # The bot's own earlier answers stay in the thread, clipped so one long
    # answer cannot dominate the window; 0 drops them (they are still never
    # part of the channel context).
    slack_thread_bot_answer_max_chars: int = Field(default=400, ge=0, le=4000)

    # Loopback health endpoint for the Compose healthcheck.
    health_host: str = "127.0.0.1"
    health_port: int = Field(default=8092, ge=1024, le=65535)

    @field_validator("slack_bot_token")
    @classmethod
    def bot_token_shape(cls, value: str) -> str:
        if not value.startswith("xoxb-"):
            raise ValueError("SLACK_BOT_TOKEN must be a bot token starting with xoxb-")
        return value

    @field_validator("slack_app_token")
    @classmethod
    def app_token_shape(cls, value: str) -> str:
        if not value.startswith("xapp-"):
            raise ValueError("SLACK_APP_TOKEN must be an app-level token starting with xapp-")
        return value

    @field_validator("slack_non_allowed_behavior")
    @classmethod
    def known_behavior(cls, value: str) -> str:
        if value not in {"silent", "reply"}:
            raise ValueError("SLACK_NON_ALLOWED_BEHAVIOR must be 'silent' or 'reply'")
        return value

    @field_validator("mhab_drive_service_url")
    @classmethod
    def private_service_only(cls, value: str) -> str:
        parsed = urlparse(value)
        allowed_hosts = {"127.0.0.1", "localhost", "::1", "drive-search"}
        if (
            parsed.scheme != "http"
            or parsed.hostname not in allowed_hosts
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise ValueError(
                "MHAB_DRIVE_SERVICE_URL must be the loopback or Compose sidecar URL"
            )
        return value

    @field_validator("slack_allowed_channel_ids", "slack_allowed_user_ids", mode="before")
    @classmethod
    def split_list(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @model_validator(mode="after")
    def require_engine_credentials(self) -> "Settings":
        if not self.mhab_drive_service_token:
            raise ValueError("MHAB_DRIVE_SERVICE_TOKEN is required: the engine is mandatory")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
