"""A source-defined symbol is a real join value: duplicates must count in every read."""

from collections import Counter
from threading import Lock

import duckdb
import pytest
import sqlglot

from core.analysis import link
from core.analysis.athena import QueryResult
from core.analysis.link_columns import candidate_columns, no_value
from core.analysis.link_dictionaries import group_of, scoped_candidates
from core.analysis.link_relationships import (
    Measurement,
    Pair,
    Relationship,
    batch_fanout_sql,
    batch_measurements,
    fanout_sql,
    judge,
)
from core.analysis.link_sketches import fill_sketches
from core.analysis.profile import ColumnProfile, Shape, TableProfile, ValueCount
from core.sources.value_definitions import defined_values


def profile(table, codes, *, complete=True):
    counts = Counter(c for c in codes if c is not None)
    return TableProfile(
        database="s",
        table=table,
        status="profiled",
        sample_rows=len(codes),
        partition_rows=len(codes),
        columns=[
            ColumnProfile(
                name="code",
                type="string",
                non_null=sum(counts.values()),
                distinct=len(counts),
                values_complete=complete,
                values=[ValueCount(value=value, count=count) for value, count in counts.items()],
            )
        ],
    )


def relation(child="c", *, composite=False):
    return Relationship(
        child_table=f"s.{child}",
        parent_table="s.p",
        pairs=[Pair(child="tenant", parent="tenant")] * composite
        + [Pair(child="code", parent="code")],
        evidence=[],
    )


def engine():
    db = duckdb.connect()
    db.execute("CREATE SCHEMA s")
    for name, values in [
        ("c", ["_", "10", "20", "30"]),
        ("c2", ["_", "10", "20", "30"]),
        ("p", ["_", "_", "10", "20", "30"]),
    ]:
        db.execute(f"CREATE TABLE s.{name} (code VARCHAR, tenant VARCHAR)")
        db.executemany(f"INSERT INTO s.{name} VALUES (?, 'g')", [(v,) for v in values])
    lock = Lock()

    def query(sql):
        with lock:
            result = db.execute(sqlglot.transpile(sql, read="trino", write="duckdb")[0])
            return QueryResult(
                [c[0] for c in result.description],
                [
                    [None if value is None else str(value) for value in row]
                    for row in result.fetchall()
                ],
                0,
            )

    return db, query


def measured(values):
    return Measurement(
        **dict(
            zip(
                [
                    "child_rows",
                    "parent_rows",
                    "child_matched_rows",
                    "parent_matched_rows",
                    "joined_rows",
                    "max_parent_rows_per_child_key",
                    "max_child_rows_per_parent_key",
                    "child_null_key_rows",
                    "max_rows_per_parent_key",
                    "parent_duplicate_keys",
                ],
                values,
                strict=True,
            )
        )
    )


@pytest.mark.parametrize("side", ["s.c", "s.p"])
@pytest.mark.parametrize("composite", [False, True])
def test_a_declared_code_on_either_side_prevents_false_one_to_one(side, composite):
    db, query = engine()
    rel = relation(composite=composite)
    old = measured([int(v) for v in query(fanout_sql(rel, "", "")).rows[0]])
    judge(rel, old)
    assert rel.status == "shared_domain" and rel.cardinality == "N:M"
    codes = {side: {"code": defined_values("Type (No log:NO_LOG / Normal:_)")}}
    # Even a contradictory missing marker/shape on the opposite end cannot make
    # real duplicate matches disappear from the actual equality-join measurement.
    shape = {"s.c.code": Shape(frozenset({"9"})), "s.p.code": Shape(frozenset({"9"}))}
    sql = fanout_sql(rel, "", "", {"s.p": {"code": frozenset({"_"})}}, shape, defined_values=codes)
    current = measured([int(v) for v in query(sql).rows[0]])
    judge(rel, current)
    assert db.execute("SELECT count(*) FROM s.c JOIN s.p USING (code)").fetchone()[0] == 5
    assert (current.child_rows, current.joined_rows, current.parent_duplicate_keys) == (4, 5, 1)
    assert current.max_rows_per_parent_key == 2
    assert rel.status != "join"
    db.close()


def test_single_and_batch_measurements_both_include_the_duplicate_code():
    db, query = engine()
    codes = {"s.p": {"code": frozenset({"_"})}}
    rels = [relation("c"), relation("c2")]
    single = [
        [int(v) for v in query(fanout_sql(r, "", "", defined_values=codes)).rows[0]] for r in rels
    ]
    batch = batch_measurements(query(batch_fanout_sql(rels, {}, defined_values=codes)).rows, 2)
    assert batch == single
    assert all(row[4] == 5 and row[9] == 1 for row in batch)
    db.close()


def test_discovery_claims_do_not_change_the_final_parent_comparison():
    assert batch_fanout_sql([relation("c"), relation("c2")], {}) == batch_fanout_sql(
        [relation("c"), relation("c2")],
        {},
        defined_values={"s.c": {"code": frozenset({"_"})}},
    )


def test_discovery_carries_source_exceptions_into_measuring_and_batch_grouping():
    db, query = engine()
    profiles = [
        profile("c", ["_", "10", "20", "30"]),
        profile("c2", ["_", "10", "20", "30"]),
        profile("p", ["_", "_", "10", "20", "30"]),
    ]
    # Only c has a declaration: its parent-read policy differs from c2's. They must
    # not share the last parent's CTE when batching their measurements.
    result = link.discover(
        profiles,
        {},
        query,
        defined_values={"s.c": {"code": frozenset({"_"})}},
        provided=[relation("c"), relation("c2")],
    )
    chosen = next(
        r for r in result.relationships if r.child_table == "s.c" and r.parent_table == "s.p"
    )
    assert chosen.status != "join"
    assert chosen.measurement.joined_rows == 5
    assert chosen.measurement.parent_duplicate_keys == 1
    db.close()


def test_exceptions_are_scoped_and_survive_sketch_filtering_but_null_never_does():
    codes = {"s.c": {"code": frozenset({"_"})}}
    profiles = [
        profile("c", ["10", "20", "_"], complete=False),
        profile("other", ["10", "20", "_"]),
    ]
    cols = candidate_columns(profiles, defined_values=codes)
    first, other = cols
    assert first.keeps("_") and not other.keeps("_")
    assert not first.keeps(None)
    assert no_value(None, defined=frozenset({"_"}))
    fill_sketches(
        cols,
        {},
        lambda sql: QueryResult(
            ["k", "v"],
            [["code", "_"], ["code", "10"], ["code", None]],
            0,
        ),
    )
    assert "_" in first.values and "_" not in other.values


def test_dictionary_scope_symbols_are_not_lost_during_grouping():
    values = ["A1", "B2", "C3", "D4"]
    child = profile("c", values)
    # Z1 is a code of both groups: the code column is no key of the table on its own.
    dictionary = profile("p", [*values, "Z1", "Z1", "Z2", "Z3", "Z4"])
    dictionary.columns.append(
        ColumnProfile(
            name="scope",
            type="string",
            non_null=9,
            distinct=2,
            values_complete=True,
            values=[ValueCount(value="_", count=5), ValueCount(value="other", count=4)],
        )
    )
    rows = [[v, "_"] for v in [*values, "Z1"]] + [[f"Z{i}", "other"] for i in range(1, 5)]
    codes = {"s.p": {"scope": frozenset({"_"})}}
    columns = candidate_columns([child, dictionary], defined_values=codes)
    assert group_of(relation(), dictionary, rows, columns) is None
    group = group_of(relation(), dictionary, rows, columns, defined_values=codes)
    assert (group.column, group.value) == ("scope", "_")
    found = scoped_candidates(columns, dictionary, rows, set(), defined_values=codes)
    assert any(r.child_table == "s.c" and r.parent_conditions == [group] for r in found)
