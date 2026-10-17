"""Measurement must count exactly the rows the executable equality joins."""

from collections import Counter
from datetime import UTC, datetime
from types import SimpleNamespace

import duckdb
import pytest
import sqlglot
from hypothesis import given, settings
from hypothesis import strategies as st

from core.analysis.link_relationships import (
    Measurement,
    Pair,
    Relationship,
    batch_fanout_sql,
    batch_measurements,
    fanout_sql,
    judge,
)
from core.query.join_contract import JoinVerification, signature

value = st.sampled_from([None, "", "_", "-", "0", "01", "1", "NULL", "NA", " A ", "a\x1fb", "a"])
rows = st.lists(st.tuples(value, value), min_size=0, max_size=14)


@settings(max_examples=35, deadline=None, derandomize=True)
@given(child=rows, parent=rows)
def test_composite_measurement_matches_real_sql_with_unknown_and_null_values(child, parent):
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA s")
        db.execute("CREATE TABLE s.c (a VARCHAR, b VARCHAR)")
        db.execute("CREATE TABLE s.p (x VARCHAR, y VARCHAR)")
        if child:
            db.executemany("INSERT INTO s.c VALUES (?, ?)", child)
        if parent:
            db.executemany("INSERT INTO s.p VALUES (?, ?)", parent)
        rel = Relationship(
            child_table="s.c",
            parent_table="s.p",
            pairs=[Pair(child="a", parent="x"), Pair(child="b", parent="y")],
            evidence=[],
        )
        sql = fanout_sql(rel, "", "", {"s.p": {"x": frozenset({"_", "NA", ""})}})
        result = list(
            db.execute(sqlglot.transpile(sql, read="trino", write="duckdb")[0]).fetchone()
        )
        inner = db.execute(
            "SELECT count(*) FROM s.c c JOIN s.p p ON c.a=p.x AND c.b=p.y"
        ).fetchone()[0]
        left = db.execute(
            "SELECT count(*) FROM s.c c LEFT JOIN s.p p ON c.a=p.x AND c.b=p.y"
        ).fetchone()[0]
        assert result[4] == inner
        counts = Counter(row for row in parent if None not in row)
        assert result[8] == max(counts.values(), default=0)
        measurement = Measurement(
            **dict(zip(list(Measurement.model_fields)[:10], result, strict=True))
        )
        judge(rel, measurement)
        if rel.status == "join":
            assert left == len(child)
        batch_sql = batch_fanout_sql([rel, rel], {})
        batch = db.execute(sqlglot.transpile(batch_sql, read="trino", write="duckdb")[0]).fetchall()
        assert batch_measurements(batch, 2) == [result, result]


def test_composite_keys_do_not_collide_on_delimiters():
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA s")
        db.execute("CREATE TABLE s.c (a VARCHAR, b VARCHAR)")
        db.execute("CREATE TABLE s.p (x VARCHAR, y VARCHAR)")
        db.executemany("INSERT INTO s.c VALUES (?, ?)", [("a\x1fb", "c"), ("a", "b\x1fc")])
        db.executemany("INSERT INTO s.p VALUES (?, ?)", [("a\x1fb", "c"), ("a", "b\x1fc")])
        rel = Relationship(
            child_table="s.c",
            parent_table="s.p",
            pairs=[Pair(child="a", parent="x"), Pair(child="b", parent="y")],
            evidence=[],
        )
        result = db.execute(
            sqlglot.transpile(fanout_sql(rel, "", ""), read="trino", write="duckdb")[0]
        ).fetchone()
        assert (result[4], result[8], result[9]) == (2, 1, 0)


def test_verified_conditions_and_partition_are_bound_and_old_readers_refuse_them(monkeypatch):
    from test_query_semantics import SHOP, compiled

    from application.knowledge import knowledge_store
    from core.knowledge.model import STORED, KnowledgeSnapshot
    from core.query.plan import PlanRefusal
    from core.query.spec import Dimension, Measure, QuerySpec

    known = SHOP.model_copy(deep=True)
    join = known.joins[0]
    join.verification = JoinVerification(
        project_id=known.project_id,
        source_id=known.table(join.parent_table).source_id,
        signature=signature(join.pairs, join.parent_conditions),
        measured_at=datetime.now(UTC),
        parent_partition=known.table(join.parent_table).latest_partition,
    )
    known = KnowledgeSnapshot.model_validate(known.model_dump(), context=STORED)
    assert known.schema_version == 4
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.revenue", label="Revenue")],
        dimensions=[Dimension(table="meta.country", column="continent_nm", label="Continent")],
    )
    assert compiled(known, spec).sql == compiled(SHOP, spec).sql
    another_project = known.model_copy(update={"project_id": "another-project"})
    with pytest.raises(PlanRefusal) as error:
        compiled(another_project, spec)
    assert error.value.code == "join.unverified_scope"
    changed = known.model_copy(deep=True)
    changed.joins[0].parent_conditions.append(("continent_nm", "Asia"))
    with pytest.raises(PlanRefusal) as error:
        compiled(changed, spec)
    assert error.value.code == "join.unverified_scope"
    changed = known.model_copy(deep=True)
    changed.table(join.parent_table).latest_partition = {"day": "2026-10-17"}
    with pytest.raises(PlanRefusal) as error:
        compiled(changed, spec)
    assert error.value.code == "join.unverified_scope"
    monkeypatch.setattr(knowledge_store, "SNAPSHOT_SCHEMA", 3)
    with pytest.raises(knowledge_store.NewerKnowledge):
        knowledge_store.load_snapshot(
            SimpleNamespace(get_json=lambda _: known.model_dump_json()),
            SimpleNamespace(snapshot_key="snapshot", schema_version=4),
        )


def test_iri_uniqueness_uses_its_own_null_normalization_without_delimiter_collisions():
    from core.analysis.athena import QueryResult
    from core.knowledge.model import ColumnKnowledge, TableKnowledge
    from core.knowledge.verify import _unique

    table = TableKnowledge(
        id="s.p",
        source_id="s",
        database="s",
        name="p",
        columns=[ColumnKnowledge(name=name, type="string") for name in ["a", "b"]],
    )
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA s")
        db.execute("CREATE TABLE s.p (a VARCHAR, b VARCHAR)")

        def query(sql):
            row = db.execute(sqlglot.transpile(sql, read="trino", write="duckdb")[0]).fetchone()
            return QueryResult([], [[str(value) for value in row]], 0)

        db.executemany("INSERT INTO s.p VALUES (?, ?)", [("a", None), ("a", "")])
        assert not _unique(table, ["a", "b"], query)
        db.execute("DELETE FROM s.p")
        db.executemany("INSERT INTO s.p VALUES (?, ?)", [("a\x1fb", "c"), ("a", "b\x1fc")])
        assert _unique(table, ["a", "b"], query)


def test_lossy_key_coercion_cannot_certify_a_relationship():
    from core.analysis.athena import QueryResult
    from core.analysis.link import discover
    from core.analysis.profile import ColumnProfile, TableProfile, ValueCount

    profiles = [
        TableProfile(
            database="s",
            table=name,
            status="profiled",
            sample_rows=2,
            partition_rows=2,
            columns=[
                ColumnProfile(
                    name="k",
                    type=kind,
                    non_null=2,
                    distinct=2,
                    values_complete=True,
                    values=[ValueCount(value=str(v), count=1) for v in values],
                )
            ],
        )
        for name, kind, values in [
            ("c", "double", [9007199254740992, 9007199254740994]),
            ("p", "bigint", [9007199254740992, 9007199254740993]),
        ]
    ]
    proposed = Relationship(
        child_table="s.c", parent_table="s.p", pairs=[Pair(child="k", parent="k")], evidence=[]
    )
    asked = []

    def read(sql):
        asked.append(sql)
        return QueryResult([], [], 0)

    result = discover(profiles, {}, read, provided=[proposed])
    held = next(
        r for r in result.relationships if r.child_table == "s.c" and r.parent_table == "s.p"
    )
    assert held.status == "failed" and held.verification is None
    assert not any("FULL OUTER JOIN" in sql for sql in asked)


def test_scoped_readers_keep_verified_hidden_rule_chains_without_exposing_their_tables():
    from test_plan_resolve import SHOP, amount
    from test_query_semantics import compiled

    from core.query.firewall import DataScope, visible
    from core.query.spec import QuerySpec

    known = SHOP.model_copy(deep=True)
    for join in known.joins:
        parent = known.table(join.parent_table)
        join.verification = JoinVerification(
            project_id=known.project_id,
            source_id=parent.source_id,
            signature=signature(join.pairs, join.parent_conditions),
            measured_at=datetime.now(UTC),
            parent_partition=parent.latest_partition,
            child_types={c.name: c.type for c in known.table(join.child_table).columns},
            parent_types={c.name: c.type for c in parent.columns},
        )
    scope = DataScope(
        tables=frozenset({"dw.orders"}),
        denied_columns=frozenset({"dw.orders.user_id"}),
    )
    limited = visible(known, scope)
    spec = QuerySpec(answerable=True, measures=[amount()])
    assert compiled(limited, spec).sql == compiled(known, spec).sql
    assert [table.id for table in limited.tables] == ["dw.orders"]
    assert all(column.name != "user_id" for column in limited.tables[0].columns)
