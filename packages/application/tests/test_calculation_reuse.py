from dataclasses import replace
from datetime import UTC, datetime

import pytest

from application.artifacts import InMemoryArtifactStore
from application.projects.source_store import CaptureSummary, Source, WarehouseCopyConfig
from application.questions.calculation_reuse import CalculationReuse, deterministic
from core.analysis.athena import QueryResult
from core.query.firewall import Refused
from core.sources.athena_glue import AthenaGlueConfig


def source():
    return Source(
        id="s",
        project_id="p",
        name="fixture",
        kind="warehouse_copy",
        status="ready",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        config=WarehouseCopyConfig(import_id="immutable-1", glue_database="kcopy_fixture"),
        capture=CaptureSummary(captured_at=datetime.now(UTC), table_count=1, catalog_key="catalog"),
    )


def test_reconnect_reuses_exact_completed_result_but_never_other_contexts():
    store, data, calls = InMemoryArtifactStore(), source(), []
    first = CalculationReuse(store, "p", "alice", "root", "scope-1", "v1", lambda: True)

    def execute():
        calls.append(1)
        return QueryResult(["n"], [["3"]], 100, types=("bigint",))

    assert first.run(["sql", "EU", "customer-id"], lambda: data, execute).scanned_bytes == 100
    # A new process can read the same immutable receipt without charging SQL twice.
    again = replace(first)
    assert again.run(["sql", "EU", "customer-id"], lambda: data, execute).scanned_bytes == 0
    assert len(calls) == 1
    for other in (
        replace(first, user="bob"),
        replace(first, project="other"),
        replace(first, logical_task="another"),
        replace(first, scope_hash="narrow"),
        replace(first, knowledge_hash="v2"),
    ):
        other.run(["sql", "EU", "customer-id"], lambda: data, execute)
    first.run(["sql", "US", "customer-id"], lambda: data, execute)
    first.run(["sql", "EU", "customer-name"], lambda: data, execute)
    data.config.import_id = "immutable-2"
    first.run(["sql", "EU", "customer-id"], lambda: data, execute)
    assert len(calls) == 9


def test_revocation_corruption_and_unfinished_results_cannot_be_reused():
    store, data, calls = InMemoryArtifactStore(), source(), []
    memo = CalculationReuse(store, "p", "alice", "root", "scope", "v1", lambda: True)

    def execute():
        calls.append(1)
        return QueryResult(["n"], [["1"]], 10)

    memo.run("sql", lambda: data, execute)
    denied = replace(memo, authorized=lambda: False)
    with pytest.raises(Refused):
        denied.run("sql", lambda: data, execute)
    assert len(calls) == 1
    key = next(iter(store._items))
    store._items[key] = store._items[key].replace('"1"', '"999"')
    assert memo.run("sql", lambda: data, execute).rows == [["1"]]
    assert len(calls) == 2
    memo.run("partial", lambda: data, lambda: QueryResult(["n"], [["2"]], 10, truncated=True))
    assert all("partial" not in body for body in store._items.values())


def test_live_glue_and_clock_dependent_sql_are_not_immutable_data():
    data = source()
    data.kind = "athena_glue"
    data.config = AthenaGlueConfig(
        region="us-east-1",
        role_arn="arn:aws:iam::123456789012:role/Reader",
        databases=["db"],
        output_location="s3://fixture/results/",
    )
    memo = CalculationReuse(InMemoryArtifactStore(), "p", "a", "r", "s", "v", lambda: True)
    calls = []

    def execute():
        calls.append(1)
        return QueryResult(["n"], [["1"]], 10)

    for _ in range(2):
        memo.run("sql", lambda: data, execute)
    assert len(calls) == 2
    assert deterministic("SELECT COUNT(*) FROM db.events")
    assert not deterministic("SELECT CURRENT_TIMESTAMP")
    assert not deterministic("SELECT random()")
    assert not deterministic("SELECT unknown_udf(id) FROM db.events")
