"""A per-table stage's progress counts each table once: a table the state machine asks
again (a Lambda retried, a Map item run twice) is not a table more done."""

from datetime import UTC, datetime

import boto3
import pytest
from moto import mock_aws

from knoria_api.analysis_store import (
    AnalysisRun,
    DynamoAnalysisRepository,
    InMemoryAnalysisRepository,
)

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
        yield DynamoAnalysisRepository(TABLE)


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
    that table is failed with the error, the others are analysed and published."""
    pipeline = app.state.analysis_starter._pipeline
    crashed = "profile_fn" if stage == "profile" else "interpret_fn"
    kept = getattr(pipeline, crashed)

    def crashes(*args):
        # profile_fn(source, table, meter); interpret_fn(table, profile, ...)
        table = args[1] if stage == "profile" else args[0]
        if table.name == "user_mst":
            raise TimeoutError("Task timed out after 900.00 seconds")
        return kept(*args)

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
    assert app.state.knowledge.active(project) is not None
