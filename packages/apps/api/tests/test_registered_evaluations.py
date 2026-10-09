from datetime import UTC, datetime

import pytest

from application.knowledge.evaluation_runner import execute
from application.projects.access import Role
from application.questions.question_runner import QuestionRunner
from core.query.answer import Answer

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
CASE = {
    "title": "결제 수",
    "question": "결제 수는?",
    "suite": "결제",
    "checks": [{"kind": "number", "minimum": 2, "maximum": 2}],
}
TERM = {
    "kind": "term.add",
    "term": {
        "term": "결제",
        "meaning": "확인한 결제",
        "source": "test",
        "added_by": "alice",
        "added_at": datetime.now(UTC).isoformat(),
    },
}


@pytest.fixture
def project(client, as_user, app, monkeypatch):
    id = client.post("/projects", json={"name": "evaluation"}, headers=as_user("alice")).json()[
        "id"
    ]
    client.post(
        f"/projects/{id}/sources", json={"name": "DW", "config": CONFIG}, headers=as_user("alice")
    )
    app.state.projects.add_member(id, "viewer", Role.VIEWER)

    def ask(self, project_id, text, snapshot, **kwargs):
        assert kwargs["pins"].today is not None
        return Answer(
            question=text,
            status="answered",
            knowledge_version=snapshot.version,
            columns=["count"],
            rows=[["2" if snapshot.terms else "1"]],
        )

    monkeypatch.setattr(QuestionRunner, "ask", ask)
    return id


def test_cases_have_revisions_and_only_project_editors_can_change_them(client, as_user, project):
    base = f"/projects/{project}/evaluations/cases"
    assert client.post(base, json=CASE, headers=as_user("viewer")).status_code == 403
    assert client.get(base, headers=as_user("outsider")).status_code == 404
    made = client.post(base, json=CASE, headers=as_user("alice"))
    assert made.status_code == 201
    case = made.json()
    update = CASE | {"title": "새 제목", "revision": 1}
    assert (
        client.put(f"{base}/{case['id']}", json=update, headers=as_user("alice")).status_code == 200
    )
    assert (
        client.put(f"{base}/{case['id']}", json=update, headers=as_user("alice")).status_code == 409
    )
    assert client.get(base, headers=as_user("viewer")).json()["cases"][0]["revision"] == 2


def test_a_candidate_is_evaluated_without_changing_knowledge_or_conversations(
    client, as_user, project, app
):
    base = f"/projects/{project}/evaluations"
    case = client.post(f"{base}/cases", json=CASE, headers=as_user("alice")).json()
    before = app.state.question_runner.snapshot(project)
    response = client.post(
        f"{base}/runs",
        json={"case_ids": [case["id"]], "changes": [TERM], "today": "2026-08-01"},
        headers=as_user("alice"),
    )
    assert response.status_code == 202, response.text
    run = client.get(f"{base}/runs/{response.json()['id']}", headers=as_user("alice")).json()
    assert run["status"] == "completed", run
    [result] = run["results"]
    assert (result["before"]["verdict"], result["after"]["verdict"]) == ("failed", "passed")
    assert result["change"] == "improved" and run["today"] == "2026-08-01"
    assert app.state.question_runner.snapshot(project) == before
    assert app.state.questions.list(project, 100) == []
    assert app.state.knowledge_changes.pending(project) == []
    assert app.state.verified.list(project) == []


def test_queued_run_keeps_case_revision_and_duplicate_invocation_does_not_repeat_it(
    client, as_user, project, app
):
    base = f"/projects/{project}/evaluations"
    app.state.evaluation_start = lambda *_: None
    case = client.post(f"{base}/cases", json=CASE, headers=as_user("alice")).json()
    started = client.post(
        f"{base}/runs", json={"case_ids": [case["id"]]}, headers=as_user("alice")
    ).json()
    client.put(
        f"{base}/cases/{case['id']}",
        json=CASE | {"revision": 1, "title": "바뀐 기준"},
        headers=as_user("alice"),
    )
    store = app.state.evaluations
    execute(store, app.state.question_runner, project, started["id"])
    first = store.get_run(project, started["id"])
    assert first.cases[0].revision == 1 and first.cases[0].title == CASE["title"]
    execute(store, app.state.question_runner, project, started["id"])
    assert store.get_run(project, started["id"]) == first


def test_an_evaluation_names_the_base_and_changes_it_was_reviewed_on(client, as_user, project):
    base = f"/projects/{project}/evaluations"
    case = client.post(f"{base}/cases", json=CASE, headers=as_user("alice")).json()
    for extra in ({"base_version": 999}, {"impact_token": "stale"}):
        response = client.post(
            f"{base}/runs", json={"case_ids": [case["id"]]} | extra, headers=as_user("alice")
        )
        assert response.status_code == 409
    assert (
        client.post(
            f"{base}/runs", json={"case_ids": [case["id"]]}, headers=as_user("viewer")
        ).status_code
        == 403
    )


def test_reference_sql_must_be_read_only(client, as_user, project):
    response = client.post(
        f"/projects/{project}/evaluations/cases",
        json=CASE | {"checks": [{"kind": "sql_result", "value": "DELETE FROM game_dw.sales_txn"}]},
        headers=as_user("alice"),
    )
    assert response.status_code == 422


def test_large_runs_continue_from_completed_cases_without_repeating_answers(
    client, as_user, project, app
):
    base = f"/projects/{project}/evaluations"
    app.state.evaluation_start = lambda *_: None
    ids = [
        client.post(
            f"{base}/cases", json=CASE | {"title": f"기준 {i}"}, headers=as_user("alice")
        ).json()["id"]
        for i in range(9)
    ]
    started = client.post(f"{base}/runs", json={"case_ids": ids}, headers=as_user("alice")).json()
    store = app.state.evaluations
    scheduled = []
    for count, status in [(4, "queued"), (8, "queued"), (9, "completed")]:
        execute(
            store,
            app.state.question_runner,
            project,
            started["id"],
            continuation=lambda *args: scheduled.append(args),
        )
        run = store.get_run(project, started["id"])
        assert len(run.results) == count and run.status == status
        assert len({r.case_id for r in run.results}) == count
    assert len(scheduled) == 2
    assert not store.fail_queued(project, started["id"], "late delivery failure")


def test_reference_history_and_case_revision_are_bound_before_starting(client, as_user, project):
    base = f"/projects/{project}/evaluations"
    created = client.post(f"{base}/cases", json=CASE, headers=as_user("alice")).json()
    client.put(
        f"{base}/cases/{created['id']}",
        json=CASE | {"revision": 1, "title": "수정한 기준"},
        headers=as_user("alice"),
    )
    history = client.get(
        f"{base}/cases/{created['id']}/revisions", headers=as_user("viewer")
    ).json()["cases"]
    assert [(c["revision"], c["title"]) for c in history] == [
        (2, "수정한 기준"),
        (1, CASE["title"]),
    ]
    response = client.post(
        f"{base}/runs",
        json={"case_ids": [created["id"]], "case_revisions": {created["id"]: 1}},
        headers=as_user("alice"),
    )
    assert response.status_code == 409


def test_worker_authorizes_the_stored_requester_and_runs_registered_cases(
    client, as_user, project, app, monkeypatch
):
    from types import SimpleNamespace

    from adapters.persistence import evaluation_store
    from knoria_worker import analysis_worker

    base = f"/projects/{project}/evaluations"
    app.state.evaluation_start = lambda *_: None
    case = client.post(f"{base}/cases", json=CASE, headers=as_user("alice")).json()
    run = client.post(
        f"{base}/runs", json={"case_ids": [case["id"]]}, headers=as_user("alice")
    ).json()
    monkeypatch.setattr(analysis_worker, "_questions", lambda: app.state.question_runner)
    monkeypatch.setattr(analysis_worker, "DynamoProjectRepository", lambda _: app.state.projects)
    monkeypatch.setattr(
        analysis_worker,
        "get_settings",
        lambda: SimpleNamespace(
            table_name="test",
            question_function_name="",
        ),
    )
    monkeypatch.setattr(
        evaluation_store, "DynamoEvaluationRepository", lambda *_: app.state.evaluations
    )
    result = analysis_worker._evaluate_registered({"project_id": project, "run_id": run["id"]})
    assert result == {"run_id": run["id"]}
    assert app.state.evaluations.get_run(project, run["id"]).status == "completed"
