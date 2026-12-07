from __future__ import annotations

import argparse
import secrets

import uvicorn

from .auth import AuthenticationError, OAuthManager, TokenStore
from .drive import DriveAccessError
from .service import RetrievalService
from .settings import CONFIG_PATH, TOKEN_PATH, get_settings


def init_config() -> None:
    if CONFIG_PATH.exists():
        raise SystemExit(f"Configuration already exists: {CONFIG_PATH}")
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(48)
    content = "\n".join(
        [
            "# MHAB-GPT Drive search runtime configuration. Keep this file private.",
            "MHAB_DRIVE_ROOT_FOLDER_ID=replace-with-fixed-google-drive-folder-id",
            r"MHAB_DRIVE_CLIENT_SECRETS_PATH=C:\replace\with\google-oauth-client.json",
            f"MHAB_DRIVE_SERVICE_TOKEN={token}",
            "MHAB_DRIVE_HOST=127.0.0.1",
            "MHAB_DRIVE_CONTAINER_MODE=false",
            "MHAB_DRIVE_PORT=8091",
            "MHAB_DRIVE_EVIDENCE_TOKEN_BUDGET=8000",
            "MHAB_DRIVE_MAX_DOCUMENTS=5",
            "MHAB_DRIVE_MAX_PASSAGES=8",
            "MHAB_DRIVE_MAX_FILE_BYTES=20971520",
            "MHAB_DRIVE_FOLDER_CACHE_TTL_SECONDS=60",
            "",
        ]
    )
    CONFIG_PATH.write_text(content, encoding="utf-8")
    print(f"Created private configuration: {CONFIG_PATH}")
    print(
        "Edit MHAB_DRIVE_ROOT_FOLDER_ID and MHAB_DRIVE_CLIENT_SECRETS_PATH "
        "before authorizing Google Drive."
    )


def authorize(*, headless: bool = False, host: str = "127.0.0.1", port: int = 0) -> None:
    settings = get_settings()
    manager = OAuthManager(settings.client_secrets_path, TokenStore(TOKEN_PATH))
    manager.authorize(open_browser=not headless, host=host, port=port)
    protection = "DPAPI-encrypted" if __import__("os").name == "nt" else "mode-0600"
    print(f"Saved a {protection} read-only OAuth token at {TOKEN_PATH}")


def verify() -> None:
    settings = get_settings()
    manager = OAuthManager(settings.client_secrets_path, TokenStore(TOKEN_PATH))
    service = RetrievalService(settings, manager)
    repository = service.initialize()
    folder_count = len(repository.folder_ids(force=True))
    print(f"Verified root: {repository.root_name} ({settings.root_folder_id})")
    print(f"Search scope contains {folder_count} folder(s); no document content was stored.")


def serve() -> None:
    settings = get_settings()
    uvicorn.run("mhab_drive_search.app:app", host=settings.host, port=settings.port, reload=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="MHAB-GPT read-only Google Drive retrieval")
    parser.add_argument(
        "command", choices=["init-config", "authorize", "verify", "serve", "generate-token"]
    )
    parser.add_argument(
        "--headless", action="store_true", help="print the OAuth URL instead of opening a browser"
    )
    parser.add_argument(
        "--oauth-host", default="127.0.0.1", help="local callback bind address"
    )
    parser.add_argument(
        "--oauth-port", type=int, default=0, help="fixed local callback port"
    )
    arguments = parser.parse_args()
    try:
        if arguments.command == "init-config":
            init_config()
        elif arguments.command == "authorize":
            authorize(
                headless=arguments.headless,
                host=arguments.oauth_host,
                port=arguments.oauth_port,
            )
        elif arguments.command == "verify":
            verify()
        elif arguments.command == "serve":
            serve()
        else:
            print(secrets.token_urlsafe(48))
    except (AuthenticationError, DriveAccessError) as exc:
        raise SystemExit(f"ERROR: {exc}") from None


if __name__ == "__main__":
    main()
