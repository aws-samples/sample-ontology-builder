"""Every analysis run's record is kept whole in the artifact store, its item holding its
summary and where the record is (2026-10-26: a 69-table source's run, 1,495 definition
pairs, ended failed on "Item size has exceeded the maximum allowed size" though its
knowledge was published; then one path for every record, the user's decision)."""

from datetime import UTC, datetime

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from adapters.persistence.analysis_store import DynamoAnalysisRepository
from application.analysis.analysis_store import AnalysisRun, TableResult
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
    with pytest.raises(ValueError, match="has no body_key"):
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
