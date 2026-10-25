"""A per-table stage's progress counts each table once: a table the state machine asks
again (a Lambda retried, a Map item run twice) is not a table more done."""

from datetime import UTC, datetime

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.analysis_store import DynamoAnalysisRepository
from application.analysis.analysis_store import AnalysisRun, InMemoryAnalysisRepository
from application.artifacts import InMemoryArtifactStore

TABLE = "knoria-test"


@pytest.fixture(params=["memory", "dynamo"])
def runs(request, monkeypatch):
    if request.param == "memory":
        yield InMemoryAnalysisRepository()
        return
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    for name in ("AWS_PROFILE", "AWS_REGION"):
        monkeypatch.delenv(name, raising=False)
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName=TABLE,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        yield DynamoAnalysisRepository(TABLE, InMemoryArtifactStore())


def test_a_table_done_twice_is_counted_once(runs):
    runs.put(
        AnalysisRun(
            id="analysis-1",
            project_id="p",
            source_id="s",
            catalog_key="k",
            status="running",
            stage="profile",
            budget_bytes=1,
            table_count=2,
            started_at=datetime.now(UTC),
        )
    )

    for table in ("dw.sales", "dw.sales", "dw.users"):
        runs.add_progress("p", "analysis-1", "profiled", table)
    runs.add_progress("p", "analysis-1", "interpreted", "dw.sales")

    run = runs.get("p", "analysis-1")
    assert (run.profiled_done, run.interpreted_done) == (2, 1)
    assert run.profiled_tables == ["dw.sales", "dw.users"]
    assert run.interpreted_tables == ["dw.sales"]

    # A stage transition must not overwrite worker progress with an earlier snapshot.
    runs.put(
        run.model_copy(
            update={
                "stage": "interpret",
                "profiled_tables": None,
                "interpreted_tables": None,
            }
        )
    )
    [listed] = runs.list("p", "s")
    assert listed.profiled_tables == ["dw.sales", "dw.users"]
    assert listed.interpreted_tables == ["dw.sales"]


CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}


@pytest.mark.parametrize("stage", ["profile", "interpret"])
def test_a_table_whose_stage_crashed_is_failed_alone_and_the_run_goes_on(
    app, client, as_user, stage, monkeypatch
):
    """As the state machine's Map catches an item (a Lambda timed out, out of memory):
    that table is failed with the error, the others are analysed and published; a first
    version, with nothing to keep of that table, waits as a candidate, said on the run."""
    pipeline = app.state.analysis_starter._pipeline
    crashed = "profile_fn" if stage == "profile" else "interpret_fn"
    kept = getattr(pipeline, crashed)

    def crashes(*args, **kwargs):
        # profile_fn(source, table, meter); interpret_fn(table, profile, ...)
        table = args[1] if stage == "profile" else args[0]
        if table.name == "user_mst":
            raise TimeoutError("Task timed out after 900.00 seconds")
        return kept(*args, **kwargs)

    monkeypatch.setattr(pipeline, crashed, crashes)
    alice = as_user("alice")
    project = client.post("/projects", json={"name": "p"}, headers=alice).json()["id"]
    source = client.post(
        f"/projects/{project}/sources", json={"name": "DW", "config": CONFIG}, headers=alice
    ).json()

    [run] = app.state.analyses.list(project, source["id"])
    assert run.status == "succeeded"
    if stage == "profile":
        failed = {t.table: t for t in run.tables if t.status == "failed"}
        assert set(failed) == {"user_mst"} and "timed out" in failed["user_mst"].error
    assert run.held_candidate.startswith("analysis.first_version_incomplete")
    assert app.state.knowledge.active(project) is None
    [version] = app.state.knowledge.list(project)
    assert (version.version, version.status) == (run.knowledge_version, "candidate")


@pytest.mark.parametrize("stage", ["profile", "interpret"])
def test_a_table_that_failed_a_reanalysis_keeps_its_published_knowledge(
    app, client, as_user, stage, monkeypatch, scoped
):
    from application.analysis.analysis import start_run
    from application.knowledge.knowledge_store import load_snapshot
    from core.analysis.interpret import TableInterpretation

    pipeline = app.state.analysis_starter._pipeline
    interpret_fn = pipeline.interpret_fn

    def explained(table, *rest, **kwargs):
        # The first analysis says what the table is: what a bare table would lose.
        result = interpret_fn(table, *rest, **kwargs)
        if table.name != "user_mst" or not first:
            return result
        meaning = TableInterpretation(
            label="사용자 마스터",
            description="사용자 한 명에 한 행",
            role="dimension",
            grain="사용자",
            grain_columns=[],
            concepts=[],
            columns=[],
        )
        return result.model_copy(update={"status": "interpreted", "interpretation": meaning})

    first = [True]
    monkeypatch.setattr(pipeline, "interpret_fn", explained)
    alice = as_user("alice")
    project = client.post("/projects", json={"name": "p"}, headers=alice).json()["id"]
    client.post(
        f"/projects/{project}/sources", json={"name": "DW", "config": CONFIG}, headers=alice
    )
    before = load_snapshot(app.state.artifacts, app.state.knowledge.active(project))
    kept_table = before.table(scoped(project, "game_dw.user_mst"))
    assert kept_table.label == "사용자 마스터"
    first.clear()  # analysed again, the model says nothing of it
    kept_metrics = [m for m in before.metrics if m.table == kept_table.id]
    kept_joins = [j for j in before.joins if kept_table.id in (j.child_table, j.parent_table)]

    crashed = "profile_fn" if stage == "profile" else "interpret_fn"
    kept = getattr(pipeline, crashed)

    def crashes(*args, **kwargs):
        table = args[1] if stage == "profile" else args[0]
        if table.name == "user_mst":
            raise TimeoutError("Task timed out after 900.00 seconds")
        return kept(*args, **kwargs)

    monkeypatch.setattr(pipeline, crashed, crashes)
    [source] = app.state.sources.list(project)
    run = start_run(
        app.state.analyses, app.state.analysis_starter, source, app.state.analysis_budget_bytes
    )

    finished = app.state.analyses.get(project, run.id)
    assert finished.status == "succeeded"
    assert list(finished.failed_tables) == ["game_dw.user_mst"]
    assert "timed out" in finished.failed_tables["game_dw.user_mst"]
    after = load_snapshot(app.state.artifacts, app.state.knowledge.active(project))
    assert after.table(kept_table.id) == kept_table  # its label, description, columns
    assert [m.id for m in after.metrics if m.table == kept_table.id] == [m.id for m in kept_metrics]
    assert [j.id for j in after.joins if kept_table.id in (j.child_table, j.parent_table)] == [
        j.id for j in kept_joins
    ]


def test_progress_endpoint_reports_real_phases_and_authoritative_publication(
    app, client, as_user, profiler
):
    from application.projects.access import Role
    from core.query.firewall import DataScope

    alice = as_user("alice")
    project = client.post("/projects", json={"name": "p"}, headers=alice).json()["id"]
    profiler.fail.add("user_mst")
    source = client.post(
        f"/projects/{project}/sources", json={"name": "DW", "config": CONFIG}, headers=alice
    ).json()
    [run] = app.state.analyses.list(project, source["id"])
    url = f"/projects/{project}/sources/{source['id']}/analyses/{run.id}/progress"
    response = client.get(url, headers=alice)
    assert response.status_code == 200
    shown = response.json()
    assert shown["status"] == "succeeded" and shown["publication"] == "candidate"
    assert shown["observed"] and shown["failed_tables"] == 1
    assert shown["graph"] == "none"
    steps = {step["phase"]: step for step in shown["steps"]}
    assert steps["profile"]["completed"] == 1
    assert steps["profile"]["failed"] == 1
    assert steps["verify_metrics"]["completed"] > 0
    assert steps["verify_metrics"]["total"] is None
    assert steps["publish"]["state"] == "completed"
    assert "SELECT" not in response.text and "s3://" not in response.text
    assert client.get(url, headers=as_user("bob")).status_code == 404
    app.state.projects.add_member(project, "bob", Role.VIEWER)
    app.state.projects.set_scope(project, "bob", DataScope(tables=frozenset({"game_dw.sales_txn"})))
    assert client.get(url, headers=as_user("bob")).status_code == 403
    assert client.get(url.replace(source["id"], "other"), headers=alice).status_code == 404


def test_legacy_run_has_no_invented_detailed_progress(app, client, as_user):
    alice = as_user("alice")
    project = client.post("/projects", json={"name": "p"}, headers=alice).json()["id"]
    app.state.analyses.put(
        AnalysisRun(
            id="old",
            project_id=project,
            source_id="s",
            catalog_key="k",
            status="running",
            stage="publish",
            budget_bytes=1,
            table_count=2,
            started_at=datetime.now(UTC),
        )
    )
    shown = client.get(f"/projects/{project}/sources/s/analyses/old/progress", headers=alice).json()
    assert shown["observed"] is False and shown["steps"] == []
    assert shown["publication"] == "none"
