"""Joins proposed from declared keys (analysis/link_declared.py): a key of two columns
toward a table too large to be a reference one is never formed from values alone, and
declared it is measured and judged as any candidate. Synthetic tables only."""

import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parent))
import linkbench

from core.analysis import link
from core.analysis.link_declared import declared_candidates, one_direction
from core.analysis.link_dictionaries import DICTIONARY_MAX_ROWS
from core.analysis.link_relationships import Measurement, Pair, Relationship

PARENT_ROWS = DICTIONARY_MAX_ROWS + 5_000
KINDS = 5


def warehouse():
    """A rule table keyed by (model, region) over more rows than a reference table has,
    and items naming one of its rows by both."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    per = PARENT_ROWS // KINDS
    db.execute(
        "CREATE TABLE tpch.rule AS SELECT 'm' || CAST(i % "
        f"{per} AS VARCHAR) AS id_model, 'r' || CAST(i // {per} AS VARCHAR) AS id_region, "
        f"CAST(i % 3 AS VARCHAR) AS level FROM range({PARENT_ROWS}) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.item AS SELECT 'it' || CAST(i AS VARCHAR) AS item_key, "
        "'m' || CAST((i * 7) % 1000 AS VARCHAR) AS model, "
        f"'r' || CAST(i % {KINDS} AS VARCHAR) AS region_code FROM range(3000) t(i)"
    )
    return db


DECLARED = [
    ("tpch.item", "model", "model"),
    ("tpch.item", "region_code", "regionCode"),
    ("tpch.rule", "id_model", "_id.model"),
    ("tpch.rule", "id_region", "_id.code"),
]


def joins(result):
    return {
        (r.child_table, tuple((p.child, p.parent) for p in r.pairs), r.parent_table)
        for r in result.relationships
        if r.status == "join"
    }


KEY = ("tpch.item", (("model", "id_model"), ("region_code", "id_region")), "tpch.rule")


def test_a_declared_composite_key_toward_a_large_table_is_measured_and_joins():
    db = warehouse()
    profiles = linkbench.profiles(db)
    # From values alone: neither column is unique in the rule table, and the table is
    # too large for a composite to be formed toward it.
    alone = link.discover(profiles, {}, linkbench.querier(db))
    assert KEY not in joins(alone)
    declared = declared_candidates(DECLARED, profiles)
    found = link.discover(profiles, {}, linkbench.querier(db), provided=declared)
    assert KEY in joins(found)
    # Its parts do not join alone (the rule table repeats each), nor the other way.
    assert not {j for j in joins(found) if j[0] == "tpch.rule" or len(j[1]) == 1} & {
        ("tpch.item", (("model", "id_model"),), "tpch.rule"),
        ("tpch.rule", (("id_model", "model"), ("id_region", "region_code")), "tpch.item"),
    }


def test_declared_keys_are_matched_by_field_name_on_profiled_columns():
    db = warehouse()
    profiles = linkbench.profiles(db)
    found = {
        (r.child_table, tuple((p.child, p.parent) for p in r.pairs), r.parent_table)
        for r in declared_candidates([*DECLARED, ("tpch.item", "gone", "model")], profiles)
    }
    # Each match and both together, both ways; "regionCode" ends in "code".
    assert KEY in found
    assert ("tpch.item", (("model", "id_model"),), "tpch.rule") in found
    assert ("tpch.rule", (("id_region", "region_code"),), "tpch.item") in found
    assert len(found) == 6
    # A part of types no rule compares (text beside a timestamp) is left out.
    from core.analysis.profile import ColumnProfile, TableProfile

    def timed(table, column, type_):
        return TableProfile(
            database="tpch",
            table=table,
            status="profiled",
            columns=[
                ColumnProfile(
                    name=column, type=type_, non_null=1, distinct=1, values_complete=True, values=[]
                )
            ],
        )

    dated = [timed("item", "patch", "string"), timed("rule", "id_patch", "timestamp")]
    assert (
        declared_candidates(
            [("tpch.item", "patch", "patch"), ("tpch.rule", "id_patch", "_id.patch")], dated
        )
        == []
    )
    # A short name ending another (id, no) matches nothing.
    assert (
        declared_candidates(
            [("tpch.item", "item_key", "id"), ("tpch.rule", "level", "level_id")], profiles
        )
        == []
    )


def _measured(child_rows):
    return Measurement(
        child_rows=child_rows,
        parent_rows=10,
        child_matched_rows=child_rows,
        parent_matched_rows=10,
        joined_rows=child_rows,
        max_parent_rows_per_child_key=1,
        max_child_rows_per_parent_key=1,
        child_null_key_rows=0,
    )


def test_a_declared_key_joining_both_ways_keeps_one_direction():
    def rel(child, parent, rows):
        return Relationship(
            child_table=child,
            parent_table=parent,
            pairs=[Pair(child="k", parent="k")],
            evidence=[],
            status="join",
            cardinality="1:1",
            measurement=_measured(rows),
        )

    there, back = rel("d.a", "d.b", 50), rel("d.b", "d.a", 40)
    one_direction([there, back], [there.model_copy(), back.model_copy()])
    assert (there.status, back.status) == ("join", "shared_domain")
    # Not declared: both kept as they were measured.
    x, y = rel("d.a", "d.b", 50), rel("d.b", "d.a", 40)
    one_direction([x, y], [])
    assert (x.status, y.status) == ("join", "join")
