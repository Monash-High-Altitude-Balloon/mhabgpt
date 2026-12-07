from __future__ import annotations

import ctypes
import json
import os
import stat
import tempfile
from ctypes import wintypes
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow


READONLY_SCOPE = "https://www.googleapis.com/auth/drive.readonly"


class AuthenticationError(RuntimeError):
    pass


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _blob(data: bytes) -> tuple[_DataBlob, ctypes.Array]:
    buffer = ctypes.create_string_buffer(data)
    return _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte))), buffer


def _protect_windows(data: bytes) -> bytes:
    source, source_buffer = _blob(data)
    output = _DataBlob()
    description = "MHAB-GPT Google Drive OAuth token"
    if not ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(source), description, None, None, None, 0, ctypes.byref(output)
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(output.pbData)
        del source_buffer


def _unprotect_windows(data: bytes) -> bytes:
    source, source_buffer = _blob(data)
    output = _DataBlob()
    if not ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(source), None, None, None, None, 0, ctypes.byref(output)
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(output.pbData)
        del source_buffer


class TokenStore:
    """Store OAuth credentials with the strongest portable local protection.

    Windows uses DPAPI. POSIX hosts use a root/operator-owned file with mode
    0600; full-at-rest protection is provided by the encrypted VM disk and
    encrypted backups, rather than a project-specific cryptographic format.
    """

    def __init__(self, path: Path):
        self.path = path

    def exists(self) -> bool:
        return self.path.is_file()

    def save(self, token_json: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            self.path.write_bytes(_protect_windows(token_json.encode("utf-8")))
            return

        try:
            os.chmod(self.path.parent, stat.S_IRWXU)
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{self.path.name}.", dir=self.path.parent
            )
            temporary_path = Path(temporary_name)
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                    handle.write(token_json)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.chmod(temporary_path, stat.S_IRUSR | stat.S_IWUSR)
                os.replace(temporary_path, self.path)
                os.chmod(self.path, stat.S_IRUSR | stat.S_IWUSR)
            finally:
                temporary_path.unlink(missing_ok=True)
        except OSError as exc:
            raise AuthenticationError("OAuth credentials could not be stored securely") from exc

    def load(self) -> str:
        if not self.exists():
            raise AuthenticationError("Google Drive has not been authorized")
        try:
            if os.name == "nt":
                return _unprotect_windows(self.path.read_bytes()).decode("utf-8")
            mode = stat.S_IMODE(self.path.stat().st_mode)
            if mode & (stat.S_IRWXG | stat.S_IRWXO):
                raise AuthenticationError(
                    "OAuth credential file permissions are too broad; expected mode 0600"
                )
            return self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise AuthenticationError(
                "the OAuth token could not be read by the current account"
            ) from exc


class OAuthManager:
    def __init__(self, client_secrets_path: Path, token_store: TokenStore):
        self.client_secrets_path = client_secrets_path
        self.token_store = token_store

    def authorize(
        self, *, open_browser: bool = True, host: str = "127.0.0.1", port: int = 0
    ) -> Credentials:
        if not self.client_secrets_path.is_file():
            raise AuthenticationError(
                f"OAuth client file not found: {self.client_secrets_path}"
            )
        flow = InstalledAppFlow.from_client_secrets_file(
            str(self.client_secrets_path), scopes=[READONLY_SCOPE]
        )
        credentials = flow.run_local_server(
            host="localhost",
            bind_addr=host,
            port=port,
            open_browser=open_browser,
            authorization_prompt_message="Open this Google authorization URL: {url}",
            success_message="MHAB-GPT now has read-only Google Drive access. You may close this tab.",
            access_type="offline",
            prompt="consent",
        )
        self._validate_scopes(credentials)
        self.token_store.save(credentials.to_json())
        return credentials

    def load_credentials(self) -> Credentials:
        try:
            token_info = json.loads(self.token_store.load())
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise AuthenticationError("stored OAuth credentials are invalid") from exc
        credentials = Credentials.from_authorized_user_info(token_info, scopes=[READONLY_SCOPE])
        self._validate_scopes(credentials, token_info)
        if credentials.expired and credentials.refresh_token:
            try:
                credentials.refresh(Request())
                self._validate_scopes(credentials)
                self.token_store.save(credentials.to_json())
            except Exception as exc:
                raise AuthenticationError("Google Drive authorization could not be refreshed") from exc
        if not credentials.valid:
            raise AuthenticationError("Google Drive authorization is not valid")
        return credentials

    @staticmethod
    def _validate_scopes(credentials: Credentials, token_info: dict | None = None) -> None:
        recorded = set((token_info or {}).get("scopes") or credentials.scopes or [])
        if recorded and recorded != {READONLY_SCOPE}:
            raise AuthenticationError(
                "OAuth credentials must contain exactly the drive.readonly scope"
            )
        if not credentials.has_scopes([READONLY_SCOPE]):
            raise AuthenticationError("OAuth credentials do not include drive.readonly")

