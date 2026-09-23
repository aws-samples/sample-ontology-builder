import pytest
from fastapi.testclient import TestClient

from knoria_api.app import create_app
from knoria_api.auth import Principal, Unauthenticated
from knoria_api.settings import Settings


class HeaderAuthenticator:
    """Tests act as different users by sending "Bearer <sub>"."""

    def authenticate(self, authorization: str) -> Principal:
        scheme, _, sub = authorization.partition(" ")
        if scheme != "Bearer" or not sub:
            raise Unauthenticated("missing")
        return Principal(sub=sub, username=sub)


@pytest.fixture
def client() -> TestClient:
    app = create_app(settings=Settings(auth_mode="dev"), authenticator=HeaderAuthenticator())
    return TestClient(app)


@pytest.fixture
def as_user():
    def headers(sub: str) -> dict[str, str]:
        return {"authorization": f"Bearer {sub}"}

    return headers
