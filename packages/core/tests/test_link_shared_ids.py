"""One id space many tables share: a business entity's id is the key of vendors, people
and stores alike, and of their addresses (one row an address type).

2026-10-21 (the purchasing test project's v2): a purchase order's vendor_id joined the
addresses of address type 3, not the vendor. Its catalog comment named the vendor
("Foreign key to Vendor.BusinessEntityID."), but as the source system writes names,
CamelCase, where the warehouse copy wrote vendor.business_entity_id. Synthetic tables of
that shape, run offline in DuckDB (linkbench's emulation of the link stage's reads).
"""

import sys
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import linkbench

from core.analysis import link
from core.analysis.link_declared import commented_candidates, referred
from core.analysis.link_relationships import (
    PARENT_NAMED_ELSEWHERE,
    PARENTS_ALIKE,
    Pair,
    Relationship,
    one_parent_per_column,
)
from core.analysis.profile import ColumnProfile, TableProfile
from core.sources.catalog import Catalog, Column, Table

COMMENT = "Vendor with whom the purchase order is placed. Foreign key to Vendor.BusinessEntityID."


def entities(*, vendor_table: str = "vendor", order_column: str = "vendor_id"):
    """Business entities 1..600: people 1..400, stores 401..500, vendors 501..600, each
    entity's addresses (types 1 to 3, type 3 for every vendor), and 4,000 purchase
    orders of 85 vendors."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.business_entity AS SELECT CAST(i AS INTEGER) AS business_entity_id, "
        "'g' || i AS row_guid FROM range(1, 601) t(i)"
    )
    for name, low, high in (("person", 1, 400), ("store", 401, 500), (vendor_table, 501, 600)):
        db.execute(
            f"CREATE TABLE tpch.{name} AS SELECT CAST(i AS INTEGER) AS business_entity_id, "
            f"'{name} ' || i AS name FROM range({low}, {high + 1}) t(i)"
        )
    db.execute(
        "CREATE TABLE tpch.business_entity_address AS SELECT CAST(i AS INTEGER) AS "
        "business_entity_id, CAST(t AS INTEGER) AS address_type_id, "
        "CAST(i * 10 + t AS INTEGER) AS address_id FROM range(1, 601) a(i), range(1, 4) b(t) "
        "WHERE t = 3 AND i > 500 OR t < 3 AND i % (t + 1) = 0"
    )
    db.execute(
        f"CREATE TABLE tpch.purchase_order_header AS SELECT o AS purchase_order_id, "
        f"CAST(501 + (hash(o, 'v') % 85) AS INTEGER) AS {order_column} "
        "FROM range(1, 4001) t(o)"
    )
    return db


def linked(db, comments: dict[tuple[str, str], str]):
    profiles = linkbench.profiles(db)
    catalog = Catalog(
        captured_at=datetime.now(UTC),
        databases=["tpch"],
        tables=[
            Table(
                database=p.database,
                name=p.table,
                columns=[
                    Column(
                        name=c.name, type=c.type, description=comments.get((p.table, c.name), "")
                    )
                    for c in p.columns
                ],
            )
            for p in profiles
        ],
    )
    provided = commented_candidates(catalog.tables, profiles)
    return link.discover(profiles, {}, linkbench.querier(db), provided=provided), provided


def of_order(result, column: str = "vendor_id") -> list[tuple[str, str, str, list, float]]:
    return sorted(
        (
            r.status,
            r.parent_table.split(".")[1],
            r.pairs[0].parent,
            [(c.column, c.value) for c in r.parent_conditions],
            round(r.measurement.child_containment, 3) if r.measurement else 0.0,
        )
        for r in result.relationships
        if r.child_table == "tpch.purchase_order_header"
        and r.pairs[0].child == column
        and r.status == "join"
    )


@pytest.mark.parametrize("vendor_table", ["vendor", "purchasing_vendor"])
def test_a_camel_case_comment_names_the_snake_case_vendor_among_four_holders_of_its_id(
    vendor_table,
):
    # The order's column named for nothing the parents are: the comment alone points.
    comments = {("purchase_order_header", "supplier_ref"): COMMENT}
    result, provided = linked(
        entities(vendor_table=vendor_table, order_column="supplier_ref"), comments
    )
    assert [(r.parent_table, r.pairs) for r in provided] == [
        (f"tpch.{vendor_table}", [Pair(child="supplier_ref", parent="business_entity_id")])
    ]
    assert of_order(result, "supplier_ref") == [
        ("join", vendor_table, "business_entity_id", [], 1.0)
    ]


def test_without_a_comment_the_parent_the_columns_name_points_at_is_the_vendor():
    result, provided = linked(entities(), {})
    assert provided == []
    assert of_order(result) == [("join", "vendor", "business_entity_id", [], 1.0)]


def test_comments_are_read_as_the_source_writes_names():
    assert referred(COMMENT) == (None, "Vendor", "BusinessEntityID")
    assert referred("Foreign key to StateProvince table.") == (None, "StateProvince", None)
    assert referred("Foreign key to Purchasing.Vendor.BusinessEntityID") == (
        "Purchasing",
        "Vendor",
        "BusinessEntityID",
    )

    def profile(table: str, *names: str) -> TableProfile:
        return TableProfile(
            database="aw",
            table=table,
            status="profiled",
            columns=[
                ColumnProfile(
                    name=n, type="int", non_null=1, distinct=1, values_complete=True, values=[]
                )
                for n in names
            ],
        )

    profiles = [
        profile("address", "address_id", "state_province_id"),
        profile("state_province", "state_province_id"),
        profile("shift", "shift_id"),
        profile("sales_territory", "territory_id"),
        profile("employee_history", "shift_id", "territory_id"),
    ]

    def proposed(table: str, column: str, comment: str) -> list[tuple[str, str]]:
        found = commented_candidates(
            [
                Table(
                    database="aw",
                    name=table,
                    columns=[Column(name=column, type="int", description=comment)],
                )
            ],
            profiles,
        )
        return [(r.parent_table, r.pairs[0].parent) for r in found]

    # A table alone: its key of the child's name.
    assert proposed("address", "state_province_id", "Foreign key to StateProvince table") == [
        ("aw.state_province", "state_province_id")
    ]
    # The table's name before a bare ID (Shift.Shift.ID); a key the copy renamed
    # (SalesTerritoryID as territory_id) by the child's own name.
    assert proposed("employee_history", "shift_id", "Foreign key to Shift.Shift.ID.") == [
        ("aw.shift", "shift_id")
    ]
    assert proposed(
        "employee_history", "territory_id", "Foreign key to SalesTerritory.SalesTerritoryID."
    ) == [("aw.sales_territory", "territory_id")]
    assert (
        proposed("employee_history", "territory_id", "Customer purchase order number reference.")
        == []
    )


def test_one_column_joined_to_several_parents_keeps_the_declared_or_named_and_no_guess():
    def rel(child: str, parent: str, key: str) -> Relationship:
        return Relationship(
            child_table="db.orders",
            parent_table=f"db.{parent}",
            pairs=[Pair(child=child, parent=key)],
            evidence=[],
            status="join",
            cardinality="N:1",
        )

    # Declared wins over a parent the name points at.
    declared = rel("vendor_id", "business_entity", "business_entity_id")
    rels = [rel("vendor_id", "vendor", "business_entity_id"), declared]
    one_parent_per_column(rels, [], frozenset({"id"}), [declared.model_copy()])
    assert [(r.status, r.why) for r in rels] == [
        ("shared_domain", PARENT_NAMED_ELSEWHERE),
        ("join", ""),
    ]
    # Named for none of them: none picked.
    rels = [
        rel("reference_id", "sales_order", "sales_order_id"),
        rel("reference_id", "work_order", "work_order_id"),
    ]
    one_parent_per_column(rels, [], frozenset({"id"}))
    assert {(r.status, r.why) for r in rels} == {("shared_domain", PARENTS_ALIKE)}


def test_a_schema_the_comment_names_beats_a_table_of_the_bare_name():
    """Purchasing.Vendor names purchasing_vendor, the orders' vendors, not a vendor table
    beside it of other entities (whose ids the orders do not hold: a wrong pick joins
    nothing)."""
    db = entities(vendor_table="purchasing_vendor", order_column="supplier_ref")
    db.execute(
        "CREATE TABLE tpch.vendor AS SELECT CAST(i AS INTEGER) AS business_entity_id, "
        "'other ' || i AS name FROM range(1001, 1101) t(i)"
    )
    comment = "Foreign key to Purchasing.Vendor.BusinessEntityID."
    result, provided = linked(db, {("purchase_order_header", "supplier_ref"): comment})
    assert [r.parent_table for r in provided] == ["tpch.purchasing_vendor"]
    assert of_order(result, "supplier_ref") == [
        ("join", "purchasing_vendor", "business_entity_id", [], 1.0)
    ]
    # Unqualified, the bare name is the table named.
    result, provided = linked(
        db, {("purchase_order_header", "supplier_ref"): "Foreign key to Vendor.BusinessEntityID."}
    )
    assert [r.parent_table for r in provided] == ["tpch.vendor"]
