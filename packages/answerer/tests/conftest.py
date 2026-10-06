"""The answerer over the API's in-memory app: the stores, the runner and the fakes (the
model, the customer's Athena) the API's own tests use, read from their conftest, so a
question streamed here and one asked through the API are answered by the same parts."""

import importlib.util
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from knoria_answerer.stream import Services

_API_TESTS = Path(__file__).parents[2] / "api/tests/conftest.py"
_spec = importlib.util.spec_from_file_location("knoria_api_test_fakes", _API_TESTS)
assert _spec is not None and _spec.loader is not None
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}


@pytest.fixture
def model():
    return fakes.FakeModel()


@pytest.fixture
def source_queries():
    return fakes.FakeSourceQueries()


@pytest.fixture
def app(model, source_queries):
    built = fakes.create_app(
        settings=fakes.Settings(auth_mode="dev"),
        authenticator=fakes.HeaderAuthenticator(),
        athena_glue=fakes.FakeConnector(),
        profile_fn=fakes.FakeProfiler(),
        query_factory=source_queries,
        interpret_fn=fakes.fake_interpret,
        csv_warehouse=fakes.FakeWarehouse(),
        model_client=lambda: model,
    )
    # The fake model answers every call with one spec; the review is tested in core.
    built.state.question_runner.review = False
    return built


@pytest.fixture
def client(app) -> TestClient:
    return TestClient(app)


@pytest.fixture
def as_user():
    def headers(sub: str) -> dict[str, str]:
        return {"authorization": f"Bearer {sub}"}

    return headers


@pytest.fixture
def project_id(client, as_user) -> str:
    return client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]


@pytest.fixture
def connected(client, project_id, as_user) -> str:
    """The project with a source analyzed: its knowledge active, questions answered."""
    client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    return project_id


@pytest.fixture
def services(app) -> Services:
    state = app.state
    return Services(
        projects=state.projects,
        knowledge=state.knowledge,
        conversations=state.conversations,
        questions=state.questions,
        runner=state.question_runner,
    )
