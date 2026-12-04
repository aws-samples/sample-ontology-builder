"""One id space many tables share: a business entity's id is the key of vendors, people
and stores alike, and of their addresses (one row an address type).

On a purchasing test project, a purchase order's vendor_id joined the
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
from core.analysis.link_declared import commented_candidates, named_words, readings, referred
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


def catalog_of(profiles: list[TableProfile], comments: dict[tuple[str, str], str]) -> Catalog:
    return Catalog(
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


def linked(db, comments: dict[tuple[str, str], str]):
    profiles = linkbench.profiles(db)
    catalog = catalog_of(profiles, comments)
    provided = commented_candidates(catalog.tables, profiles)
    return link.discover(
        profiles, {}, linkbench.querier(db), provided=provided, directed=provided
    ), provided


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
    # A table named alone is a word of the comment, read as a table only where the schema
    # holds one of that name (commented_candidates).
    assert "StateProvince" in named_words("Foreign key to StateProvince table.")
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
    # The table's name before a bare ID (Shift.Shift.ID). A key the copy renamed
    # (SalesTerritoryID as territory_id) is no declaration: the child's own name in the
    # table is a guess (store_sales.vendor_id for Sales.Vendor).
    assert proposed("employee_history", "shift_id", "Foreign key to Shift.Shift.ID.") == [
        ("aw.shift", "shift_id")
    ]
    assert (
        proposed(
            "employee_history", "territory_id", "Foreign key to SalesTerritory.SalesTerritoryID."
        )
        == []
    )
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


def order_lines(db) -> None:
    """Each order's one to three lines (an amount and a rejected quantity), and work
    orders numbered 1..9,000: ids every line's order id is among, of another table."""
    db.execute(
        "CREATE TABLE tpch.purchase_order_detail AS SELECT o AS purchase_order_id, "
        "CAST(o * 10 + n AS INTEGER) AS purchase_order_detail_id, "
        "CAST(1 + hash(o, n) % 500 AS DOUBLE) AS line_total, "
        "CAST(hash(o, n, 'r') % 4 AS INTEGER) AS rejected_qty "
        "FROM range(1, 4001) a(o), range(1, 4) b(n) WHERE n <= 1 + hash(o, 'l') % 3"
    )
    db.execute(
        "CREATE TABLE tpch.work_order AS SELECT CAST(i AS INTEGER) AS work_order_id, "
        "CAST(i % 7 AS INTEGER) AS scrapped_qty FROM range(1, 9001) t(i)"
    )


def test_an_order_line_reaches_its_vendor_through_its_order_and_is_summed_by_vendor():
    """Two hops: purchase_order_detail -> purchase_order_header -> vendor, keys named as
    the copy writes them and commented as the source does. Joining the header's vendor_id
    to the addresses of type 3 and the lines' order id to the work orders too left no chain
    of N:1 joins from a line to a vendor, so a sum of lines by vendor (or rejected quantity
    by vendor) had no path."""
    from core.knowledge.assemble import assemble
    from core.query.plan import compile_plan
    from core.query.plan.resolve_tables import join_path
    from core.query.spec import Dimension, Measure, QuerySpec

    db = entities()
    order_lines(db)
    comments = {
        ("purchase_order_header", "vendor_id"): COMMENT,
        ("purchase_order_detail", "purchase_order_id"): (
            "Primary key. Foreign key to PurchaseOrderHeader.PurchaseOrderID."
        ),
    }
    profiles = linkbench.profiles(db)
    catalog = catalog_of(profiles, comments)
    result = link.discover(
        profiles,
        {},
        linkbench.querier(db),
        provided=(commented := commented_candidates(catalog.tables, profiles)),
        directed=commented,
    )
    lines = sorted(
        (r.pairs[0].child, r.parent_table, r.pairs[0].parent)
        for r in result.relationships
        if r.child_table == "tpch.purchase_order_detail" and r.status == "join"
    )
    assert lines == [("purchase_order_id", "tpch.purchase_order_header", "purchase_order_id")]
    assert of_order(result) == [("join", "vendor", "business_entity_id", [], 1.0)]

    snapshot = assemble(
        project_id="p",
        version=1,
        source_id="s",
        run_id="r",
        catalog=catalog,
        profiles={f"{p.database}.{p.table}": p for p in profiles},
        relationships=result.relationships,
        interpretations={},
        dictionary_rows=result.dictionary_rows,
    )
    detail, header, vendor = (
        next(t.id for t in snapshot.tables if t.name == name)
        for name in ("purchase_order_detail", "purchase_order_header", "vendor")
    )
    chain = join_path(snapshot, detail, vendor)
    assert [(j.child, j.parent.id, j.pairs) for j in chain] == [
        (detail, header, (("purchase_order_id", "purchase_order_id"),)),
        (header, vendor, (("vendor_id", "business_entity_id"),)),
    ]

    expected = dict(
        db.execute(
            "SELECT v.name, sum(d.line_total) FROM tpch.purchase_order_detail d "
            "JOIN tpch.purchase_order_header h USING (purchase_order_id) "
            "JOIN tpch.vendor v ON h.vendor_id = v.business_entity_id GROUP BY 1"
        ).fetchall()
    )
    by_vendor = QuerySpec(
        answerable=True,
        measures=[Measure(table=detail, aggregation="sum", column="line_total", label="amount")],
        dimensions=[Dimension(table=vendor, column="name", label="vendor")],
    )
    sql = compile_plan(snapshot, by_vendor).sql
    rows = db.execute(sql).fetchall()
    assert len(rows) == 85
    assert {r[0]: r[-1] for r in rows} == pytest.approx(expected)


def test_a_schema_table_named_alone_is_read_as_one_never_as_table_and_column():
    """ "FK to Purchasing.Vendor table" names the table purchasing_vendor, not a column
    Vendor of a table Purchasing; a schema no table is of ("Sales.Vendor") names none,
    not a table its name ends (store_sales) by the child's own column."""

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
        profile("purchasing_vendor", "vendor_id", "name"),
        profile("store_sales", "store_id", "vendor_id", "amount"),
        profile("purchase_order_header", "purchase_order_id", "vendor_id"),
    ]

    def proposed(comment: str) -> list[tuple[str, str]]:
        table = Table(
            database="aw",
            name="purchase_order_header",
            columns=[Column(name="vendor_id", type="int", description=comment)],
        )
        return [
            (r.parent_table, r.pairs[0].parent) for r in commented_candidates([table], profiles)
        ]

    # Read both ways; the schema says which it is (a purchasing table, no vendor column).
    assert ("Purchasing", "Vendor", None) in readings("Foreign key to Purchasing.Vendor table.")
    assert proposed("Foreign key to Purchasing.Vendor table.") == [
        ("aw.purchasing_vendor", "vendor_id")
    ]
    assert proposed("Foreign key to Sales.Vendor table.") == []
    assert proposed("FK to Sales.Vendor") == []
    # Two dotted names read both ways: schema.table where no table.column is.
    assert proposed("FK to Purchasing.Vendor") == [("aw.purchasing_vendor", "vendor_id")]


def test_a_comment_naming_a_column_its_table_lacks_proposes_a_peer_never_a_parent():
    """A key the copy renamed (SalesTerritoryID as territory_id): no declaration, but the
    child's column against the named table's column of its name, a peer measured on its
    values. A table the name only ends (store_sales for Sales) is not named."""
    from core.analysis.link_declared import commented_peers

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
        profile("sales_territory", "territory_id", "name"),
        profile("store_sales", "store_id", "vendor_id"),
        profile("customer", "customer_id", "territory_id", "vendor_id"),
    ]

    def tables(column: str, comment: str) -> list[Table]:
        return [
            Table(
                database="aw",
                name="customer",
                columns=[Column(name=column, type="int", description=comment)],
            )
        ]

    renamed = tables("territory_id", "Foreign key to SalesTerritory.SalesTerritoryID.")
    assert commented_candidates(renamed, profiles) == []
    assert [
        (r.child_table, r.pairs[0].child, r.parent_table, r.pairs[0].parent)
        for r in commented_peers(renamed, profiles)
    ] == [("aw.customer", "territory_id", "aw.sales_territory", "territory_id")]
    assert commented_peers(tables("vendor_id", "FK to Sales.Vendor"), profiles) == []
    # Declared: no peer beside it.
    declared = tables("territory_id", "Foreign key to SalesTerritory.TerritoryID.")
    assert len(commented_candidates(declared, profiles)) == 1
    assert commented_peers(declared, profiles) == []


def test_without_comments_an_order_line_joins_the_header_its_key_is_named_after():
    """As a CSV upload is read: no comments. The lines' purchase_order_id is among the
    work orders' ids too (1..9,000, a dense key of its own) and the header's; the header's
    key has the line's own name, so the header is its parent (the work orders were picked
    on 2026-11-27 for their key named after their table, and the header left unconfirmed:
    a line had no path to its order)."""
    db = entities()
    order_lines(db)
    profiles = linkbench.profiles(db)
    result = link.discover(profiles, {}, linkbench.querier(db))
    lines = sorted(
        (r.pairs[0].child, r.parent_table, r.pairs[0].parent)
        for r in result.relationships
        if r.child_table == "tpch.purchase_order_detail"
        and r.status == "join"
        and r.pairs[0].child == "purchase_order_id"
    )
    assert lines == [("purchase_order_id", "tpch.purchase_order_header", "purchase_order_id")]
