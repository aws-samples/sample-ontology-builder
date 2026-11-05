"""Every analysis run's record is kept whole in the artifact store, its item holding its
summary and where the record is (2026-10-26: a 69-table source's run, 1,495 definition
pairs, ended failed on "Item size has exceeded the maximum allowed size" though its
knowledge was published; then one path for every record, the user's decision)."""

from datetime import UTC, datetime, timedelta

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from adapters.persistence.analysis_store import DynamoAnalysisRepository
from application.analysis.analysis import Pipeline
from application.analysis.analysis_store import (
    AnalysisRun,
    RunReadFailed,
    TableResult,
    UnreadableRun,
)
from application.artifacts import InMemoryArtifactStore
from core.knowledge.definitions import PairRead

TABLE = "analysis-bodies"


@pytest.fixture
def table(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName=TABLE,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": key, "AttributeType": "S"} for key in ("PK", "SK")
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        yield boto3.resource("dynamodb").Table(TABLE)


def run(pairs=0, tables=0, **update):
    made = AnalysisRun(
        id="analysis-1",
        project_id="p",
        source_id="s",
        catalog_key="catalog.json",
        status="running",
        stage="publish",
        budget_bytes=10**12,
        table_count=69,
        started_at=datetime(2026, 10, 26, tzinfo=UTC),
        knowledge_version=1,
        knowledge_status="active",
        definition_pairs=[
            PairRead(
                metrics=(f"pagila.table_{i}.rows_with_a_long_name", f"pagila.other_{i}.rows"),
                bound_bytes=10**9,
                scanned_bytes=10**6,
                outcome="pair.unmeasurable",
                reason="pair.no_shared_day " + "x" * 200,
            )
            for i in range(pairs)
        ],
        tables=[
            TableResult(database="pagila", table=f"t{i}", status="profiled", scanned_bytes=1)
            for i in range(tables)
        ],
    )
    return made.model_copy(update=update)


def test_the_whole_record_was_over_the_item_size(table):
    """The record as the release before kept it on the item: refused by DynamoDB."""
    big = run(pairs=1495)
    assert len(big.model_dump_json().encode()) > 400_000
    with pytest.raises(ClientError) as refused:
        table.put_item(Item={"PK": "PROJECT#p", "SK": "ANALYSIS#x", "run": big.model_dump_json()})
    assert refused.value.response["Error"]["Code"] == "ValidationException"


def test_a_run_over_the_item_size_is_kept_whole_and_read_back_whole(table):
    bodies = InMemoryArtifactStore()
    runs = DynamoAnalysisRepository(TABLE, bodies)
    big = run(pairs=1495, tables=69)
    runs.put(big)
    read = runs.get("p", "analysis-1")
    assert read is not None and read.definition_pairs == big.definition_pairs
    assert read.tables == big.tables and read.knowledge_version == 1
    assert [r.definition_pairs for r in runs.list("p", "s")] == [big.definition_pairs]
    item = table.get_item(Key={"PK": "PROJECT#p", "SK": "ANALYSIS#analysis-1"})["Item"]
    assert len(item["run"].encode()) < 2_000
    assert item["body_key"].startswith("projects/p/sources/s/analyses/analysis-1/records/")
    # A release before the move reads the item's own record: its status, version, counts.
    inline = AnalysisRun.model_validate_json(item["run"])
    assert (inline.status, inline.knowledge_version, inline.definition_pairs) == (
        "running",
        1,
        [],
    )


def test_a_small_run_is_kept_the_same_way(table):
    bodies = InMemoryArtifactStore()
    runs = DynamoAnalysisRepository(TABLE, bodies)
    small = run(pairs=3, tables=2, status="succeeded")
    runs.put(small)
    item = table.get_item(Key={"PK": "PROJECT#p", "SK": "ANALYSIS#analysis-1"})["Item"]
    assert AnalysisRun.model_validate_json(bodies.get_json(item["body_key"])) == small
    summary = AnalysisRun.model_validate_json(item["run"])
    assert (summary.status, summary.knowledge_version, summary.tables) == ("succeeded", 1, [])
    got = runs.get("p", "analysis-1")
    assert (got.tables, got.definition_pairs) == (small.tables, small.definition_pairs)


def legacy(table, id, pairs=2):
    """An item written before records moved: no pointer, its record whole as `run`."""
    item = {
        "PK": "PROJECT#p",
        "SK": f"ANALYSIS#{id}",
        "source_id": "s",
        "run": run(pairs=pairs).model_copy(update={"id": id}).model_dump_json(),
    }
    table.put_item(Item=item)
    return item


def test_a_record_before_the_move_is_refused_until_the_migration_moves_it(table):
    from adapters.persistence.analysis_store import move_inline_records

    bodies = InMemoryArtifactStore()
    runs = DynamoAnalysisRepository(TABLE, bodies)
    legacy(table, "old-1")
    legacy(table, "old-2", pairs=4)
    runs.put(run(pairs=1))
    with pytest.raises(UnreadableRun, match="has no body_key"):
        runs.get("p", "old-1")
    dry = move_inline_records(TABLE, bodies, apply=False)
    assert (dry["inline"], dry["projects"], dry["applied"]) == (2, 1, False)
    assert "body_key" not in table.get_item(Key={"PK": "PROJECT#p", "SK": "ANALYSIS#old-1"})["Item"]
    applied = move_inline_records(TABLE, bodies, apply=True)
    assert (applied["moved"], applied["written_since"]) == (2, 0)
    assert len(runs.get("p", "old-2").definition_pairs) == 4
    item = table.get_item(Key={"PK": "PROJECT#p", "SK": "ANALYSIS#old-2"})["Item"]
    assert AnalysisRun.model_validate_json(item["run"]).definition_pairs == []
    assert move_inline_records(TABLE, bodies, apply=True)["inline"] == 0


def test_the_migration_never_undoes_a_run_written_since_its_scan(table):
    runs = DynamoAnalysisRepository(TABLE, InMemoryArtifactStore())
    read = legacy(table, "old-1")
    runs.put(run(pairs=7).model_copy(update={"id": "old-1", "status": "succeeded"}))
    assert runs.move_inline(read) is False
    got = runs.get("p", "old-1")
    assert (got.status, len(got.definition_pairs)) == ("succeeded", 7)


def test_a_record_rewritten_by_a_release_before_the_move_is_read_as_rewritten(table):
    """That release sets `run` alone, the pointer left behind: the item's newer record wins."""
    runs = DynamoAnalysisRepository(TABLE, InMemoryArtifactStore())
    runs.put(run(pairs=1495))
    table.update_item(
        Key={"PK": "PROJECT#p", "SK": "ANALYSIS#analysis-1"},
        UpdateExpression="SET #run = :run",
        ExpressionAttributeNames={"#run": "run"},
        ExpressionAttributeValues={":run": run(status="failed", error="x").model_dump_json()},
    )
    read = runs.get("p", "analysis-1")
    assert (read.status, read.definition_pairs) == ("failed", [])


def test_an_overdue_run_is_settled_with_its_whole_record(table):
    runs = DynamoAnalysisRepository(TABLE, InMemoryArtifactStore())
    big = run(pairs=1495)
    runs.put(big)
    read = runs.get("p", "analysis-1")
    settled = read.model_copy(update={"status": "failed", "error": "overdue"})
    assert runs.settle_overdue(read, settled)
    again = runs.get("p", "analysis-1")
    assert (again.status, len(again.definition_pairs)) == ("failed", 1495)


def pipeline(runs):
    unused = lambda *_: pytest.fail("no stage runs an unreadable run")  # noqa: E731
    return Pipeline(
        runs,
        None,  # type: ignore[arg-type]
        InMemoryArtifactStore(),
        profile_fn=unused,
        query_factory=unused,
        interpret_fn=unused,
    )


def test_a_record_no_stage_can_read_ends_failed_with_its_cause(table):
    """2026-10-27: a run an operator's older tree wrote without body_key failed its every
    stage, the failure task too, and read "queued" two hours until its deadline, with no
    cause. The failure task writes it failed from the item's summary, the stage's error
    said, its source let go; the record is not read as it was (no legacy reader)."""
    runs = DynamoAnalysisRepository(TABLE, InMemoryArtifactStore())
    legacy(table, "old-1")
    table.put_item(
        Item={"PK": "PROJECT#p", "SK": "RUNLOCK#s", "run_id": "old-1", "until": "9999-01-01"}
    )
    with pytest.raises(UnreadableRun) as unreadable:
        pipeline(runs).prepare({"project_id": "p", "run_id": "old-1"})
    stage_error = {"Error": "UnreadableRun", "Cause": str(unreadable.value)}
    said = pipeline(runs).fail({"project_id": "p", "run_id": "old-1", "error": stage_error})
    assert said["status"] == "failed" and "has no body_key" in said["error"]
    got = runs.get("p", "old-1")
    assert got.status == "failed" and got.finished_at is not None
    assert got.error.startswith("UnreadableRun: analysis run old-1 cannot be read")
    assert [r.status for r in runs.list("p", "s")] == ["failed"]
    assert "Item" not in table.get_item(Key={"PK": "PROJECT#p", "SK": "RUNLOCK#s"})


def test_a_record_whose_body_is_gone_ends_failed_with_why_it_cannot_be_read(table):
    bodies = InMemoryArtifactStore()
    runs = DynamoAnalysisRepository(TABLE, bodies)
    runs.put(run(pairs=2))
    item = table.get_item(Key={"PK": "PROJECT#p", "SK": "ANALYSIS#analysis-1"})["Item"]
    bodies.delete(item["body_key"])
    with pytest.raises(UnreadableRun, match="ArtifactNotFound"):
        runs.get("p", "analysis-1")
    # No stage error given: why it cannot be read is the cause.
    said = pipeline(runs).fail({"project_id": "p", "run_id": "analysis-1"})
    assert said["status"] == "failed"
    got = runs.get("p", "analysis-1")
    assert (got.status, got.knowledge_version) == ("failed", 1)
    assert "cannot be read" in got.error and item["body_key"] in got.error


def test_an_unreadable_run_written_since_it_was_read_is_not_undone(table):
    runs = DynamoAnalysisRepository(TABLE, InMemoryArtifactStore())
    legacy(table, "old-1")
    real_get = runs._table.get_item

    def read_then_written(**kwargs):
        read = real_get(**kwargs)
        runs.put(run().model_copy(update={"id": "old-1", "status": "succeeded"}))
        return read

    runs._table.get_item = read_then_written  # type: ignore[method-assign]
    assert runs.fail_unreadable("p", "old-1", "x") is False
    runs._table.get_item = real_get  # type: ignore[method-assign]
    assert runs.get("p", "old-1").status == "succeeded"
    assert runs.fail_unreadable("p", "missing", "x") is False


class FailingOnce(InMemoryArtifactStore):
    """A store whose next read of `key` fails on the way with `error`, once."""

    key: str | None = None
    error: BaseException | None = None

    def get_json(self, key):
        if key == self.key and self.error is not None:
            error, self.error = self.error, None
            raise error
        return super().get_json(key)


def throttled():
    return ClientError({"Error": {"Code": "SlowDown", "Message": "slow down"}}, "GetObject")


@pytest.mark.parametrize("error", [TimeoutError("read timed out"), throttled()])
def test_a_read_failing_on_the_way_is_asked_again_not_a_succeeded_run_failed(table, error):
    """Review f8e882776 No 3: a late failure task whose one read of a succeeded run's
    record timed out wrote it failed from its summary, its tables' record lost from view."""
    bodies = FailingOnce()
    runs = DynamoAnalysisRepository(TABLE, bodies)
    runs.put(run(pairs=2, tables=2, status="succeeded", stage="done", knowledge_version=9))
    item = table.get_item(Key={"PK": "PROJECT#p", "SK": "ANALYSIS#analysis-1"})["Item"]
    bodies.key, bodies.error = item["body_key"], error
    with pytest.raises(RunReadFailed, match=type(error).__name__):
        pipeline(runs).fail({"project_id": "p", "run_id": "analysis-1"})
    after = table.get_item(Key={"PK": "PROJECT#p", "SK": "ANALYSIS#analysis-1"})["Item"]
    assert after["body_key"] == item["body_key"]
    got = runs.get("p", "analysis-1")
    assert (got.status, got.knowledge_version, len(got.tables)) == ("succeeded", 9, 2)
    # Asked again (the state machine's retry), the read succeeds: the run stays succeeded.
    assert pipeline(runs).fail({"project_id": "p", "run_id": "analysis-1"}) == {
        "status": "succeeded"
    }
    assert len(runs.get("p", "analysis-1").tables) == 2


def test_a_record_gone_by_its_store_s_own_word_is_unreadable(table):
    bodies = FailingOnce()
    runs = DynamoAnalysisRepository(TABLE, bodies)
    runs.put(run())
    item = table.get_item(Key={"PK": "PROJECT#p", "SK": "ANALYSIS#analysis-1"})["Item"]
    bodies.key = item["body_key"]
    bodies.error = ClientError({"Error": {"Code": "NoSuchKey", "Message": "gone"}}, "GetObject")
    with pytest.raises(UnreadableRun, match="ClientError"):
        runs.get("p", "analysis-1")


def test_an_ended_run_whose_record_is_gone_is_not_ended_again(table):
    """Unreadable for good, a run already ended keeps its summary as it ended: only a run
    still running is written failed from it."""
    bodies = InMemoryArtifactStore()
    runs = DynamoAnalysisRepository(TABLE, bodies)
    runs.put(run(tables=2, status="succeeded", stage="done", knowledge_version=9))
    item = table.get_item(Key={"PK": "PROJECT#p", "SK": "ANALYSIS#analysis-1"})["Item"]
    bodies.delete(item["body_key"])
    said = pipeline(runs).fail({"project_id": "p", "run_id": "analysis-1"})
    assert said["status"] == "unchanged"
    after = table.get_item(Key={"PK": "PROJECT#p", "SK": "ANALYSIS#analysis-1"})["Item"]
    assert after["run"] == item["run"] and after["body_key"] == item["body_key"]
    assert AnalysisRun.model_validate_json(after["run"]).status == "succeeded"


def test_latest_runs_select_by_time_before_loading_complete_bodies(table, monkeypatch):
    bodies = InMemoryArtifactStore()
    runs = DynamoAnalysisRepository(TABLE, bodies)
    now = datetime.now(UTC)
    for id, started, source in (
        ("z-old", now - timedelta(days=1), "s"),
        ("a-new", now, "s"),
        ("z-new", now, "s"),
        ("other", now + timedelta(days=1), "other-source"),
    ):
        runs.put(run(pairs=3, tables=2, id=id, started_at=started, source_id=source))
    runs.add_scanned("p", "z-new", 37, "semantics")
    runs.add_progress("p", "z-new", "profiled", "pagila.t0")
    fetched = []
    original_read = bodies.get_json

    def read_body(key):
        fetched.append(key)
        return original_read(key)

    monkeypatch.setattr(bodies, "get_json", read_body)
    # Exercise multiple Dynamo pages, including a filtered-out other-source page.
    query = runs._table.query
    monkeypatch.setattr(runs._table, "query", lambda **args: query(**{**args, "Limit": 1}))
    latest = runs.list("p", "s", limit=2)
    assert [item.id for item in latest] == ["z-new", "a-new"]
    assert len(fetched) == 2
    assert all(len(item.definition_pairs) == 3 and len(item.tables) == 2 for item in latest)
    assert latest[0].scanned_bytes == 37
    assert latest[0].scanned_by_stage == {"profile": 0, "link": 0, "publish": 0, "semantics": 37}
    assert latest[0].profiled_done == 1 and latest[0].profiled_tables == ["pagila.t0"]
    fetched.clear()
    assert len(runs.list("p", "s")) == len(fetched) == 3


def test_latest_read_keeps_missing_body_failure_for_selected_record(table):
    bodies = InMemoryArtifactStore()
    runs = DynamoAnalysisRepository(TABLE, bodies)
    runs.put(run(tables=2))
    item = table.get_item(Key={"PK": "PROJECT#p", "SK": "ANALYSIS#analysis-1"})["Item"]
    bodies.delete(item["body_key"])
    with pytest.raises(UnreadableRun):
        runs.list("p", "s", limit=1)
