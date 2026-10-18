from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from application.artifacts import InMemoryArtifactStore
from application.projects.source_store import CaptureSummary, Source, WarehouseCopyConfig
from application.questions.calculation_reuse import CalculationReuse, deterministic, reusing
from application.questions.scoped_sql import ScopedSql
from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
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


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT COUNT(*) AS n FROM kcopy_fixture.events TABLESAMPLE BERNOULLI (10)",
        "SELECT COUNT(*) AS n FROM kcopy_fixture.events TABLESAMPLE SYSTEM (10)",
        "WITH sample AS (SELECT * FROM kcopy_fixture.events TABLESAMPLE BERNOULLI (10)) "
        "SELECT COUNT(*) AS n FROM sample",
        "SELECT COUNT(*) AS n FROM (SELECT * FROM kcopy_fixture.events TABLESAMPLE SYSTEM (10)) s",
    ],
)
def test_sample_queries_execute_again_through_the_real_firewall_and_reuse_boundary(sql):
    data, store, calls = source(), InMemoryArtifactStore(), []
    known = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="kcopy_fixture.events",
                source_id=data.id,
                database="kcopy_fixture",
                name="events",
                columns=[ColumnKnowledge(name="id", type="bigint")],
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    runner = ScopedSql()
    runner.sources = SimpleNamespace(get=lambda *_: data)
    runner.scoped_query = None
    runner.artifacts = store
    runner._places = {}

    def execute(statement):
        calls.append(statement)
        return QueryResult(["n"], [[str(len(calls))]], 10, types=("bigint",))

    runner.query_factory = lambda *a, **kw: execute
    memo = CalculationReuse(store, "p", "alice", "root", "scope", "v1", lambda: True)
    assert not deterministic(sql)
    with reusing(memo):
        run = runner.sql_runner("p", known)
        first, second = run("kcopy_fixture.events", sql), run("kcopy_fixture.events", sql)
        assert first.rows == [["1"]] and second.rows == [["2"]]
        assert second.scanned_bytes == 10 and len(calls) == 2
        assert store._items == {}
        # Ordinary fixed-data counts still reuse their completed result.
        plain = "SELECT COUNT(*) AS n FROM kcopy_fixture.events"
        assert deterministic(plain)
        first, second = run("kcopy_fixture.events", plain), run("kcopy_fixture.events", plain)
        assert first.rows == second.rows and second.scanned_bytes == 0
        assert len(calls) == 3


def test_sampling_text_in_a_literal_is_not_a_sampling_operation():
    assert deterministic("SELECT 'TABLESAMPLE BERNOULLI(10)' AS label")
