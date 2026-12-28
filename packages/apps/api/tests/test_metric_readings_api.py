"""A re-analysis's readings are kept beside the knowledge: a version only for a change."""

import pytest

from application.knowledge.metric_readings import MetricReadings, epoch
from application.knowledge.review_lifecycle import JOBS
from packages.apps.api.tests.conftest import fake_interpret
from packages.apps.api.tests.test_knowledge import active, connect


@pytest.fixture
def project_id(client, as_user):
    return client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]


def distinct_users(table, profile, relationships, neighbours, *, language="ko", held=()):
    """Reads each table's count as a count of its distinct guids: another definition."""
    result = fake_interpret(table, profile, relationships, neighbours, language=language)
    [metric] = result.interpretation.metrics
    result.interpretation.metrics = [
        metric.model_copy(update={"aggregation": "count_distinct", "target_column": "guid"})
    ]
    return result


def versions(client, project_id, as_user):
    listed = client.get(f"/projects/{project_id}/knowledge/versions", headers=as_user("alice"))
    return [(v["version"], v["status"]) for v in listed.json()["versions"]]


def test_another_definition_read_once_makes_no_version_and_read_twice_is_proposed(
    app, client, project_id, as_user, monkeypatch
):
    source = connect(client, project_id, as_user)
    readings = MetricReadings(app.state.expansion_records)
    first = readings.of_source(project_id, source["id"])
    assert first.head["state"] == "recorded"
    assert {r[0].proposal_key for r in first.rows.values()} == {""}
    monkeypatch.setattr(app.state.analysis_starter._pipeline, "interpret_fn", distinct_users)

    def analyse():
        client.post(
            f"/projects/{project_id}/sources/{source['id']}/analyses", headers=as_user("alice")
        )
        return app.state.analyses.list(project_id, source["id"], limit=1)[0].id

    run = analyse()
    # Read once: the knowledge as it was, no version; the reading kept against v1.
    assert versions(client, project_id, as_user) == [(1, "published")]
    kept = readings.of_source(project_id, source["id"])
    assert kept.read_by(run, 1) == set(kept.rows)
    assert all(r[0].proposal_key and r[0].confirmations == [run] for r in kept.rows.values())
    # The review lifecycle reconciled v1 again over the readings now written.
    job = app.state.expansion_records.get(project_id, JOBS + f"{1:012d}")
    assert job.data["readings_epoch"] == epoch(app.state.expansion_records, project_id) == 2

    again = analyse()
    # Read twice: the proposal is the change, made automatically (a proposal is evidence).
    assert versions(client, project_id, as_user) == [(2, "published"), (1, "published")]
    metrics = active(client, project_id, as_user).json()["data"]["snapshot"]["metrics"]
    assert {m["proposed_by"] for m in metrics} == {again}
    assert {m["proposed"]["aggregation"] for m in metrics} == {"count_distinct"}
    assert all(
        r[0].confirmations == [run, again]
        for r in readings.of_source(project_id, source["id"]).rows.values()
    )


def test_a_run_whose_readings_were_left_unwritten_breaks_the_sequence_it_was_in(
    app, client, project_id, as_user, monkeypatch, caplog
):
    from core.analysis.interpret import Filter

    source = connect(client, project_id, as_user)
    pipeline = app.state.analysis_starter._pipeline
    record = MetricReadings.record
    lost = False

    def recording(self, artifacts, key, remaining_s=lambda: float("inf")):
        # Left in every round: the last defers it, the run still succeeds.
        return 1 if lost else record(self, artifacts, key, remaining_s)

    def known_users(table, profile, relationships, neighbours, *, language="ko", held=()):
        result = fake_interpret(table, profile, relationships, neighbours, language=language)
        [metric] = result.interpretation.metrics
        known = [Filter(column="guid", op="is not null", value="")]
        result.interpretation.metrics = [metric.model_copy(update={"filters": known})]
        return result

    monkeypatch.setattr(MetricReadings, "record", recording)

    def analyse(interpret):
        monkeypatch.setattr(pipeline, "interpret_fn", interpret)
        client.post(
            f"/projects/{project_id}/sources/{source['id']}/analyses", headers=as_user("alice")
        )
        return app.state.analyses.list(project_id, source["id"], limit=1)[0]

    analyse(distinct_users)
    # Another definition read between two readings of the first, its readings lost.
    lost = True
    unwritten = analyse(known_users)
    assert unwritten.status == "succeeded" and "publish.deferred" in caplog.text
    head = MetricReadings(app.state.expansion_records).of_source(project_id, source["id"]).head
    assert (head["run"], head["state"]) == (unwritten.id, "recording")
    lost = False
    # The reading kept before the lost one is not the one before this: no proposal yet.
    analyse(distinct_users)
    assert versions(client, project_id, as_user) == [(1, "published")]
    analyse(distinct_users)
    assert versions(client, project_id, as_user) == [(2, "published"), (1, "published")]
