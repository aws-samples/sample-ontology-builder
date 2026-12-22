"""A project's worker woken before one of its questions comes (QuestionRunner.wake)."""

from types import SimpleNamespace

import pytest

from packages.apps.api.tests.test_questions import connected


@pytest.fixture
def project_id(client, as_user) -> str:
    return client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]


def test_what_a_question_reads_first_is_read_and_nothing_is_asked(
    app, client, project_id, as_user, model, source_queries
):
    connected(client, project_id, as_user)
    runner = app.state.question_runner
    model.calls.clear()
    source_queries.sql.clear()
    warmed: list[str] = []
    runner.knowledge_search = SimpleNamespace(warm=warmed.append)
    read: list[str] = []
    keep = runner.artifacts.get_json

    class Artifacts:
        def __getattr__(self, name):
            return getattr(app.state.artifacts, name)

        def get_json(self, key):
            read.append(key)
            return keep(key)

    runner.artifacts = Artifacts()
    active = app.state.knowledge.active(project_id)

    assert runner.wake({"project_id": project_id}) == {"awake": True, "version": active.version}
    assert active.snapshot_key in read
    assert warmed == [project_id]
    assert model.calls == [] and source_queries.sql == []
    assert app.state.questions.list(project_id, 10) == []


def test_a_project_without_knowledge_is_awake_too(app, project_id):
    assert app.state.question_runner.wake({"project_id": project_id}) == {"awake": True}
