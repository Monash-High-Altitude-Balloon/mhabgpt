from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
# Repository-local defaults for development runs; Compose and deployment
# override these paths explicitly (named volumes on the Slack host).
DEFAULT_SECRETS_DIRECTORY = REPOSITORY_ROOT / "state" / "drive-search"
DEFAULT_CACHE_DIRECTORY = REPOSITORY_ROOT / "cache" / "drive-search"


def _environment_path(name: str, default: Path) -> Path:
    value = os.environ.get(name, "").strip()
    return Path(value).expanduser() if value else default


SECRETS_DIRECTORY = _environment_path(
    "MHAB_DRIVE_SECRETS_DIRECTORY", DEFAULT_SECRETS_DIRECTORY
)
CONFIG_PATH = _environment_path(
    "MHAB_DRIVE_CONFIG_PATH", SECRETS_DIRECTORY / "config.env"
)
TOKEN_PATH = _environment_path(
    "MHAB_DRIVE_TOKEN_PATH", SECRETS_DIRECTORY / "google-token.json"
)
CACHE_DIRECTORY = _environment_path(
    "MHAB_DRIVE_CACHE_DIRECTORY", DEFAULT_CACHE_DIRECTORY
)
METADATA_INDEX_PATH = _environment_path(
    "MHAB_DRIVE_METADATA_INDEX_PATH", CACHE_DIRECTORY / "metadata.sqlite3"
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MHAB_DRIVE_",
        env_file=CONFIG_PATH,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    root_folder_id: str = Field(min_length=1)
    client_secrets_path: Path = Path("google-oauth-client.json")
    service_token: str = ""
    host: str = "127.0.0.1"
    container_mode: bool = False
    port: int = Field(default=8091, ge=1024, le=65535)
    evidence_token_budget: int = Field(default=8000, ge=1000, le=24000)
    metadata_candidate_limit: int = Field(default=50, ge=10, le=100)
    max_documents: int = Field(default=5, ge=1, le=10)
    max_passages: int = Field(default=8, ge=1, le=20)
    max_file_bytes: int = Field(default=20 * 1024 * 1024, ge=1024 * 1024, le=100 * 1024 * 1024)
    folder_cache_ttl_seconds: int = Field(default=60, ge=30, le=86400)

    @field_validator("host")
    @classmethod
    def safe_bind_only(cls, value: str) -> str:
        if value not in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}:
            raise ValueError(
                "the Drive search service may bind only to loopback or all container interfaces"
            )
        return value

    @model_validator(mode="after")
    def container_bind_requires_container_mode(self) -> "Settings":
        if self.host == "0.0.0.0" and not self.container_mode:
            raise ValueError("binding all interfaces requires container mode")
        return self

    @field_validator("service_token")
    @classmethod
    def strong_service_token(cls, value: str) -> str:
        if value and len(value) < 32:
            raise ValueError("service token must contain at least 32 characters")
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
