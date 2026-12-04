"""Which groups of a small table are lists of codes: a code table under a surrogate
identifier still is one; a table of entities, or a column an importer wrote, gives none.

On a document-store project, every collection flattened into tables, every
table carries the importer's own row key, and every collection its ObjectId, so with
keyed_by_identifiers refusing them all no table was read for code groups (142 before,
0 after). The groups those tables had given were coincidences: a tenant's id among its
one PRIMARY admin, one array of one parent record (`_parent_id`) or one position in the
arrays (`_index`) read as a list of codes. Synthetic tables of those shapes, run offline
in DuckDB (linkbench's emulation of the link stage's reads).
"""

import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parent))
import linkbench
from test_link_uuid_records import uuid

from core.analysis import link
from core.analysis.link_columns import candidate_columns
from core.analysis.link_dictionaries import (
    is_dictionary,
    keyed_by_identifiers,
    split_into_lists,
    whole_scopes,
)
from core.analysis.link_keys import element_position
from core.analysis.link_relationships import Condition, Pair

GROUPS = {"COLOR": ("RD", "GN", "BL", "BK", "WH"), "SIZE": ("SM", "MD", "LG", "XL", "WH")}


def code_table(db: duckdb.DuckDBPyConnection) -> None:
    """Codes of two groups (WH a code of both) under a surrogate UUID of each row, a label
    naming each; items holding the colors."""
    rows = ", ".join(
        f"('{g}', '{c}', '{g.lower()} {c.lower()} label', {n})"
        for g, codes in GROUPS.items()
        for n, c in enumerate(codes)
    )
    db.execute(
        f"CREATE TABLE tpch.common_code AS SELECT {uuid('grp || code')} AS id, grp AS group_cd,"
        f" code, label AS code_name FROM (VALUES {rows}) t(grp, code, label, n)"
    )
    colors = "ARRAY['RD', 'GN', 'BL', 'BK', 'WH']"
    db.execute(
        f"CREATE TABLE tpch.item AS SELECT i AS item_id, {colors}[1 + i % 5] AS color_cd "
        "FROM range(1, 2001) t(i)"
    )


def scoped(db: duckdb.DuckDBPyConnection):
    result = link.discover(linkbench.profiles(db), {}, linkbench.querier(db))
    return [r for r in result.relationships if r.parent_conditions]


def test_a_code_table_under_a_surrogate_uuid_is_read_for_its_groups():
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    code_table(db)
    codes = next(p for p in linkbench.profiles(db) if p.table == "common_code")
    assert keyed_by_identifiers(codes) and whole_scopes(codes) and is_dictionary(codes)
    [join] = scoped(db)
    assert (join.status, join.child_table, join.pairs, join.parent_conditions) == (
        "join",
        "tpch.item",
        [Pair(child="color_cd", parent="code")],
        [Condition(column="group_cd", value="COLOR", data_type="string")],
    )


def test_an_attribute_unique_among_some_entities_is_no_code_of_a_group():
    # Each tenant has one PRIMARY admin and many SECONDARY ones: a tenant's id is unique
    # among the PRIMARY admins, an attribute of the admins, not a code list of them.
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        f"CREATE TABLE tpch.tenant AS SELECT {uuid("'t' || i")} AS id, "
        "'tenant ' || i AS name FROM range(1, 41) t(i)"
    )
    tenant = uuid("'t' || (1 + i % 40)")
    db.execute(
        f"CREATE TABLE tpch.admin AS SELECT {uuid("'a' || i")} AS id, "
        f"{tenant} AS tenant_id, CASE WHEN i <= 40 THEN 'PRIMARY' ELSE 'SECONDARY' END "
        "AS admin_type FROM range(1, 201) t(i)"
    )
    db.execute(
        f"CREATE TABLE tpch.device AS SELECT d AS device_id, {uuid("'t' || (1 + d % 40)")} "
        "AS tenant_id FROM range(1, 3001) t(d)"
    )
    admin = next(p for p in linkbench.profiles(db) if p.table == "admin")
    assert whole_scopes(admin) and is_dictionary(admin)
    assert scoped(db) == []


def test_a_column_an_importer_wrote_scopes_no_group():
    # A flattened array: each user's services, one row each, under the user's record key
    # (_parent_id) at its position (_index). One user holds every service: the array of
    # that one record, or the services at position 0, are no list of codes. (Its row
    # keys short here: the table is no table of entities, whole_scopes aside.)
    services = "ARRAY['SVC_A', 'SVC_B', 'SVC_C', 'SVC_D', 'SVC_E', 'SVC_F']"
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.user_services AS SELECT 'r' || (u * 10 + s) "
        "AS _record_id, 'jp' || md5(CAST(u AS VARCHAR)) AS _parent_id, CAST(s AS VARCHAR) "
        f"AS _index, {services}[1 + (u + s) % 6] AS value "
        "FROM range(1, 21) a(u), range(0, 6) b(s) WHERE u = 1 OR s < 1 + u % 3"
    )
    db.execute(
        f"CREATE TABLE tpch.role_grant AS SELECT g AS grant_id, {services}[1 + g % 6] AS service "
        "FROM range(1, 3001) t(g)"
    )
    array = next(p for p in linkbench.profiles(db) if p.table == "user_services")
    assert is_dictionary(array) and not whole_scopes(array)
    assert not any(
        c.column in ("_parent_id", "_index", "_record_id")
        for r in scoped(db)
        for c in r.parent_conditions
    )


def test_a_scope_of_one_row_per_value_splits_entities_into_no_lists():
    assert split_into_lists([5, 5, 4], repeated=False)
    assert not split_into_lists([5, 5, 4], repeated=True)
    assert not split_into_lists([1, 1, 1, 2], repeated=False)
    assert not split_into_lists([], repeated=False)


def plain_joins(db: duckdb.DuckDBPyConnection) -> set[tuple[str, str, str, str]]:
    result = link.discover(linkbench.profiles(db), {}, linkbench.querier(db))
    return {
        (r.child_table, r.pairs[0].child, r.parent_table, r.pairs[0].parent)
        for r in result.relationships
        if r.status == "join" and len(r.pairs) == 1 and not r.parent_conditions
    }


def arrays(db: duckdb.DuckDBPyConnection, position: str) -> None:
    """Flattened arrays numbering their elements from 0, one of them of one parent's 3
    elements: its positions, unique, are every other array's."""
    for name, parents, size in (("managed", 1, 3), ("uploads", 400, 3), ("tags", 300, 2)):
        db.execute(
            f"CREATE TABLE tpch.{name} AS SELECT 'r{name}' || (p * 10 + i) AS _record_id, "
            f"'p{name}' || p AS _parent_id, i AS {position}, 'v' || ((p + i) % 7) AS value "
            f"FROM range(1, {parents + 1}) a(p), range(0, {size}) b(i)"
        )


def test_two_element_positions_are_never_joined_plainly():
    # Arrays' _index must not join to that of an array of one parent.
    # The importer's position, or the source's own of an element, alike.
    for position in ("_index", "itemIndex"):
        db = duckdb.connect()
        db.execute("CREATE SCHEMA tpch")
        arrays(db, position)
        assert not [j for j in plain_joins(db) if j[1] == j[3] == position], position


def test_a_column_numbered_as_a_position_outside_an_array_is_judged_as_any():
    # A pick's slot, of the slots numbered 0..2: a reference, named and numbered alike.
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.slots AS SELECT i AS slot_idx, 'slot ' || i AS label "
        "FROM range(0, 3) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.picks AS SELECT p AS pick_id, p % 3 AS slot_idx FROM range(1, 2001) t(p)"
    )
    assert ("tpch.picks", "slot_idx", "tpch.slots", "slot_idx") in plain_joins(db)


def test_element_position_reads_a_position_by_its_numbers_not_its_name():
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.t AS SELECT 'p' || (i % 40) AS _parent_id, i % 5 AS itemIndex, "
        "1 + i % 5 AS ordinal, 100 + i % 5 AS pos, i % 5 AS battery_level, i AS _index "
        "FROM range(0, 200) t(i)"
    )
    [table] = linkbench.profiles(db)
    columns = {c.name: c for c in candidate_columns([table])}
    inside = frozenset({"tpch.t"})
    assert element_position(columns["itemIndex"], inside)
    assert element_position(columns["ordinal"], inside)
    assert element_position(columns["_index"]) and not element_position(columns["ordinal"])
    # Counted from 100, or named for something else, it is no position.
    # Counted from 100 it is no position; one counted from 0 is read as one by its
    # numbers, whatever its name.
    assert not element_position(columns["pos"], inside)
    assert element_position(columns["battery_level"], inside)


def test_a_code_unique_among_a_few_groups_only_is_no_code_of_one():
    # Each user's state per service and region (no identifiers of its own): the common
    # services list a region per user, many times over; one rare service, two users, one
    # region each. Its regions are no code list of that service.
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    regions = "ARRAY['EU', 'US', 'KR', 'JP']"
    db.execute(
        "CREATE TABLE tpch.user_states AS SELECT s AS service, "
        f"{regions}[1 + (u % 4)] AS region, CASE WHEN u % 3 = 0 THEN 'Blocked' ELSE 'Active' "
        "END AS state FROM (VALUES ('SVC_A'), ('SVC_B'), ('SVC_C'), ('SVC_D')) v(s), "
        "range(1, 41) t(u) UNION ALL SELECT 'SVC_RARE', 'EU', 'Active' UNION ALL "
        "SELECT 'SVC_RARE', 'US', 'Active'"
    )
    db.execute(
        "CREATE TABLE tpch.user_region AS SELECT u AS user_no, "
        "CASE WHEN u % 2 = 0 THEN 'EU' ELSE 'US' END AS value FROM range(1, 3001) t(u)"
    )
    assert scoped(db) == []
