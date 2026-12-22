"""A wave's state is written before its invocation's deadline, and before its process
runs out of memory, whatever its lanes are doing (a wave near the memory limit
once was silent for 800 s, timed out, and its run waited out its lease)."""

import logging
import threading
import time

import pytest

from application.knowledge import evaluation_runner
from application.knowledge.evaluation_control import (
    MODEL_SECONDS,
    WRITE_SECONDS,
    EvaluationControl,
)
from application.knowledge.evaluation_runner import CASE_LANES, execute
from application.projects.access import Role
from application.questions.question_runner import QuestionRunner
from core.query.answer import Answer

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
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
    app.state.evaluation_start = lambda *_: None
    monkeypatch.setattr(evaluation_runner, "JOIN_POLL_SECONDS", 0.01)
    monkeypatch.setattr(evaluation_runner, "PAUSE_GRACE_SECONDS", 0.2)
    return id


def answered(text, snapshot):
    return Answer(
        question=text,
        status="answered",
        knowledge_version=snapshot.version,
        columns=["count"],
        rows=[["2"]],
    )


def started(client, as_user, project, count):
    base = f"/projects/{project}/evaluations"
    ids = [
        client.post(
            f"{base}/cases",
            json={
                "title": f"기준 {i}",
                "question": f"질문 {i}",
                "suite": "결제",
                "checks": [{"kind": "number", "minimum": 2, "maximum": 2}],
            },
            headers=as_user("alice"),
        ).json()["id"]
        for i in range(count)
    ]
    run = client.post(f"{base}/runs", json={"case_ids": ids}, headers=as_user("alice")).json()
    return run["id"], ids


def test_a_lane_that_reaches_no_check_does_not_keep_the_run_past_its_deadline(
    client, as_user, project, app, monkeypatch, caplog
):
    """A lane stuck where no check runs (a long read, a thrashing process): at the write
    margin the wave's own thread writes the run's state and hands it on."""
    remaining = [900.0]
    release = threading.Event()

    def ask(self, project_id, text, snapshot, **kwargs):
        if text == "질문 1":
            remaining[0] = WRITE_SECONDS - 1  # the invocation's end is near...
            release.wait(10)  # ...and this lane reaches no check before it
        return answered(text, snapshot)

    monkeypatch.setattr(QuestionRunner, "ask", ask)
    run_id, _ = started(client, as_user, project, 2)
    store, scheduled = app.state.evaluations, []
    began = time.monotonic()
    with caplog.at_level(logging.WARNING):
        execute(
            store,
            app.state.question_runner,
            project,
            run_id,
            continuation=lambda *args: scheduled.append(args),
            remaining_s=lambda: remaining[0],
        )
    try:
        assert time.monotonic() - began < 5  # returned while the lane still ran
        run = store.get_run(project, run_id)
        assert run.status == "queued" and run.finished_at is None
        assert scheduled == [(project, run_id)]
        # The stuck case is no result: the next invocation answers it again.
        assert "질문 1" not in {r.title for r in run.results}
        assert any("evaluation.wave_paused" in m and "deadline" in m for m in caplog.messages)
    finally:
        release.set()


def test_a_call_waited_for_longer_is_held_to_the_run_and_counted_as_every_other(
    client, as_user, project, app, monkeypatch
):
    """The client a writer that looks at the data is asked through (QuestionRunner.
    patient_client): the run's own check before each call, and its tokens in its cost."""
    checked, spent = [], []

    class Model:
        def converse(self, **_):
            return {"usage": {"inputTokens": 7, "outputTokens": 3}}

    def ask(self, project_id, text, snapshot, **kwargs):
        checked.clear()
        self.patient_client().converse(modelId="m")
        return answered(text, snapshot)

    check = EvaluationControl.check
    monkeypatch.setattr(
        EvaluationControl, "check", lambda self, *a: checked.append(a) or check(self, *a)
    )
    monkeypatch.setattr(
        evaluation_runner.cost_metrics, "spent", lambda tokens, *_: spent.append(tokens)
    )
    monkeypatch.setattr(QuestionRunner, "ask", ask)
    runner = app.state.question_runner
    runner.patient_client = Model
    run_id, _ = started(client, as_user, project, 1)
    execute(app.state.evaluations, runner, project, run_id)

    assert app.state.evaluations.get_run(project, run_id).results[0].before.verdict == "passed"
    assert checked[0] == (MODEL_SECONDS,)
    assert {k: v for t in spent for k, v in t.items() if v} == {"input": 7, "output": 3}


def test_the_memory_guard_hands_a_running_wave_on_with_its_state_written(
    client, as_user, project, app, monkeypatch, caplog
):
    """Past MEMORY_SHARE the lanes are told to hand on at their next check: the run is
    queued again for an invocation of its own, no paused case a failed result."""
    over = [False]

    def ask(self, project_id, text, snapshot, **kwargs):
        over[0] = True  # the wave has taken the process past its share
        return answered(text, snapshot)

    monkeypatch.setattr(QuestionRunner, "ask", ask)
    run_id, _ = started(client, as_user, project, 2)
    store, scheduled = app.state.evaluations, []
    real_check = evaluation_runner.EvaluationControl.check

    def check(self, minimum_s=0):
        # The lanes' checks after the answer wait for the guard, as a slow lane would.
        waited = time.monotonic() + 2
        while over[0] and not self._paused and time.monotonic() < waited:
            time.sleep(0.005)
        return real_check(self, minimum_s)

    monkeypatch.setattr(evaluation_runner.EvaluationControl, "check", check)
    with caplog.at_level(logging.WARNING):
        execute(
            store,
            app.state.question_runner,
            project,
            run_id,
            continuation=lambda *args: scheduled.append(args),
            over_memory=lambda: over[0],
        )
    run = store.get_run(project, run_id)
    assert run.status == "queued" and scheduled == [(project, run_id)]
    assert all(r.before.status != "failed" for r in run.results)
    assert any("evaluation.wave_paused" in m and "memory" in m for m in caplog.messages)


def test_no_wave_begins_past_the_memory_share(client, as_user, project, app, monkeypatch):
    """Locally (no continuation) a run answers wave after wave in one process: the next
    one does not begin past the share; the done cases are kept, the run resumable."""
    monkeypatch.setattr(
        QuestionRunner, "ask", lambda self, _p, text, snapshot, **_k: answered(text, snapshot)
    )
    run_id, ids = started(client, as_user, project, CASE_LANES + 1)
    store = app.state.evaluations

    def over_memory():
        return len(store.get_run(project, run_id).results) >= CASE_LANES

    execute(store, app.state.question_runner, project, run_id, over_memory=over_memory)
    run = store.get_run(project, run_id)
    assert run.status == "interrupted"
    assert [r.case_id for r in run.results] == ids[:CASE_LANES]


def test_a_wave_within_its_time_and_memory_is_unchanged(client, as_user, project, app, monkeypatch):
    monkeypatch.setattr(
        QuestionRunner, "ask", lambda self, _p, text, snapshot, **_k: answered(text, snapshot)
    )
    run_id, ids = started(client, as_user, project, CASE_LANES)
    store = app.state.evaluations
    execute(store, app.state.question_runner, project, run_id, over_memory=lambda: False)
    run = store.get_run(project, run_id)
    assert run.status == "completed"
    assert [r.case_id for r in run.results] == ids
    assert all(r.before.verdict == "passed" for r in run.results)
