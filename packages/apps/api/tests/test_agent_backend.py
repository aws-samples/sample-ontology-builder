"""Only explicit local development may run agent query orchestration inline."""

import pytest
from fastapi import FastAPI

from application.questions.question_starters import BackgroundQuestionStarter
from application.settings import Settings
from knoria_api import agent_setup


def test_dev_without_question_worker_uses_complete_local_app_once(app, monkeypatch):
    configured = Settings(
        auth_mode="dev",
        question_function_name="",
        source_function_name="remote-sql-only",
        split_questions=True,
    )
    made = []
    original_agent = app.state.agent_service

    def create_app(*, settings):
        made.append(settings)
        return app

    from knoria_answerer import local

    monkeypatch.setattr(local, "create_app", create_app)
    monkeypatch.setattr(
        agent_setup, "backend", lambda *_: pytest.fail("remote MCP backend selected")
    )
    monkeypatch.setattr(
        agent_setup, "attach", lambda *_: pytest.fail("agent service attached twice")
    )
    found = local.backend(configured)
    assert found is app and made == [configured]
    assert made[0].source_function_name == "remote-sql-only"
    assert isinstance(found.state.question_starter, BackgroundQuestionStarter)
    assert found.state.question_runner.start_part == found.state.question_starter.start
    assert found.state.question_starter._runner is found.state.question_runner
    assert found.state.agent_service is original_agent


@pytest.mark.parametrize("auth", ["dev", "cognito"])
def test_configured_worker_keeps_the_existing_remote_backend(auth, monkeypatch):
    configured = Settings(
        auth_mode=auth,
        question_function_name="question-worker",
        cognito_region="us-east-1",
        cognito_user_pool_id="pool",
        cognito_client_id="client",
    )
    app = FastAPI()
    calls = []
    monkeypatch.setattr(
        agent_setup, "backend", lambda settings: calls.append(("backend", settings)) or app
    )
    monkeypatch.setattr(
        agent_setup, "attach", lambda found, settings: calls.append(("attach", found, settings))
    )
    monkeypatch.setattr("knoria_api.app.create_app", lambda **_: pytest.fail("local app selected"))
    assert agent_setup.agent_backend(configured) is app
    assert calls == [("backend", configured), ("attach", app, configured)]


def test_production_still_requires_a_question_worker(monkeypatch):
    configured = Settings(
        auth_mode="cognito",
        question_function_name="",
        table_name="table",
        artifact_bucket="artifacts",
        document_bucket="documents",
        document_vector_index_arn="arn:aws:s3vectors:us-east-1:123456789012:bucket/test/index/test",
        cognito_region="us-east-1",
        cognito_user_pool_id="pool",
        cognito_client_id="client",
    )
    monkeypatch.setattr(
        "knoria_api.app.create_app", lambda **_: pytest.fail("production ran inline")
    )
    with pytest.raises(
        ValueError, match="Remote MCP requires deployed stores and the question worker"
    ):
        agent_setup.agent_backend(configured)


def test_local_starter_returns_before_the_query_and_preserves_request_context():
    from contextvars import ContextVar
    from datetime import UTC, datetime
    from threading import Event
    from types import SimpleNamespace

    from application.questions.question_store import Question

    context = ContextVar("local-question-context", default="missing")
    running, release = Event(), Event()
    seen = []

    def run(event):
        seen.append((event, context.get()))
        running.set()
        assert release.wait(3)
        return {"status": "answered"}

    starter = BackgroundQuestionStarter(SimpleNamespace(run=run))
    question = Question(
        id="q",
        project_id="p",
        question="q",
        asked_by="user",
        asked_at=datetime.now(UTC),
        status="running",
    )
    token = context.set("request")
    try:
        starter.start(question)
        assert running.wait(3)
        assert not release.is_set()
        assert seen == [({"project_id": "p", "question_id": "q"}, "request")]
    finally:
        context.reset(token)
        release.set()
        starter.close()
