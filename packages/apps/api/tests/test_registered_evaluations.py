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


@pytest.mark.parametrize("status", ["answered", "needs_clarification", "not_answerable"])
def test_status_and_performance_need_a_required_correctness_criterion(
    client, as_user, project, status
):
    base = f"/projects/{project}/evaluations/cases"
    body = CASE | {
        "checks": [
            {"kind": "status", "value": status},
            {"kind": "latency", "maximum": 5000},
            {"kind": "not_contains", "value": "forbidden"},
            {"kind": "contains", "value": "confirmed", "required": False},
        ]
    }
    response = client.post(base, json=body, headers=as_user("alice"))
    assert response.status_code == 422
    assert "필수 기준" in response.json()["detail"]
    assert client.get(base, headers=as_user("alice")).json()["total"] == 0
    body["checks"][-1]["required"] = True
    made = client.post(base, json=body, headers=as_user("alice"))
    assert made.status_code == 201
    case = made.json()
    body["checks"][-1]["required"] = False
    assert (
        client.put(
            f"{base}/{case['id']}",
            json=body | {"revision": 1},
            headers=as_user("alice"),
        ).status_code
        == 422
    )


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
        lambda: app.state.connection_settings.model_copy(
            update={"table_name": "test", "question_function_name": ""}
        ),
    )
    monkeypatch.setattr(
        evaluation_store, "DynamoEvaluationRepository", lambda *_: app.state.evaluations
    )
    result = analysis_worker._evaluate_registered({"project_id": project, "run_id": run["id"]})
    assert result == {"run_id": run["id"]}
    assert app.state.evaluations.get_run(project, run["id"]).status == "completed"


def test_duplicate_runs_and_cancellation_are_enforced_on_the_server(client, as_user, project, app):
    base = f"/projects/{project}/evaluations"
    app.state.evaluation_start = lambda *_: None
    case = client.post(f"{base}/cases", json=CASE, headers=as_user("alice")).json()
    body = {"case_ids": [case["id"]]}
    first = client.post(f"{base}/runs", json=body, headers=as_user("alice")).json()
    assert client.post(f"{base}/runs", json=body, headers=as_user("alice")).status_code == 409
    path = f"{base}/runs/{first['id']}/cancel"
    assert client.post(path, headers=as_user("viewer")).status_code == 403
    assert client.post(path, headers=as_user("outsider")).status_code == 404
    assert client.post(path, headers=as_user("alice")).json()["status"] == "cancelled"
    assert client.post(f"{base}/runs", json=body, headers=as_user("alice")).status_code == 202


def test_interrupted_comparisons_keep_the_baseline_and_resume_the_unfinished_side(
    client, as_user, project, app, monkeypatch
):
    base = f"/projects/{project}/evaluations"
    app.state.evaluation_start = lambda *_: None
    case = client.post(f"{base}/cases", json=CASE, headers=as_user("alice")).json()
    run = client.post(
        f"{base}/runs", json={"case_ids": [case["id"]], "changes": [TERM]}, headers=as_user("alice")
    ).json()
    remaining = [900]
    calls = []
    cut = [True]

    def ask(self, _project, question, snapshot, **_kwargs):
        side = "after" if snapshot.terms else "before"
        calls.append(side)
        if side == "after" and cut[0]:
            remaining[0] = 20
        return Answer(
            question=question,
            status="answered",
            knowledge_version=snapshot.version,
            columns=["count"],
            rows=[["2" if snapshot.terms else "1"]],
        )

    monkeypatch.setattr(QuestionRunner, "ask", ask)
    store = app.state.evaluations
    continuations = []
    execute(
        store,
        app.state.question_runner,
        project,
        run["id"],
        continuation=lambda *args: continuations.append(args),
        remaining_s=lambda: remaining[0],
    )
    interrupted = store.get_run(project, run["id"])
    assert interrupted.status == "queued" and interrupted.results == []
    assert store.checkpoint(interrupted, case["id"]).before.verdict == "failed"
    cut[0], remaining[0] = False, 900
    execute(store, app.state.question_runner, project, run["id"], remaining_s=lambda: remaining[0])
    assert calls == ["before", "after", "after"]
    complete = store.get_run(project, run["id"])
    assert complete.status == "completed" and complete.results[0].change == "improved"


def test_reference_sql_is_executed_once_for_both_sides(client, as_user, project, app, monkeypatch):
    from application.questions.pins import Pins
    from core.analysis.athena import QueryResult

    base = f"/projects/{project}/evaluations"
    sql = "SELECT count(*) AS n FROM game_dw.sales_txn"
    case = client.post(
        f"{base}/cases",
        json=CASE | {"checks": [{"kind": "sql_result", "value": sql}]},
        headers=as_user("alice"),
    ).json()
    calls = []

    def sql_runner(*_args, **_kwargs):
        def read(_table, query):
            calls.append(query)
            return QueryResult(["n"], [["2"]], 0)

        return read

    monkeypatch.setattr(QuestionRunner, "pin", lambda self, p, s, today: Pins(today=today))
    monkeypatch.setattr(QuestionRunner, "sql_runner", sql_runner)
    result = client.post(
        f"{base}/runs", json={"case_ids": [case["id"]], "changes": [TERM]}, headers=as_user("alice")
    )
    assert result.status_code == 202
    assert calls == [sql]


def test_large_run_responses_are_paged_and_stay_below_the_lambda_payload_limit():
    from application.knowledge.evaluation_models import (
        EvaluationAnswer,
        EvaluationRun,
        ReferenceCase,
        ReferenceResult,
    )
    from application.knowledge.evaluation_results import bounded_result
    from knoria_api.evaluations import run_page

    now = datetime.now(UTC)
    reference = ReferenceCase(
        id="c",
        project_id="p",
        title="baseline",
        question="count?",
        checks=[{"kind": "status", "value": "answered"}],
        created_by="editor",
        updated_at=now,
    )
    answer = EvaluationAnswer(
        status="answered",
        verdict="passed",
        total_rows=100,
        columns=["column" * 30] * 40,
        rows=[["\\\u0001" * 500] * 40] * 20,
        sql="SELECT '" + "한" * 40000,
        message="한" * 4000,
    )
    run = EvaluationRun(
        id="r",
        project_id="p",
        requested_by="editor",
        created_at=now,
        base_version=1,
        model_id="test",
        candidate_model_id="test",
        today=now.date(),
        cases=[reference.model_copy(update={"id": str(i)}) for i in range(200)],
        results=[
            bounded_result(
                ReferenceResult(
                    case_id=str(i), revision=1, title="count", before=answer, after=answer
                )
            )
            for i in range(200)
        ],
    )
    page = run_page(run)
    assert len(page.results) == 20 and page.next == 20
    assert len(page.model_dump_json().encode()) < 5_000_000
    assert page.summary.cases == 200
    assert page.results[0].before.total_rows == 100


def test_cases_of_a_wave_are_answered_at_once_and_kept_in_case_order(
    client, as_user, project, app, monkeypatch
):
    """CASE_LANES cases are answered at the same time (a case's time is its model calls),
    and their results are written in case order; a case whose answer fails is a failed
    result of its own, the others' kept."""
    import threading
    import time as clock

    from application.knowledge import evaluation_runner

    base = f"/projects/{project}/evaluations"
    app.state.evaluation_start = lambda *_: None
    ids = [
        client.post(
            f"{base}/cases",
            json=CASE | {"title": f"기준 {i}", "question": f"질문 {i}"},
            headers=as_user("alice"),
        ).json()["id"]
        for i in range(evaluation_runner.CASE_LANES)
    ]
    together, peak, lock = [0], [0], threading.Lock()

    def ask(self, project_id, text, snapshot, **kwargs):
        with lock:
            together[0] += 1
            peak[0] = max(peak[0], together[0])
        clock.sleep(0.2)
        with lock:
            together[0] -= 1
        if text == "질문 1":
            raise RuntimeError("provider failed")
        return Answer(
            question=text,
            status="answered",
            knowledge_version=snapshot.version,
            columns=["count"],
            rows=[["2"]],
        )

    monkeypatch.setattr(QuestionRunner, "ask", ask)
    started = client.post(f"{base}/runs", json={"case_ids": ids}, headers=as_user("alice")).json()
    store = app.state.evaluations
    execute(store, app.state.question_runner, project, started["id"])
    run = store.get_run(project, started["id"])
    assert peak[0] == evaluation_runner.CASE_LANES
    assert [r.case_id for r in run.results] == ids
    assert run.status == "completed"
    assert [r.before.verdict == "passed" for r in run.results] == [True, False, True, True]


def test_every_model_call_of_an_evaluation_answer_is_metered(
    client, as_user, project, app, monkeypatch
):
    from application.questions import cost_metrics

    said = []
    monkeypatch.setattr(
        cost_metrics, "spent", lambda tokens, model_id, engine: said.append((engine, tokens))
    )

    class Usage:
        def converse(self, **request):
            return {"usage": {"inputTokens": 100, "outputTokens": 10}}

    def ask(self, project_id, text, snapshot, **kwargs):
        # Two calls, as linking and an answer path make: both counted, said once.
        client = self.model_client()
        client.converse(modelId=self.model_id, messages=[])
        client.converse(modelId=self.model_id, messages=[])
        return Answer(
            question=text,
            status="answered",
            knowledge_version=snapshot.version,
            columns=["count"],
            rows=[["2"]],
        )

    monkeypatch.setattr(QuestionRunner, "ask", ask)
    app.state.evaluation_model_client = Usage
    base = f"/projects/{project}/evaluations"
    case = client.post(f"{base}/cases", json=CASE, headers=as_user("alice")).json()
    response = client.post(
        f"{base}/runs", json={"case_ids": [case["id"]]}, headers=as_user("alice")
    )
    assert response.status_code == 202, response.text
    assert said == [("evaluation", {"input": 200, "cached": 0, "written": 0, "output": 20})]
