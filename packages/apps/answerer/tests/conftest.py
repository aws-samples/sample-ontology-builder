"""The answerer over the API's in-memory app: the stores, the runner and the fakes (the
model, the customer's Athena) the API's own tests use, read from their conftest, so a
question streamed here and one asked through the API are answered by the same parts."""

import importlib.util
from concurrent.futures import ThreadPoolExecutor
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


@pytest.fixture(params=[False, True], ids=["poll-fallback", "realtime"])
def app(model, source_queries, request):
    built = fakes.create_app(
        settings=fakes.Settings(auth_mode="dev", realtime=request.param),
        authenticator=fakes.HeaderAuthenticator(),
        athena_glue=fakes.FakeConnector(),
        profile_fn=fakes.FakeProfiler(),
        query_factory=source_queries,
        interpret_fn=fakes.fake_interpret,
        csv_warehouse=fakes.FakeWarehouse(),
        model_client=lambda: model,
        translate_fn=fakes.fake_translate,
    )
    # The fake model answers every call with one spec; the review is tested in core.
    built.state.question_runner.review = False
    built.state.stop_questions = False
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
def services(app):
    """A durable worker independent of the observing MCP stream."""
    pool = ThreadPoolExecutor(max_workers=2)
    original = app.state.question_starter

    class Worker:
        def __init__(self):
            self.submitted = []

        @property
        def running(self):
            return [future for future in self.submitted if not future.done()]

        def start(self, question):
            self.submitted.append(
                pool.submit(
                    app.state.question_runner.run,
                    {"project_id": question.project_id, "question_id": question.id},
                    None,
                )
            )

        def compare(self, question):
            return original.compare(question)

    worker = Worker()
    app.state.question_starter = worker
    try:
        yield Services(api=app, poll_seconds=0.01)
    finally:
        pool.shutdown(wait=True)


@pytest.fixture
def scoped(app):
    """The knowledge's ids for the physical names the tests write (the API tests' Scoped):
    a project's first analysis is scoped."""
    return fakes.Scoped(app)


@pytest.fixture(autouse=True)
def answers_in_knowledge_ids(app, model, scoped):
    """The fake model answers in the ids of the knowledge it was shown, as a model does
    (the API's test_questions does the same): the project is the one whose table ids the
    request holds; SQL is left as written (it names tables physically)."""
    plain = model.converse

    def converse(**request):
        from core.query.prompt_aliases import ALIAS

        shown = str(request)
        active = list(app.state.knowledge._active)
        for project in active:
            tables, _ = scoped._names(project)
            # A QuerySpec request names the ids by aliases (query/prompt_aliases.py): one
            # project's then, the only one active.
            if any(id in shown for id in tables.values()) or (
                len(active) == 1 and ALIAS.search(shown)
            ):
                model.spec = scoped(project, model.spec)
                break
        return plain(**request)

    model.converse = converse
