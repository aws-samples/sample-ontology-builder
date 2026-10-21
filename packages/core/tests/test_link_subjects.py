"""A column held by a subject's root table and by the tables under it joins the root.

2026-10-21 (a device warehouse's run G): one_parent_per_column (f92149d4) kept one of a
column's several parents and unconfirmed the others, by a key note or a name alike. The
parents it kept were siblings under the true parent, which they themselves join: an
array's sibling array (its _parent_id) over the device table's _record_id, a device's
snapshot table (its deviceid, key-noted) over the device table's id, each service's
device table (koid, key-noted) over the hub of devices. 90 joins were lost. Synthetic
tables of those shapes, run offline in DuckDB (linkbench's emulation of the stage's
reads).
"""

import sys
from datetime import UTC, datetime
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parent))
import linkbench

from core.analysis import link
from core.analysis.link_declared import declared_candidates, flattened_candidates
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
    UnconfirmedPair,
)
from core.knowledge.verify import HELD_JOIN_COVERAGE, hold_published_joins

DEVICES = 600


def guid(expression: str) -> str:
    return f"substr(md5(CAST({expression} AS VARCHAR)), 1, 16)"


def joins_of(result, table: str, column: str) -> list[tuple[str, str]]:
    return sorted(
        (r.parent_table.split(".")[1], r.pairs[0].parent)
        for r in result.relationships
        if r.status == "join"
        and len(r.pairs) == 1
        and r.child_table == f"tpch.{table}"
        and r.pairs[0].child == column
        and not r.parent_conditions
    )


def test_an_array_joins_its_parent_not_a_sibling_array_holding_the_same_parent_ids():
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        f"CREATE TABLE tpch.devices AS SELECT {guid('i')} AS _record_id, "
        f"'model ' || (i % 9) AS model FROM range(1, {DEVICES + 1}) t(i)"
    )
    # One hash per device (its _parent_id unique, as a key is), tags of some devices.
    db.execute(
        f"CREATE TABLE tpch.devices_meihashes AS SELECT {guid('i')} AS _parent_id, "
        f"{guid('i * 7919')} AS _record_id, 'h' || i AS value FROM range(1, {DEVICES + 1}) t(i)"
    )
    db.execute(
        f"CREATE TABLE tpch.devices_tags AS SELECT {guid('1 + i % 400')} AS _parent_id, "
        f"{guid('i * 104729')} AS _record_id, 'tag ' || (i % 5) AS value "
        "FROM range(1, 1201) t(i)"
    )
    profiles = linkbench.profiles(db)
    assert {(r.child_table, r.parent_table) for r in flattened_candidates(profiles)} == {
        ("tpch.devices_meihashes", "tpch.devices"),
        ("tpch.devices_tags", "tpch.devices"),
    }
    result = link.discover(profiles, {}, linkbench.querier(db))
    assert ("devices", "_record_id") in joins_of(result, "devices_tags", "_parent_id")
    assert ("devices", "_record_id") in joins_of(result, "devices_meihashes", "_parent_id")


def device_family(db) -> None:
    """A hub of devices (koid), each service's devices (koid, an id of their own), an
    event log naming a service's devices, and a snapshot of each of them."""
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        f"CREATE TABLE tpch.jdms_devices AS SELECT {guid('i')} AS koid, "
        f"'model ' || (i % 9) AS model FROM range(1, {DEVICES + 1}) t(i)"
    )
    db.execute(
        f"CREATE TABLE tpch.jai_devices AS SELECT {guid('i + 5000')} AS id, {guid('i')} AS koid, "
        "'os ' || (i % 4) AS os FROM range(1, 401) t(i)"
    )
    db.execute(
        f"CREATE TABLE tpch.jme_devices AS SELECT {guid('i')} AS koid, "
        "'profile ' || (i % 6) AS profile_name FROM range(141, 601) t(i)"
    )
    db.execute(
        f"CREATE TABLE tpch.jai_health_snapshot AS SELECT {guid('i + 5000')} AS deviceid, "
        "CAST(i % 100 AS INTEGER) AS score FROM range(1, 401) t(i)"
    )
    db.execute(
        f"CREATE TABLE tpch.jai_device_logs AS SELECT e AS log_seq, "
        f"{guid('5001 + hash(e) % 400')} AS deviceid, 'state ' || (e % 7) AS state "
        "FROM range(1, 20001) t(e)"
    )


def test_events_join_the_device_table_and_service_devices_join_the_hub_despite_key_notes():
    db = duckdb.connect()
    device_family(db)
    profiles = linkbench.profiles(db)
    # The source's material notes these as join keys (peers, both ways): the parents
    # (the device table's id, the hub's koid) carry no note.
    peers = declared_candidates(
        [
            ("tpch.jai_device_logs", "deviceid", "deviceid"),
            ("tpch.jai_health_snapshot", "deviceid", "deviceid"),
            ("tpch.jai_devices", "koid", "koId"),
            ("tpch.jme_devices", "koid", "koId"),
        ],
        profiles,
    )
    result = link.discover(profiles, {}, linkbench.querier(db), provided=peers)
    assert ("jai_devices", "id") in joins_of(result, "jai_device_logs", "deviceid")
    assert ("jdms_devices", "koid") in joins_of(result, "jai_devices", "koid")
    assert ("jdms_devices", "koid") in joins_of(result, "jme_devices", "koid")


def test_a_join_published_before_whole_is_held_when_a_rule_unconfirms_it():
    def join(id_: str, coverage: float, inner_safe: bool = True) -> JoinKnowledge:
        return JoinKnowledge(
            id=id_,
            child_table="db.logs",
            parent_table=f"db.{id_}",
            pairs=[("deviceid", "id")],
            cardinality="N:1",
            inner_safe=inner_safe,
            coverage=coverage,
        )

    def snapshot(joins, pairs) -> KnowledgeSnapshot:
        tables = [
            TableKnowledge(
                id=t,
                source_id="s",
                database="db",
                name=t.split(".")[1],
                columns=[ColumnKnowledge(name=c, type="string") for c in ("deviceid", "id")],
            )
            for t in ("db.logs", "db.devices", "db.thin", "db.unsafe")
        ]
        return KnowledgeSnapshot(
            project_id="p",
            version=1,
            created_at=datetime.now(UTC),
            analysis_runs=[],
            tables=tables,
            joins=joins,
            unconfirmed_pairs=pairs,
            code_domains=[],
            concepts=[],
            metrics=[],
        )

    def pair(parent: str) -> UnconfirmedPair:
        return UnconfirmedPair(
            id=parent,
            table="db.logs",
            column="deviceid",
            other_table=f"db.{parent}",
            other_column="id",
            shared=10,
            overlap=1.0,
            reason="link.parent_named_elsewhere",
        )

    previous = snapshot(
        [join("devices", 1.0), join("thin", HELD_JOIN_COVERAGE - 0.05), join("unsafe", 1.0, False)],
        [],
    )
    fresh = snapshot([], [pair("devices"), pair("thin"), pair("unsafe")])
    held, report = hold_published_joins(fresh, previous)
    # Not inner-safe (read on part of its child) but whole as read: held too.
    assert [j.id for j in held.joins] == ["devices", "unsafe"]
    assert report == {"link.parent_named_elsewhere": ["devices", "unsafe"]}
    assert len(held.unconfirmed_pairs) == 3  # still shown, for a person to approve
    assert hold_published_joins(fresh, None) == (fresh, {})


def test_a_log_joins_both_device_tables_one_row_to_one_on_another_key():
    """A service's devices and the hub of devices, both keyed by id alike and joined one
    row to one on koid: a log's deviceid joins both, one device's rows, not two subjects
    to choose between (2026-10-22, v44: both left link.parents_alike)."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        f"CREATE TABLE tpch.jdms_devices AS SELECT {guid('i')} AS id, {guid('i + 9000')} AS koid, "
        f"'model ' || (i % 9) AS model FROM range(1, {DEVICES + 1}) t(i)"
    )
    db.execute(
        f"CREATE TABLE tpch.jfm_devices AS SELECT {guid('i')} AS id, {guid('i + 9000')} AS koid, "
        "'fota ' || (i % 4) AS fota_group FROM range(1, 401) t(i)"
    )
    db.execute(
        f"CREATE TABLE tpch.jfm_device_logs AS SELECT e AS log_seq, "
        f"{guid('1 + hash(e) % 400')} AS deviceid, 'state ' || (e % 7) AS state "
        "FROM range(1, 20001) t(e)"
    )
    result = link.discover(linkbench.profiles(db), {}, linkbench.querier(db))
    assert ("jdms_devices", "koid") in joins_of(result, "jfm_devices", "koid")
    assert joins_of(result, "jfm_device_logs", "deviceid") == [
        ("jdms_devices", "id"),
        ("jfm_devices", "id"),
    ]


def test_lookups_coded_into_two_groups_of_one_dictionary_are_not_one_subject():
    """A status and a region lookup, each key the codes of its own group of one common
    code table: the groups are two lists, and a column holding both lookups' keys has
    two unrelated parents, not one subject (review F9)."""
    from core.analysis.link_relationships import (
        PARENTS_ALIKE,
        Condition,
        Pair,
        Relationship,
        one_parent_per_column,
    )

    def rel(child_t, child, parent_t, parent, group=None):
        return Relationship(
            child_table=child_t,
            parent_table=parent_t,
            pairs=[Pair(child=child, parent=parent)],
            evidence=[],
            status="join",
            cardinality="N:1",
            parent_conditions=[Condition(column="grp_cd", value=group)] if group else [],
        )

    status = rel("db.orders", "ref_cd", "db.status", "status_cd")
    region = rel("db.orders", "ref_cd", "db.region", "region_cd")
    rels = [
        status,
        region,
        rel("db.status", "status_cd", "db.tb_code", "cd", "STATUS"),
        rel("db.region", "region_cd", "db.tb_code", "cd", "REGION"),
    ]
    one_parent_per_column(rels, [], frozenset({"id"}))
    assert [(r.status, r.why) for r in (status, region)] == [("shared_domain", PARENTS_ALIKE)] * 2
