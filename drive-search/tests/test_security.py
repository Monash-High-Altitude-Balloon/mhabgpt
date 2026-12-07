import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from mhab_drive_search.auth import TokenStore, _protect_windows, _unprotect_windows
from mhab_drive_search.schemas import RetrieveRequest
from mhab_drive_search.settings import Settings


def test_retrieval_request_cannot_override_folder_or_operation():
    assert set(RetrieveRequest.model_fields) == {"query"}


def test_container_binding_is_accepted_only_in_container_mode():
    assert Settings(root_folder_id="root", host="0.0.0.0", container_mode=True).host == "0.0.0.0"
    with pytest.raises(ValidationError, match="container mode"):
        Settings(root_folder_id="root", host="0.0.0.0")


def test_arbitrary_interface_binding_is_rejected():
    with pytest.raises(ValidationError, match="container interfaces"):
        Settings(root_folder_id="root", host="192.0.2.10")


def test_drive_adapter_contains_no_mutating_api_calls():
    source_path = Path(__file__).resolve().parents[1] / "src" / "mhab_drive_search" / "drive.py"
    source = source_path.read_text(encoding="utf-8")
    for forbidden in (".create(", ".update(", ".delete(", ".copy("):
        assert forbidden not in source


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI test")
def test_dpapi_token_encryption_round_trip():
    plaintext = b"oauth-token-material-that-must-not-be-plain"
    encrypted = _protect_windows(plaintext)

    assert encrypted != plaintext
    assert plaintext not in encrypted
    assert _unprotect_windows(encrypted) == plaintext


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions test")
def test_posix_token_store_uses_owner_only_permissions(tmp_path):
    token_path = tmp_path / "secrets" / "google-token.json"
    store = TokenStore(token_path)

    store.save('{"refresh_token":"test-only"}')

    assert store.load() == '{"refresh_token":"test-only"}'
    assert token_path.stat().st_mode & 0o777 == 0o600
    assert token_path.parent.stat().st_mode & 0o777 == 0o700

