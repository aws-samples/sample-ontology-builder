from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from knoria_api.app import create_app
from knoria_api.auth import Principal, Unauthenticated
from knoria_api.settings import Settings
from knoria_core.sources.athena_glue import SourceUnreachable
from knoria_core.sources.catalog import Catalog, Column, Table


class HeaderAuthenticator:
    """Tests act as different users by sending "Bearer <sub>"."""

    def authenticate(self, authorization: str) -> Principal:
        scheme, _, sub = authorization.partition(" ")
        if scheme != "Bearer" or not sub:
            raise Unauthenticated("missing")
        return Principal(sub=sub, username=sub)


class FakeConnector:
    def __init__(self):
        self.tables = ["sales_txn", "user_mst"]
        self.fail = False
        self.sessions: list[str] = []

    def list_databases(self, access, session_name):
        self.sessions.append(session_name)
        if self.fail:
            raise SourceUnreachable("고객 역할에 접속하지 못했습니다. AccessDenied")
        return ["game_dw", "game_meta"]

    def capture(self, config, session_name):
        self.sessions.append(session_name)
        if self.fail:
            raise SourceUnreachable("테이블 목록을 읽지 못했습니다. AccessDenied")
        return Catalog(
            captured_at=datetime.now(UTC),
            databases=config.databases,
            tables=[
                Table(database="game_dw", name=n, columns=[Column(name="guid", type="string")])
                for n in self.tables
            ],
        )


@pytest.fixture
def connector() -> FakeConnector:
    return FakeConnector()


@pytest.fixture
def app(connector):
    return create_app(
        settings=Settings(auth_mode="dev"),
        authenticator=HeaderAuthenticator(),
        athena_glue=connector,
    )


@pytest.fixture
def client(app) -> TestClient:
    return TestClient(app)


@pytest.fixture
def as_user():
    def headers(sub: str) -> dict[str, str]:
        return {"authorization": f"Bearer {sub}"}

    return headers
