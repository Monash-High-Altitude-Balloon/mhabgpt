import pytest

from mhab_drive_search.auth import AuthenticationError, OAuthManager, READONLY_SCOPE


class FakeCredentials:
    def __init__(self, scopes):
        self.scopes = scopes

    def has_scopes(self, expected):
        return set(expected).issubset(self.scopes)


def test_exact_readonly_scope_is_accepted():
    OAuthManager._validate_scopes(FakeCredentials([READONLY_SCOPE]))


def test_additional_drive_scope_is_rejected():
    credentials = FakeCredentials(
        [READONLY_SCOPE, "https://www.googleapis.com/auth/drive.file"]
    )
    with pytest.raises(AuthenticationError, match="exactly"):
        OAuthManager._validate_scopes(credentials)

