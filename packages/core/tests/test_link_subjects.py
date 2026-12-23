"""A column held by a subject's root table and by the tables under it joins the root.

On a device warehouse, one_parent_per_column kept one of a column's several parents and
unconfirmed the others, by a key note or a name alike. The parents it kept were siblings
under the true parent, which they themselves join: an array's sibling array (its _parent_id)
over the device table's _record_id, a device's snapshot table (its deviceid, key-noted) over
the device table's id, each service's device table (koid, key-noted) over the hub of
devices. 90 joins were lost. Synthetic tables of those shapes, run offline in DuckDB
(linkbench's emulation of the stage's reads).
"""

import sys
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import linkbench

from core.analysis import link
from core.analysis.athena import QueryFailed
from core.analysis.link_declared import declared_candidates, flattened_candidates
from core.analysis.link_relationships import (
    CODES_ALONE,
    LOW_CARDINALITY_PARENT,
    PARENT_NAMED_ELSEWHERE,
    PARENTS_ALIKE,
    SHORT_NAME,
    Measurement,
    Pair,
    Relationship,
    judge,
)
from core.analysis.profile import PartitionPin
from core.knowledge.assemble import assemble, measured_join
from core.knowledge.identifier_references import remap_references
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
    UnconfirmedPair,
)
from core.knowledge.verify import HELD_JOIN_COVERAGE, hold_published_joins, joins_by_day
from core.query.join_contract import JoinVerification
from core.sources.catalog import Catalog, Column, Table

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


def published_and_again(
    published: list[tuple[str, float]],
    reasons: dict[str, str],
    unsafe: frozenset[str] = frozenset(),
) -> tuple[KnowledgeSnapshot, KnowledgeSnapshot]:
    """Logs joined to each of these parents, as published (its coverage), and analysed again:
    none a join, each a pair to confirm for a reason."""

    def snapshot(joins, pairs) -> KnowledgeSnapshot:
        tables = [
            TableKnowledge(
                id=t,
                source_id="s",
                database="db",
                name=t.split(".")[1],
                columns=[ColumnKnowledge(name=c, type="string") for c in ("deviceid", "id")],
            )
            for t in ("db.logs", *(f"db.{parent}" for parent, _ in published))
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

    joins = [
        JoinKnowledge(
            id=parent,
            child_table="db.logs",
            parent_table=f"db.{parent}",
            pairs=[("deviceid", "id")],
            cardinality="N:1",
            inner_safe=parent not in unsafe,
            coverage=coverage,
        )
        for parent, coverage in published
    ]
    pairs = [
        UnconfirmedPair(
            id=parent,
            table="db.logs",
            column="deviceid",
            other_table=f"db.{parent}",
            other_column="id",
            shared=10,
            overlap=1.0,
            reason=reason,
        )
        for parent, reason in reasons.items()
    ]
    return snapshot(joins, []), snapshot([], pairs)


def test_a_join_published_before_whole_is_held_when_a_rule_unconfirms_it():
    published = [("devices", 1.0), ("thin", HELD_JOIN_COVERAGE - 0.05), ("unsafe", 1.0)]
    previous, fresh = published_and_again(
        published,
        {parent: PARENT_NAMED_ELSEWHERE for parent, _ in published},
        unsafe=frozenset({"unsafe"}),
    )
    held, report = hold_published_joins(fresh, previous, [])
    # Not inner-safe (read on part of its child) but whole as read: held too.
    assert [j.id for j in held.joins] == ["devices", "unsafe"]
    assert report == {PARENT_NAMED_ELSEWHERE: ["devices", "unsafe"]}
    assert len(held.unconfirmed_pairs) == 3  # still shown, for a person to approve
    assert hold_published_joins(fresh, None, []) == (fresh, {})


@pytest.mark.parametrize("reason", [LOW_CARDINALITY_PARENT, SHORT_NAME, CODES_ALONE, PARENTS_ALIKE])
def test_a_join_left_unconfirmed_for_its_name_is_held_by_what_it_finds_now(reason):
    """A trip's end station, empty until it ends, and a status no longer listed: 96 and 90
    rows in a hundred found their parent, and nothing of the rows naming one is lost."""
    measured = {
        # Rows, those naming no key, those that found theirs.
        "ended": (1000, 40, 960),
        "half_empty": (1000, 500, 480),
        "a_code_dropped": (1000, 0, 900),
        "drifted": (1000, 0, 890),
        "empty": (1000, 1000, 0),
    }
    published = [(parent, found / rows) for parent, (rows, _, found) in measured.items()]
    previous, fresh = published_and_again(
        [*published, ("unmeasured", 0.96)], dict.fromkeys([*measured, "unmeasured"], reason)
    )
    again = [
        Relationship(
            child_table="db.logs",
            parent_table=f"db.{parent}",
            pairs=[Pair(child="deviceid", parent="id")],
            evidence=[],
            status="shared_domain",
            why=reason,
            measurement=Measurement(
                child_rows=rows,
                parent_rows=10,
                child_matched_rows=found,
                parent_matched_rows=10,
                joined_rows=found,
                max_parent_rows_per_child_key=1,
                max_child_rows_per_parent_key=100,
                child_null_key_rows=unnamed,
            ),
        )
        for parent, (rows, unnamed, found) in measured.items()
    ]
    held, report = hold_published_joins(fresh, previous, again)
    assert report == {reason: ["ended", "half_empty", "a_code_dropped"]}
    assert [j.id for j in held.joins] == report[reason]
    # Another rule's doubt is not its name's: held by its coverage alone, as before.
    doubted = fresh.model_copy(
        update={
            "unconfirmed_pairs": [
                p.model_copy(update={"reason": PARENT_NAMED_ELSEWHERE})
                for p in fresh.unconfirmed_pairs
            ]
        }
    )
    assert hold_published_joins(doubted, previous, again)[1] == {}


@pytest.mark.parametrize("reason", [SHORT_NAME, PARENT_NAMED_ELSEWHERE])
@pytest.mark.parametrize(
    ("found", "repeated", "whole", "safe"),
    [
        (1000, 0, True, True),
        (960, 0, True, True),
        (750, 0, True, False),
        (750, 3, True, False),
        (960, 0, False, False),
    ],
)
def test_a_held_join_says_of_itself_what_is_found_now(found, repeated, whole, safe, reason):
    """Every log found its device when the join was published; since, some name one no longer
    listed, a device is listed twice, or a part of the logs is all that was read. A join this
    analysis confirms would say so: a held one left at 1.0, inner-safe, told Ontop of a
    foreign key that is none. Its days, measured of a confirmed join alone, stay."""
    [previous, fresh] = published_and_again([("devices", 1.0)], {"devices": reason})
    proof = JoinVerification(
        signature="deviceid", measured_at=datetime.now(UTC), project_id="p", source_id="s"
    )
    before = previous.joins[0].model_copy(
        update={
            "parent_unique": True,
            "aligned_on": ("dt", "dt"),
            "aligned_coverage": 1.0,
            "verification": proof.model_copy(
                update={"all_child_rows_matched": True, "aligned_days": ["20261201"]}
            ),
        }
    )
    rel = Relationship(
        child_table="db.logs",
        parent_table="db.devices",
        pairs=[Pair(child="deviceid", parent="id")],
        evidence=[],
        verification=proof.model_copy(
            update={"child_sampled": not whole, "parent_partition": {"dt": "20261224"}}
        ),
    )
    judge(
        rel,
        Measurement(
            child_rows=1000,
            parent_rows=100,
            child_matched_rows=found,
            parent_matched_rows=100,
            joined_rows=found,
            max_parent_rows_per_child_key=1,
            max_child_rows_per_parent_key=100,
            child_null_key_rows=1000 - found,
            max_rows_per_parent_key=2 if repeated else 1,
            parent_duplicate_keys=repeated,
        ),
    )
    rel.inner_safe = rel.inner_safe and whole  # as link.discover leaves a bounded read
    previous = previous.model_copy(update={"joins": [before]})
    [held] = hold_published_joins(fresh, previous, [rel])[0].joins
    fresh_join = measured_join(rel, "p", "s")
    assert (held.coverage, held.inner_safe) == (found / 1000, safe)
    assert held.parent_unique is not bool(repeated)
    days = {"aligned_on": before.aligned_on, "aligned_coverage": before.aligned_coverage}
    assert held.verification is not None and held.verification.aligned_days == ["20261201"]
    assert held.model_copy(update={"id": fresh_join.id}) == fresh_join.model_copy(
        update={**days, "verification": held.verification}
    )
    assert held.verification.model_copy(update={"aligned_days": []}) == fresh_join.verification


@pytest.mark.parametrize("by_day", [True, False])
@pytest.mark.parametrize("paired", [True, False, None])
def test_a_held_join_is_paired_by_the_days_read_now(paired, by_day):
    """Published by the day or not, and left unconfirmed since: asked of its days again, by
    the source's names for its tables (the knowledge has ids registered for them), it is
    paired by those there are now, or is not; not answered, as it was published."""
    ids = {"db.logs": "table_1", "db.devices": "table_2"}
    published, analysed = published_and_again([("devices", 0.96)], {"devices": SHORT_NAME})
    previous, fresh = remap_references(published, ids), remap_references(analysed, ids)
    proof = JoinVerification(
        signature="deviceid", measured_at=datetime.now(UTC), project_id="p", source_id="s"
    )
    [join] = previous.joins
    before = join.model_copy(
        update={
            "aligned_on": ("dt", "dt") if by_day else None,
            "aligned_coverage": 1.0 if by_day else None,
            "verification": proof.model_copy(
                update={"aligned_days": ["20261204"] if by_day else []}
            ),
        }
    )
    previous = previous.model_copy(update={"joins": [before]})
    assert joins_by_day(previous, "s") == {("db.logs", "db.devices", (("deviceid", "id"),))}
    assert joins_by_day(previous, "another") == joins_by_day(fresh, "s") == frozenset()
    days = {True: ["20261208", "20261204"], False: [], None: []}[paired]
    rel = Relationship(
        child_table="db.logs",
        parent_table="db.devices",
        pairs=[Pair(child="deviceid", parent="id")],
        evidence=[],
        status="shared_domain",
        why=SHORT_NAME,
        inner_safe=False,
        aligned_on=Pair(child="dt", parent="dt") if paired else None,
        aligned_coverage=0.93 if paired else None,
        days_read=paired is not None,
        verification=proof.model_copy(update={"aligned_days": days}),
        measurement=Measurement(
            child_rows=100,
            parent_rows=10,
            child_matched_rows=94,
            parent_matched_rows=10,
            joined_rows=94,
            max_parent_rows_per_child_key=1,
            max_child_rows_per_parent_key=10,
            child_null_key_rows=0,
        ),
    )
    snapshot, report = hold_published_joins(fresh, previous, [rel], "s")
    [held] = snapshot.joins
    assert report == {SHORT_NAME: ["devices"]}
    assert (held.id, held.child_table, held.coverage) == (before.id, "table_1", 0.94)
    assert held.verification is not None
    assert (held.aligned_on, held.aligned_coverage, held.verification.aligned_days) == {
        True: (("dt", "dt"), 0.93, days),
        False: (None, None, []),
        None: (("dt", "dt"), 1.0, ["20261204"]) if by_day else (None, None, []),
    }[paired]
    # Another source's tables of the same names are not these.
    assert hold_published_joins(fresh, previous, [rel], "another")[1] == {}


DAYS = [f"2026120{n}" for n in range(1, 9)]


def trips_of_each_day(whole: str = "", refused: bool = False):
    """Fifteen stations and the trips that start at one, a list of each for each of the DAYS
    (of `whole`, a table kept by the day no longer, the last alone), as the link stage has
    them: their profiles and filters, its query (`refused`: none asking the days answered),
    and of each it asked, whether it asked the days."""

    def stored(days: list[str]) -> duckdb.DuckDBPyConnection:
        db = duckdb.connect()
        db.execute("CREATE SCHEMA tpch")
        each = f"(SELECT unnest([{', '.join(repr(d) for d in days)}]) AS dt)"
        db.execute(
            "CREATE TABLE tpch.bike_station AS SELECT 'ST' || i AS station_id, 'at ' || i AS "
            f"station_nm, dt FROM range(1, 16) t(i), {each}"
        )
        db.execute(
            "CREATE TABLE tpch.trip AS SELECT CAST(700000 + i AS BIGINT) AS trip_id, 'ST' || "
            f"(1 + hash(i, 1) % 15) AS start_station, dt FROM range(900) t(i), {each}"
        )
        if whole:
            db.execute(f"DELETE FROM tpch.{whole} WHERE dt < '{days[-1]}'")
            db.execute(f"ALTER TABLE tpch.{whole} DROP COLUMN dt")
        return db

    profiles = linkbench.profiles(stored(DAYS[-1:]))
    for profile in profiles:
        if profile.table != whole:
            profile.partition = PartitionPin(
                values={"dt": DAYS[-1]},
                partition_count=len(DAYS),
                first={"dt": DAYS[0]},
                last={"dt": DAYS[-1]},
                temporal_keys=["dt"],
            )
    filters = {
        f"tpch.{p.table}": f" WHERE \"dt\" = '{DAYS[-1]}'" if p.partition else "" for p in profiles
    }
    answer, asked = linkbench.querier(stored(DAYS)), []

    def query(sql: str):
        asked.append("c.d = p.d" in sql)
        if refused and asked[-1]:
            raise QueryFailed("too many queries")
        return answer(sql)

    return profiles, filters, query, asked


def test_a_published_join_is_asked_of_its_days_whatever_is_left_of_it():
    """Fifteen stations, a list of each day: a trip's start_station names one of too few to be
    joined by the word alone. Published before, its days are asked again, by one query; of a
    pair no version published, none is."""
    profiles, filters, query, asked = trips_of_each_day()
    pair = ("tpch.trip", "tpch.bike_station", (("start_station", "station_id"),))
    for by_day in ((), {pair}):
        asked.clear()
        found = link.discover(profiles, filters, query, by_day=by_day).relationships
        [rel] = [r for r in found if r.pairs[0].child == "start_station"]
        assert (rel.status, rel.why) == ("shared_domain", LOW_CARDINALITY_PARENT)
        assert rel.verification is not None
        assert sum(asked) == len(by_day)
        assert rel.days_read is bool(by_day)
        assert rel.verification.aligned_days == (
            ["20261208", "20261207", "20261206", "20261201", "20261204"] if by_day else []
        )


@pytest.mark.parametrize("by_day", [True, False])
@pytest.mark.parametrize("now", ["each day", "bike_station", "trip", "refused"])
def test_a_held_join_pairs_its_days_while_both_its_tables_are_kept_by_the_day(now, by_day):
    """Published of its first day alone, not paired, or paired: with eight days held, a trip is
    joined to the station of its own day, not to the newest day's for every trip. One of the
    two tables kept by the day no longer (its list of the last day alone), no day is left to
    pair, and none is asked. Not answered, it is paired or not as it was published."""
    daily = now in ("each day", "refused")
    profiles, filters, query, asked = trips_of_each_day("" if daily else now, now == "refused")
    tables = [
        Table(
            database="tpch",
            name=p.table,
            columns=[Column(name=c.name, type=c.type) for c in p.columns],
        )
        for p in profiles
    ]

    def version(relationships: list[Relationship]) -> KnowledgeSnapshot:
        """As published: its tables by the ids registered for them."""
        snapshot = assemble(
            project_id="p",
            version=1,
            source_id="s",
            run_id="r",
            catalog=Catalog(captured_at=datetime.now(UTC), databases=["tpch"], tables=tables),
            profiles={f"tpch.{p.table}": p for p in profiles},
            relationships=relationships,
            interpretations={},
        )
        return remap_references(snapshot, {"tpch.trip": "table_1", "tpch.bike_station": "table_2"})

    before = JoinKnowledge(
        id="start",
        child_table="table_1",
        parent_table="table_2",
        pairs=[("start_station", "station_id")],
        cardinality="N:1",
        inner_safe=True,
        coverage=1.0,
        aligned_on=("dt", "dt") if by_day else None,
        aligned_coverage=1.0 if by_day else None,
        verification=JoinVerification(
            signature="start_station",
            measured_at=datetime.now(UTC),
            project_id="p",
            source_id="s",
            aligned_days=["20261201", "20261202"] if by_day else [],
        ),
    )
    previous = version([]).model_copy(update={"joins": [before]})
    found = link.discover(profiles, filters, query, by_day=joins_by_day(previous, "s"))
    snapshot, report = hold_published_joins(
        version(found.relationships), previous, found.relationships, "s"
    )
    [held] = [j for j in snapshot.joins if j.child_table == "table_1"]
    assert report == {LOW_CARDINALITY_PARENT: ["start"]}
    assert (held.id, held.coverage, held.inner_safe) == ("start", 1.0, True)
    assert held.verification is not None and before.verification is not None
    assert sum(asked) == daily
    days = ["20261208", "20261207", "20261206", "20261201", "20261204"]
    assert (held.aligned_on, held.aligned_coverage, held.verification.aligned_days) == (
        (("dt", "dt"), 1.0, days)
        if now == "each day"
        else (before.aligned_on, before.aligned_coverage, before.verification.aligned_days)
        if now == "refused"
        else (None, None, [])
    )


def test_a_log_joins_both_device_tables_one_row_to_one_on_another_key():
    """A service's devices and the hub of devices, both keyed by id alike and joined one
    row to one on koid: a log's deviceid joins both, one device's rows, not two subjects
    to choose between (not both left link.parents_alike)."""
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
    two unrelated parents, not one subject."""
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
