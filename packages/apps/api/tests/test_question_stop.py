"""A question is answered by the model its asker picked among the choices (Claude alone),
and may be stopped while it is answered: by its asker or an owner, recorded on it, read by
the answer loop at its next path or query, the question ending cancelled with what its
queries were billed so far."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from adapters.execution import analysis as execution_analysis
from application.analysis import analysis
from application.projects.access import Role
from application.questions.question_intake import cancel_question
from application.questions.question_store import Question, new_id
from application.settings import Settings
from core.analysis.athena import QueryResult
from core.stopping import Cancelled

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
COUNTED = {
    "answerable": True,
    "measures": [{"metric": "game_dw.sales_txn.sales_txn_rows", "label": "결제 건수"}],
}
OTHER_MODEL = "global.anthropic.claude-haiku-5-5"


@pytest.fixture
def project_id(client, as_user):
    made = client.post("/projects", json={"name": "p"}, headers=as_user("owner")).json()["id"]
    client.post(
        f"/projects/{made}/sources", json={"name": "DW", "config": CONFIG}, headers=as_user("owner")
    )
    return made


@pytest.fixture
def counted(project_id, scoped):
    """COUNTED in the knowledge's ids: the project's analysis issued them."""
    return scoped(project_id, COUNTED)


@pytest.fixture
def stopping(app):
    app.state.stop_questions = True


def running(app, project_id, user="owner") -> Question:
    """A question being answered (its run elsewhere: the worker, the answerer)."""
    question = Question(
        id=new_id("question"),
        project_id=project_id,
        question="결제 건수",
        asked_by=user,
        asked_at=datetime.now(UTC),
        status="running",
    )
    app.state.questions.put(question)
    return question


def cancel(client, project_id, question_id, headers):
    return client.post(f"/projects/{project_id}/questions/{question_id}/cancel", headers=headers)


def test_the_composer_is_offered_the_claude_models_the_default_first_and_whether_it_may_stop(
    app, client, project_id, as_user
):
    said = client.get(f"/projects/{project_id}/question-options", headers=as_user("owner")).json()
    ids = [m["id"] for m in said["models"]]
    assert ids[0] == said["default_model"] == app.state.question_runner.model_id
    assert OTHER_MODEL in ids and all(".anthropic.claude-" in m for m in ids)
    assert all(m["label"] and m["kind"] for m in said["models"])
    assert said["stop"] is False
    app.state.stop_questions = True
    assert client.get(f"/projects/{project_id}/question-options", headers=as_user("owner")).json()[
        "stop"
    ]
    gone = client.get(f"/projects/{project_id}/question-options", headers=as_user("outsider"))
    assert gone.status_code == 404


def test_only_claude_models_may_be_listed_and_the_default_is_always_one():
    with pytest.raises(ValidationError, match="Claude"):
        Settings(
            auth_mode="dev", question_models="global.anthropic.claude-sonnet-5-5,vendor.other-1"
        )
    with pytest.raises(ValidationError, match="Claude"):
        Settings(auth_mode="dev", llm_model_id="vendor.other-1")
    listed = Settings(auth_mode="dev", question_models=OTHER_MODEL)
    assert listed.model_choices == (listed.llm_model_id, OTHER_MODEL)


def test_a_question_asked_through_the_api_is_answered_with_its_picked_model(
    app, client, project_id, as_user, model, counted
):
    model.spec = counted
    model.calls.clear()
    asked = client.post(
        f"/projects/{project_id}/questions",
        json={"question": "결제 건수", "model_id": OTHER_MODEL},
        headers=as_user("owner"),
    ).json()
    kept = client.get(
        f"/projects/{project_id}/questions/{asked['id']}", headers=as_user("owner")
    ).json()
    assert (kept["status"], kept["model_id"], kept["answer"]["model_id"]) == (
        "answered", OTHER_MODEL, OTHER_MODEL,
    )  # fmt: skip
    assert {c["modelId"] for c in model.calls} == {OTHER_MODEL}

    unknown = client.post(
        f"/projects/{project_id}/questions",
        json={"question": "결제 건수", "model_id": "vendor.other-1"},
        headers=as_user("owner"),
    ).json()
    assert unknown["model_id"] == app.state.question_runner.model_id


def test_a_stop_is_refused_until_stopping_is_turned_on(app, client, project_id, as_user):
    question = running(app, project_id)
    assert cancel(client, project_id, question.id, as_user("owner")).status_code == 409
    assert not app.state.questions.get(project_id, question.id).cancel_requested


def test_a_question_is_stopped_by_its_asker_or_an_owner_and_by_no_one_else(
    app, client, project_id, as_user, stopping
):
    app.state.projects.add_member(project_id, "viewer", Role.VIEWER)
    app.state.projects.add_member(project_id, "editor", Role.EDITOR)
    theirs = running(app, project_id, user="viewer")
    # Not a member, or a member who did not ask it and owns nothing: it is not there.
    for other in ("outsider", "editor"):
        assert cancel(client, project_id, theirs.id, as_user(other)).status_code == 404
    assert not app.state.questions.get(project_id, theirs.id).cancel_requested
    asked = cancel(client, project_id, theirs.id, as_user("viewer"))
    assert (asked.status_code, asked.json()["cancel_requested"]) == (200, True)
    # The owner answers for what the project's questions scan.
    owned = running(app, project_id, user="viewer")
    assert cancel(client, project_id, owned.id, as_user("owner")).json()["cancel_requested"]
    assert cancel(client, project_id, "q-none", as_user("owner")).status_code == 404


def test_a_question_no_longer_running_is_returned_as_it_is(
    app, client, project_id, as_user, model, stopping, counted
):
    model.spec = counted
    asked = client.post(
        f"/projects/{project_id}/questions",
        json={"question": "결제 건수"},
        headers=as_user("owner"),
    ).json()
    said = cancel(client, project_id, asked["id"], as_user("owner")).json()
    assert (said["status"], said["cancel_requested"]) == ("answered", False)


def test_a_question_stopped_before_its_run_begins_is_cancelled_asking_no_model(
    app, project_id, model, stopping, counted
):
    model.spec = counted
    model.calls.clear()
    question = running(app, project_id)
    cancel_question(app.state.projects, app.state.questions, project_id, question.id, "owner")
    runner = app.state.question_runner
    assert runner.run({"project_id": project_id, "question_id": question.id}) == {
        "status": "cancelled"
    }
    kept = app.state.questions.get(project_id, question.id)
    assert (kept.status, kept.answer.status, kept.finished_at is not None) == (
        "cancelled", "cancelled", True,
    )  # fmt: skip
    assert model.calls == []


def test_a_stop_that_comes_while_the_last_query_runs_keeps_the_question_cancelled_and_billed(
    app, client, project_id, as_user, model, stopping, counted
):
    model.spec = counted
    stored = app.state.questions

    def stopped_meanwhile(source, consume, max_scanned_bytes=None, *, stop=None):
        def query(sql):
            # The asker stops it while the query runs; the query ends on its own all the same.
            cancel_question(app.state.projects, stored, project_id, stop.question_id, "owner")
            return QueryResult(["n"], [["3"]], 2_048)

        return query

    app.state.question_runner.query_factory = stopped_meanwhile
    asked = client.post(
        f"/projects/{project_id}/questions",
        json={"question": "결제 건수"},
        headers=as_user("owner"),
    ).json()
    kept = client.get(
        f"/projects/{project_id}/questions/{asked['id']}", headers=as_user("owner")
    ).json()
    # What the person saw (stopped) is what is kept; what it scanned is billed to it.
    assert (kept["status"], kept["answer"]["status"]) == ("cancelled", "cancelled")
    assert kept["answer"]["billed_bytes"] == 2_048
    assert kept["answer"]["rows"] == []


def test_a_stop_reaches_a_query_running_in_the_worker_by_the_question_s_id(monkeypatch):
    sent = {}

    def worker(name, event, **_):
        sent.update(event)
        return {"failed": "question.cancelled", "cancelled": True, "scanned_bytes": 512}

    monkeypatch.setattr(execution_analysis.lambdas, "call", worker)
    billed = []
    stop = analysis.Stop("p", "q-1", lambda: False)
    query = execution_analysis.worker_query("worker")(_source(), billed.append, stop=stop)
    with pytest.raises(Cancelled) as raised:
        query("SELECT 1")
    assert sent["question_id"] == "q-1"
    assert (raised.value.scanned_bytes, billed) == (512, [512])


def test_the_worker_stops_a_question_s_query_its_asker_stopped(monkeypatch):
    from knoria_worker import analysis_worker

    asked: dict[str, object] = {}

    class Runner:
        class sources:
            @staticmethod
            def get(project_id, source_id):
                return _source()

        @staticmethod
        def snapshot(project_id):
            return None

        @staticmethod
        def stop_of(project_id, question_id):
            asked["of"] = (project_id, question_id)
            return analysis.Stop(project_id, question_id, lambda: True)

    def held(source, consume, limit=None, *, policy=None, stop=None):
        def query(sql):
            assert stop is not None and stop.requested()
            raise Cancelled(300)

        return query

    monkeypatch.setattr(analysis_worker, "_questions", lambda: Runner())
    monkeypatch.setattr(analysis_worker, "source_columns", lambda snapshot, source_id: {})
    monkeypatch.setattr(analysis_worker, "guard_sql", lambda sql, columns: None)
    monkeypatch.setattr(analysis_worker, "source_query", held)
    said = analysis_worker._source_query(
        {"project_id": "p", "source_id": "s1", "sql": "SELECT 1", "question_id": "q-1"}
    )
    assert asked["of"] == ("p", "q-1")
    assert said == {
        "failed": "question.cancelled",
        "cancelled": True,
        "scanned_bytes": 300,
        "billing_known": False,
    }


def _source():
    from application.projects.source_store import Source

    return Source.model_validate(
        {
            "id": "s1",
            "project_id": "p",
            "kind": "athena_glue",
            "name": "DW",
            "config": CONFIG,
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-01T00:00:00Z",
        }
    )
