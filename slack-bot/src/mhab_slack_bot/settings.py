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

    # Drive sidecar (retrieval adapter on the Compose network).
    mhab_drive_service_url: str = "http://drive-search:8091"
    mhab_drive_service_token: str = ""
    mhab_drive_timeout_seconds: float = Field(default=120.0, ge=5.0, le=180.0)

    # Model backend: "cli" runs the bundled OpenCode CLI against an
    # in-container `opencode serve` (the free in-OpenCode tier, keyless);
    # "http" calls the OpenCode Zen OpenAI-compatible API directly.
    model_backend: str = "cli"

    # OpenCode Zen (OpenAI-compatible chat completions, free-tier models).
    zen_base_url: str = "https://opencode.ai/zen/v1"
    opencode_api_key: str = ""
    # OpenCode CLI backend: loopback server that `opencode run` calls.
    opencode_cli_path: str = "opencode"
    opencode_server_url: str = "http://127.0.0.1:4096"
    opencode_agent: str = "mhab-chat"
    slack_planner_model: str = "mimo-v2.6-flash-free"
    slack_answer_model: str = "mimo-v2.6-flash-free"
    zen_timeout_seconds: float = Field(default=120.0, ge=5.0, le=600.0)
    zen_max_retries: int = Field(default=5, ge=0, le=12)
    zen_retry_base_seconds: float = Field(default=2.0, ge=0.1, le=60.0)
    zen_retry_max_seconds: float = Field(default=90.0, ge=1.0, le=600.0)

    # Retrieval pipeline budgets (ported from the retired Open WebUI filter).
    max_history_tokens: int = Field(default=6000, ge=1000, le=24000)
    candidate_limit: int = Field(default=50, ge=10, le=100)
    max_selected_files: int = Field(default=5, ge=1, le=10)
    planner_reasoning_effort: str = "none"
    answer_reasoning_effort: str = "low"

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

    @field_validator("model_backend")
    @classmethod
    def known_backend(cls, value: str) -> str:
        if value not in {"cli", "http"}:
            raise ValueError("MODEL_BACKEND must be 'cli' or 'http'")
        return value

    @field_validator("opencode_server_url")
    @classmethod
    def cli_server_loopback(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme != "http" or parsed.hostname not in {
            "127.0.0.1",
            "localhost",
            "::1",
            "opencode-server",
        }:
            raise ValueError("OPENCODE_SERVER_URL must be the loopback or Compose server URL")
        return value.rstrip("/")

    @field_validator("zen_base_url")
    @classmethod
    def zen_https_base(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("ZEN_BASE_URL must be an absolute http(s) base URL")
        if parsed.scheme != "https" and parsed.hostname not in {"127.0.0.1", "localhost"}:
            raise ValueError("ZEN_BASE_URL must use https outside loopback tests")
        if parsed.path not in {"", "/"} and not parsed.path.endswith("/v1"):
            raise ValueError("ZEN_BASE_URL must be the API base URL ending in /v1")
        return value.rstrip("/")

    @field_validator("planner_reasoning_effort", "answer_reasoning_effort")
    @classmethod
    def known_effort(cls, value: str) -> str:
        if value not in {"", "none", "minimal", "low", "medium", "high"}:
            raise ValueError(
                "reasoning effort must be one of none, minimal, low, medium, high, or empty"
            )
        return value

    @field_validator("slack_allowed_channel_ids", "slack_allowed_user_ids", mode="before")
    @classmethod
    def split_list(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @model_validator(mode="after")
    def require_retrieval_and_model_credentials(self) -> "Settings":
        if not self.mhab_drive_service_token:
            raise ValueError("MHAB_DRIVE_SERVICE_TOKEN is required: retrieval is mandatory")
        if self.model_backend == "http" and not self.opencode_api_key:
            raise ValueError("OPENCODE_API_KEY is required when MODEL_BACKEND=http")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
