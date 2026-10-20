from collections import Counter
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from application.knowledge.evaluation_preparation import CHECKPOINT
from application.knowledge.evaluation_runner import execute
from application.questions import local_time
from application.questions.newest_data import NewestData
from application.questions.question_runner import QuestionRunner
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.answer import Answer
from packages.apps.api.tests.test_registered_evaluations import CASE
from packages.apps.api.tests.test_registered_evaluations import project as source_project


@pytest.fixture
def project(app, client, as_user, monkeypatch):
    return source_project.__wrapped__(client, as_user, app, monkeypatch)


@pytest.mark.parametrize("changed", [False, True])
def test_resumed_waves_share_the_run_clock_but_not_a_changed_data_basis(
    app,
    client,
    as_user,
    project,
    monkeypatch,
    changed,
):
    app.state.evaluation_start = lambda *_: None
    base = f"/projects/{project}/evaluations"
    ids = [
        client.post(
            base + "/cases",
            headers=as_user("alice"),
            json={
                **CASE,
                "title": str(i),
                "question": f"Question {i}",
                "as_of": "2026-09-01" if i < 4 else "2026-10-10",
            },
        ).json()["id"]
        for i in range(8)
    ]
    measured, pinned = Counter(), {}

    def measure(self, project_id, only, profiled):
        measured.update(only)
        day = self.artifacts.measurement_day.isoformat()
        # There is no partition on September 1: clamping a later newest date to it
        # would invent availability. Measure the greatest actual day within the bound.
        latest = "2026-08-31" if day == "2026-09-01" else "2026-10-01"
        return {id: {"date": latest, "earliest_date": "2026-07-01"} for id in only}

    def ask(self, project_id, text, snapshot, **kwargs):
        pinned[text] = kwargs["pins"]
        return Answer(
            question=text,
            status="answered",
            knowledge_version=snapshot.version,
            columns=["count"],
            rows=[["2"]],
        )

    monkeypatch.setattr(NewestData, "_measure_newest", measure)
    monkeypatch.setattr(QuestionRunner, "ask", ask)
    run_id = client.post(
        base + "/runs", headers=as_user("alice"), json={"case_ids": ids, "today": "2026-10-19"}
    ).json()["id"]
    store, runner = app.state.evaluations, app.state.question_runner
    execute(store, runner, project, run_id, continuation=lambda *_: None)
    first = store.get_run(project, run_id)
    assert first.status == "queued" and len(first.results) == 4, first.error
    checkpoint = store.checkpoint(first, CHECKPOINT)
    assert checkpoint.preparation["newest"]
    # More than the operational cache TTL: an evaluation still reads its own clock.
    now = local_time.now()
    monkeypatch.setattr(local_time, "now", lambda: now + timedelta(hours=2))
    if changed:
        source = app.state.sources.list(project)[0]
        source.name += " changed"
        app.state.sources.put(source)
    execute(store, runner, project, run_id, continuation=lambda *_: None)
    ended = store.get_run(project, run_id)
    assert measured and set(measured.values()) == ({1} if changed else {2})
    if changed:
        assert ended.status == "failed" and "기준" in ended.error
        assert len(ended.results) == 4
    else:
        assert ended.status == "completed" and len(ended.results) == 8
        assert all(p.newest_date == "2026-08-31" for p in pinned["Question 0"].tables.values())
        assert all(p.newest_date == "2026-10-01" for p in pinned["Question 4"].tables.values())
        another = client.post(
            base + "/runs", headers=as_user("alice"), json={"case_ids": ids[:1]}
        ).json()["id"]
        execute(store, runner, project, another)
        assert set(measured.values()) == {3}


@pytest.mark.parametrize(
    ("measured", "expected"),
    [
        ({"partition": {"day": "20260831"}}, {"day": "20260831"}),
        ({}, None),
        ({"failed": True}, None),
    ],
)
def test_a_pinned_partition_uses_the_actual_past_measurement_not_an_invented_day(
    monkeypatch, measured, expected
):
    table = TableKnowledge(
        id="daily",
        source_id="s",
        database="d",
        name="daily",
        role="snapshot",
        columns=[ColumnKnowledge(name="day", type="string", role="time", partition_key=True)],
        temporal_partition_keys=["day"],
        latest_partition={"day": "20261014"},
        newest_date="2026-10-14",
    )
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[table],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    runner = object.__new__(NewestData)
    runner.artifacts = SimpleNamespace(newest_frozen=True, measurement_day=date(2026, 9, 1))
    monkeypatch.setattr(runner, "_newest", lambda *_: {"daily": {"version": 1, **measured}})
    pinned = runner.pin("p", snapshot, date(2026, 9, 1)).tables["daily"]
    assert pinned.latest_partition == expected
    assert pinned.newest_date is None
    assert snapshot.tables[0].latest_partition == {"day": "20261014"}


def test_a_failed_run_clock_write_cannot_silently_remeasure_on_the_next_wave(
    app, client, as_user, project, monkeypatch
):
    app.state.evaluation_start = lambda *_: None
    base = f"/projects/{project}/evaluations"
    case = client.post(base + "/cases", headers=as_user("alice"), json=CASE).json()
    run_id = client.post(
        base + "/runs", headers=as_user("alice"), json={"case_ids": [case["id"]]}
    ).json()["id"]
    store, runner = app.state.evaluations, app.state.question_runner
    save = store.save_checkpoint
    answered = []

    def fail_clock(run, case_id, progress):
        if case_id == CHECKPOINT:
            raise OSError("checkpoint unavailable")
        return save(run, case_id, progress)

    monkeypatch.setattr(store, "save_checkpoint", fail_clock)
    monkeypatch.setattr(
        NewestData,
        "_measure_newest",
        lambda self, project_id, only, profiled: {id: {"date": "2026-08-31"} for id in only},
    )
    monkeypatch.setattr(QuestionRunner, "ask", lambda *args, **kwargs: answered.append(args))
    execute(store, runner, project, run_id)
    run = store.get_run(project, run_id)
    assert run.status == "failed" and "checkpoint unavailable" in run.error
    assert not answered and not run.results
