import pytest
from pydantic import ValidationError

from knoria_api.settings import Settings


def test_cognito_mode_requires_its_configuration(monkeypatch):
    for name in ("REGION", "USER_POOL_ID", "CLIENT_ID"):
        monkeypatch.delenv(f"KNORIA_COGNITO_{name}", raising=False)
    monkeypatch.delenv("KNORIA_AUTH_MODE", raising=False)

    with pytest.raises(ValidationError, match="cognito_user_pool_id"):
        Settings()


def test_dev_mode_needs_no_cognito():
    assert Settings(auth_mode="dev").auth_mode == "dev"
