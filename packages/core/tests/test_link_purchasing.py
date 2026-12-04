"""A purchasing schema's small tables are not code dictionaries of its keys and amounts.

On a purchasing test project, every table of 20,000 rows or fewer was read for
code groups. A purchase order's vendor_id took "the codes of address type 3" of the
vendor table as its code domain, which a vendor's name was then read through (blank),
and a stock movement's quantity became the codes of an order line's first line. Here,
synthetic tables of that shape, run offline in DuckDB (linkbench's emulation of the
link stage's reads).
"""

import sys
from datetime import UTC, datetime
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parent))
import linkbench

from core.analysis import link
from core.analysis.link_declared import commented_candidates, referred
from core.analysis.link_dictionaries import (
    audit_stamp,
    counts_quantities,
    fixed_values,
    is_dictionary,
    measure_named,
    plain_keys_over_groups,
    records_events,
)
from core.analysis.link_relationships import Condition, Pair, Relationship
from core.analysis.profile import ColumnProfile, TableProfile, ValueCount
from core.knowledge.assemble import assemble
from core.sources.catalog import Catalog, Column, Table

VENDORS = 400


def purchasing(*, vendor_key: str = "supplier_code", order_lines_stamped: bool = True):
    """A vendor master (its own key, a name, an address type of 1 to 3), purchase orders
    naming 60 of its vendors (all of address type 1), the orders' lines and a history of
    stock movements, whose quantities are numbers the orders' ids hold too."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        f"CREATE TABLE tpch.vendor AS SELECT 100000 + i AS {vendor_key}, "
        "'Vendor ' || i AS vendor_name, CAST(1 + i % 3 AS BIGINT) AS address_type, "
        f"'city' || (i % 40) AS city FROM range(1, {VENDORS + 1}) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.purchase_order AS SELECT i AS po_id, "
        "100000 + 3 * (1 + (hash(i, 'v') % 60)::BIGINT) AS vendor_id, "
        "TIMESTAMP '2026-01-01 08:00:00' + INTERVAL (i * 37) MINUTE AS ordered_at "
        "FROM range(1, 3001) t(i)"
    )
    stamp = (
        ", TIMESTAMP '2026-01-01 08:00:00' + INTERVAL (o * 37) MINUTE AS ordered_at"
        if order_lines_stamped
        else ""
    )
    db.execute(
        "CREATE TABLE tpch.po_line AS SELECT o AS po_id, n AS line_no, "
        f"CAST(10 * (1 + hash(o, n) % 9) AS BIGINT) AS unit_cost{stamp} "
        "FROM range(1, 3001) a(o), range(1, 4) b(n) WHERE n <= 1 + hash(o, 'l') % 3"
    )
    quantities = "[1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000]"
    db.execute(
        "CREATE TABLE tpch.stock_movement AS SELECT i AS movement_id, "
        f"CAST({quantities}[1 + (hash(i, 'q') % 13)::BIGINT] AS BIGINT) AS quantity, "
        "TIMESTAMP '2026-01-02 08:00:00' + INTERVAL (i * 7) MINUTE AS moved_at "
        "FROM range(1, 30001) t(i)"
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


def linked(db, comments: dict[tuple[str, str], str] | None = None):
    profiles = linkbench.profiles(db)
    catalog = catalog_of(profiles, comments or {})
    provided = commented_candidates(catalog.tables, profiles)
    result = link.discover(
        profiles, {}, linkbench.querier(db), provided=provided, directed=provided
    )
    return result, profiles, catalog


def grouped(result) -> list[tuple[str, str, str]]:
    return [
        (r.child_table, r.pairs[0].child, r.parent_table)
        for r in result.relationships
        if r.parent_conditions
    ]


def test_a_vendor_id_is_no_code_of_one_address_type_and_its_foreign_key_comment_joins_it():
    # The vendor table's own key is no list of codes. The order's column is named after
    # the vendor table (vendor_id), its key under a name of its own: joined plainly.
    result, _, _ = linked(purchasing())
    assert grouped(result) == []
    assert [
        (r.pairs, r.parent_conditions)
        for r in result.relationships
        if r.status == "join" and r.parent_table == "tpch.vendor"
    ] == [([Pair(child="vendor_id", parent="supplier_code")], [])]
    # Named for nothing (supplier_ref): values alone do not join numbers counted from one.
    db = purchasing()
    db.execute("ALTER TABLE tpch.purchase_order RENAME COLUMN vendor_id TO supplier_ref")
    result, _, _ = linked(db)
    assert grouped(result) == []
    assert not any(
        r.status == "join" and r.parent_table == "tpch.vendor" for r in result.relationships
    )

    # The catalog's comment names the key: proposed, measured, joined plainly.
    comment = {("purchase_order", "vendor_id"): "Foreign key to vendor.supplier_code"}
    result, profiles, catalog = linked(purchasing(), comment)
    [join] = [r for r in result.relationships if r.parent_table == "tpch.vendor"]
    assert (join.status, join.cardinality, join.parent_conditions) == ("join", "N:1", [])
    assert join.pairs == [Pair(child="vendor_id", parent="supplier_code")]
    assert grouped(result) == []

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
    assert snapshot.code_domains == []
    [orders] = [t for t in snapshot.tables if t.name == "purchase_order"]
    assert next(c for c in orders.columns if c.name == "vendor_id").code_domain is None
    [vendor_join] = [j for j in snapshot.joins if j.parent_table == "tpch.vendor"]
    [(child, parent)] = vendor_join.pairs
    # Every order's vendor is named through the join.
    db = purchasing()
    unnamed = db.execute(
        "SELECT count(*) FROM tpch.purchase_order o LEFT JOIN tpch.vendor v "
        f"ON o.{child} = v.{parent} WHERE v.vendor_name IS NULL"
    ).fetchone()[0]
    assert unnamed == 0


def test_a_plain_foreign_key_beats_a_group_of_another_table_holding_the_same_values():
    # Named alike, the vendor's key joins on its values; a site table listing each
    # vendor once per address type would take the column as the codes of a type.
    db = purchasing(vendor_key="vendor_id")
    db.execute(
        "CREATE TABLE tpch.vendor_site AS SELECT 100000 + v AS vendor_id, t AS address_type, "
        "'site ' || v || '-' || t AS site_name FROM range(1, 401) a(v), range(1, 4) b(t) "
        "WHERE t = 1 OR v % 2 = 0"
    )
    result, _, _ = linked(db)
    joins = {
        (r.child_table, r.pairs[0].child, r.parent_table)
        for r in result.relationships
        if r.status == "join" and not r.parent_conditions
    }
    assert ("tpch.purchase_order", "vendor_id", "tpch.vendor") in joins
    assert ("tpch.purchase_order", "vendor_id") not in {(c, n) for c, n, _ in grouped(result)}


def test_plain_keys_over_groups_keeps_a_group_where_no_plain_join_stands():
    def rel(parent, *, status="join", conditions=()):
        return Relationship(
            child_table="db.order",
            parent_table=parent,
            pairs=[Pair(child="vendor_id", parent="vendor_id")],
            evidence=[],
            status=status,
            cardinality="N:1",
            parent_conditions=[Condition(column="address_type", value=v) for v in conditions],
        )

    group = rel("db.site", conditions=["3"])
    assert plain_keys_over_groups([rel("db.vendor"), group]) == [rel("db.vendor")]
    # Left unconfirmed (no join), the plain one beats nothing.
    unconfirmed = rel("db.vendor", status="shared_domain")
    assert plain_keys_over_groups([unconfirmed, group]) == [unconfirmed, group]


def test_a_quantity_is_never_the_codes_of_an_order_lines_first_line():
    # Unstamped, the order lines are read whole for groups: line 1 numbers every order
    # once, and the movements' quantities are among those numbers.
    db = purchasing(order_lines_stamped=False)
    result, _, _ = linked(db)
    assert "tpch.po_line" in result.dictionary_rows
    assert not any(column == "quantity" for _, column, _ in grouped(result))
    assert not any(
        r.status == "join" and any(p.child == "quantity" for p in r.pairs)
        for r in result.relationships
    )
    assert counts_quantities(["1", "25", "1000"])
    assert not counts_quantities(["10001", "10002", "99999"])
    assert not counts_quantities(["1", "2", "12"])  # short numbers: another rule's
    assert not counts_quantities(["A1", "1000"])


def test_tables_of_events_are_no_dictionaries_however_few_their_rows():
    profiles = {p.table: p for p in linkbench.profiles(purchasing())}
    assert records_events(profiles["purchase_order"]) and records_events(profiles["po_line"])
    assert not is_dictionary(profiles["po_line"]) and not is_dictionary(profiles["purchase_order"])
    assert is_dictionary(profiles["vendor"]) and not records_events(profiles["vendor"])

    def codes(rows: int, stamps: int) -> TableProfile:
        return TableProfile(
            database="db",
            table="codes",
            status="profiled",
            partition_rows=rows,
            sample_rows=rows,
            columns=[
                ColumnProfile(
                    name="updated_at",
                    type="timestamp",
                    non_null=rows,
                    distinct=stamps,
                    values_complete=False,
                    values=[
                        ValueCount(value=f"2026-01-{1 + d % 28:02} 0{d % 10}:00:00", count=1)
                        for d in range(min(stamps, 250))
                    ],
                )
            ],
        )

    # A code list loaded at once, or edited now and then, stamps few moments.
    assert not records_events(codes(5000, 40))
    assert not records_events(codes(5000, 300))
    assert not records_events(codes(5000, 900))  # a moment for under a quarter of its rows
    assert not records_events(codes(800, 800))  # too few rows to be a log
    assert records_events(codes(5000, 1500))


def test_column_comments_naming_a_key_are_read_in_their_usual_forms():
    said = {
        "Foreign key to vendor.vendor_id": (None, "vendor", "vendor_id"),
        "FK to purch.vendor.vendor_id": ("purch", "vendor", "vendor_id"),
        "fk -> vendor.vendor_id": (None, "vendor", "vendor_id"),
        "references vendor(vendor_id)": (None, "vendor", "vendor_id"),
        "References: purch.vendor ( vendor_id )": ("purch", "vendor", "vendor_id"),
        "구매처 (vendor.vendor_id 참조)": (None, "vendor", "vendor_id"),
        "vendor.vendor_id를 참조": (None, "vendor", "vendor_id"),
        # Named as the schema writes it, whatever words are around it, in any language.
        "仕入先: vendor.vendor_id": (None, "vendor", "vendor_id"),
        "same as vendor(vendor_id)": (None, "vendor", "vendor_id"),
    }
    for comment, expected in said.items():
        assert referred(comment) == expected, comment
    for comment in ("the vendor's name", "refers to the vendor master", "version 1.2", ""):
        assert referred(comment) is None, comment


def test_a_comment_proposes_one_candidate_only_toward_a_table_it_names_unambiguously():
    def profile(database: str, table: str, *columns: tuple[str, str]) -> TableProfile:
        return TableProfile(
            database=database,
            table=table,
            status="profiled",
            columns=[
                ColumnProfile(
                    name=n, type=t, non_null=1, distinct=1, values_complete=True, values=[]
                )
                for n, t in columns
            ],
        )

    order = profile("buy", "orders", ("vendor_id", "bigint"), ("note", "string"))
    profiles = [
        order,
        profile("buy", "vendor", ("Vendor_ID", "bigint")),
        profile("other", "vendor", ("vendor_id", "bigint")),
        profile("x", "site", ("vendor_id", "bigint")),
        profile("y", "site", ("vendor_id", "bigint")),
    ]

    def proposed(comment: str, column: str = "vendor_id"):
        table = Table(
            database="buy",
            name="orders",
            columns=[
                Column(name=c.name, type=c.type, description=comment if c.name == column else "")
                for c in order.columns
            ],
        )
        return [
            (r.child_table, r.pairs[0].child, r.parent_table, r.pairs[0].parent)
            for r in commented_candidates([table], profiles)
        ]

    # The commented table's own database first; the column as the parent writes it.
    assert proposed("FK to vendor.vendor_id") == [
        ("buy.orders", "vendor_id", "buy.vendor", "Vendor_ID")
    ]
    assert proposed("FK to other.vendor.vendor_id") == [
        ("buy.orders", "vendor_id", "other.vendor", "vendor_id")
    ]
    assert proposed("FK to site.vendor_id") == []  # two databases' site: which is not said
    # A column the parent does not have: no declaration, rather than a guess of one.
    assert proposed("FK to vendor.missing") == []
    assert proposed("FK to vendor.missing", column="note") == []
    assert proposed("FK to vendor.vendor_id", column="note") == []  # text beside numbers


def test_a_code_domain_naming_none_of_its_codes_nor_listing_them_is_not_made():
    dictionary = TableProfile(
        database="db",
        table="groups",
        status="profiled",
        partition_rows=6,
        sample_rows=6,
        columns=[
            ColumnProfile(
                name=name,
                type="bigint",
                non_null=6,
                distinct=3,
                values_complete=True,
                values=[ValueCount(value=str(v), count=2) for v in values],
            )
            for name, values in (("kind", [1, 2, 3]), ("code", [10001, 10002, 10003]))
        ],
    )
    child = TableProfile(database="db", table="fact", status="profiled", columns=[])
    rel = Relationship(
        child_table="db.fact",
        parent_table="db.groups",
        pairs=[Pair(child="code", parent="code")],
        evidence=[],
        status="join",
        cardinality="N:1",
        parent_conditions=[Condition(column="kind", value="1")],
    )
    profiles = {"db.groups": dictionary, "db.fact": child}
    catalog = Catalog(
        captured_at=datetime.now(UTC),
        databases=["db"],
        tables=[
            Table(database="db", name="groups", columns=[Column(name="kind", type="bigint")]),
            Table(database="db", name="fact", columns=[Column(name="code", type="bigint")]),
        ],
    )
    snapshot = assemble(
        project_id="p",
        version=1,
        source_id="s",
        run_id="r",
        catalog=catalog,
        profiles=profiles,
        relationships=[rel],
        interpretations={},
        dictionary_rows={"db.groups": [["1", "10001"], ["1", "10002"]]},
    )
    assert snapshot.code_domains == []
    assert [j.parent_conditions for j in snapshot.joins] == [[("kind", "1")]]
    [fact] = [t for t in snapshot.tables if t.name == "fact"]
    assert fact.columns[0].code_domain is None


def games_items(*, games_bought: int, others: int = 0, repeated: tuple[int, int] | None = None):
    """Items numbered 1..1500 in each of four games (keyed by game and item, a name for
    each), and purchases of 200 of them, of one game or of all four, with a quantity
    and the coins paid (numbers the item ids hold too). `others`: of one game's, the
    last purchases of game 3 instead, too few for a sample to see. `repeated`: (game,
    item) listed twice among the items."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.item AS SELECT CAST(g AS BIGINT) AS game_id, CAST(i AS BIGINT) "
        "AS item_id, 'item ' || g || '-' || i AS item_name "
        "FROM range(1, 5) a(g), range(1, 1501) b(i)"
    )
    if repeated:
        db.execute(f"INSERT INTO tpch.item VALUES ({repeated[0]}, {repeated[1]}, 'again')")
    game = (
        f"CASE WHEN p > {20000 - others} THEN 3 ELSE 2 END"
        if games_bought == 1
        else f"1 + hash(p, 'g') % {games_bought}"
    )
    quantities = "[1, 2, 5, 10, 20, 50, 100, 200, 500, 1000]"
    db.execute(
        f"CREATE TABLE tpch.purchase AS SELECT p AS purchase_id, CAST({game} AS BIGINT) "
        "AS game_id, CAST(1 + (hash(p, 'i') % 200) * 7 AS BIGINT) AS item_id, "
        f"CAST({quantities}[1 + (hash(p, 'q') % 10)::BIGINT] AS BIGINT) AS item_qty, "
        "CAST(1 + (hash(p, 'c') % 200) * 7 AS BIGINT) AS paid_amount, "
        "TIMESTAMP '2026-01-01' + INTERVAL (p) MINUTE AS bought_at FROM range(1, 20001) t(p)"
    )
    return db


def test_item_ids_repeated_per_game_join_the_items_of_the_game_the_purchases_hold():
    # One game's purchases (game_id 2 alone): the items of game 2, though every game
    # numbers its items 1..N alike and the ids are of every width.
    result, _, _ = linked(games_items(games_bought=1))
    [scoped] = [r for r in result.relationships if r.parent_conditions]
    assert (scoped.status, scoped.pairs, scoped.parent_conditions) == (
        "join",
        [Pair(child="item_id", parent="item_id")],
        [Condition(column="game_id", value="2", data_type="bigint")],
    )
    assert result.ambiguous_domains == []
    # Columns named for a quantity or an amount are never items, whatever game their
    # table holds, even where their numbers are the game's item ids.
    assert not any(
        p.child in ("item_qty", "paid_amount") for r in result.relationships for p in r.pairs
    )
    # Every game's purchases: the game and the item together.
    result, _, _ = linked(games_items(games_bought=4))
    joins = [
        sorted((p.child, p.parent) for p in r.pairs)
        for r in result.relationships
        if r.status == "join" and r.parent_table == "tpch.item"
    ]
    assert joins == [[("game_id", "game_id"), ("item_id", "item_id")]]


def test_a_large_code_list_stamped_row_by_row_is_still_a_dictionary():
    """5,000 codes of 50 groups, each row stamped when written (created_at): a list, its
    groups read; a table of the same stamps under a name of its own is events."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.common_code AS SELECT 'G' || g AS group_cd, 'C' || c AS code, "
        "'name ' || g || '-' || c AS code_name, TIMESTAMP '2020-01-01' + "
        "INTERVAL (g * 100 + c) HOUR AS created_at FROM range(1, 51) a(g), range(1, 101) b(c)"
    )
    db.execute(
        "CREATE TABLE tpch.member AS SELECT m AS member_id, 'C' || (1 + m % 7) AS grade_cd, "
        "'G7' AS code_group FROM range(1, 20001) t(m)"
    )
    profiles = {p.table: p for p in linkbench.profiles(db)}
    assert is_dictionary(profiles["common_code"])
    result, _, _ = linked(db)
    [scoped] = [r for r in result.relationships if r.parent_conditions]
    assert scoped.pairs == [Pair(child="grade_cd", parent="code")]
    assert [c.column for c in scoped.parent_conditions] == ["group_cd"]

    db.execute("ALTER TABLE tpch.common_code RENAME COLUMN created_at TO shipped_at")
    assert records_events(next(p for p in linkbench.profiles(db) if p.table == "common_code"))
    assert audit_stamp("created_at") and audit_stamp("upd_dttm") and audit_stamp("REG_DT")
    assert audit_stamp("lastModifiedAt") and not audit_stamp("ordered_at")
    assert measure_named("item_qty") and measure_named("구매수량") and not measure_named("item_id")


def test_a_column_is_one_value_only_as_the_whole_table_holds_it_not_as_its_sample():
    db = games_items(games_bought=1, others=3)
    purchase = next(p for p in linkbench.profiles(db) if p.table == "purchase")
    game = next(c for c in purchase.columns if c.name == "game_id")
    assert purchase.sample_percent < 100 and game.distinct == 1  # the sample saw game 2
    result, _, _ = linked(db)
    assert [r for r in result.relationships if r.parent_conditions] == []
    # Offline, nothing measured: a sample is no evidence of the whole.
    assert fixed_values([purchase]) == {}
    whole = purchase.model_copy(update={"sample_percent": 100.0, "sample_rows": 20000})
    assert fixed_values([whole]) == {"tpch.purchase": {"game_id": "2"}}


def test_a_key_repeated_in_the_parent_within_its_scope_or_as_a_pair_is_said_or_not_joined():
    # The pair (game 3, item 8) twice among 6,000: a near-unique key
    # (link_relationships.near_unique), joined N:1 on the pair and said so by
    # its one repeated key; no join on a part of it.
    result, _, _ = linked(games_items(games_bought=4, repeated=(3, 8)))
    to_items = [r for r in result.relationships if r.parent_table == "tpch.item"]
    joined = [r for r in to_items if r.status == "join"]
    assert [sorted(p.child for p in r.pairs) for r in joined] == [["game_id", "item_id"]]
    [near] = joined
    assert near.cardinality == "N:1" and near.measurement.parent_duplicate_keys == 1
    # Item 8 twice in game 2: one game's purchases do not take game 2's items.
    result, _, _ = linked(games_items(games_bought=1, repeated=(2, 8)))
    assert not any(
        r.status == "join" and r.parent_table == "tpch.item" for r in result.relationships
    )


def test_a_large_code_list_dated_by_when_each_code_applies_is_still_a_dictionary():
    """5,000 codes of 120 groups, each with the date it applies from (700 dates): codes
    by when they apply, no log of them."""
    rows = 5000

    def col(name: str, kind: str, distinct: int, values: list[str]) -> ColumnProfile:
        return ColumnProfile(
            name=name,
            type=kind,
            non_null=rows,
            distinct=distinct,
            values_complete=False,
            values=[ValueCount(value=v, count=1) for v in values],
        )

    def code_list(dated: str, moments: int = 700) -> TableProfile:
        return TableProfile(
            database="db",
            table="tb_code",
            status="profiled",
            partition_rows=rows,
            sample_rows=rows,
            columns=[
                col("grp_cd", "string", 120, [f"G{i:03}" for i in range(120)]),
                col("cd", "string", 900, [f"{i:04}" for i in range(250)]),
                col("cd_nm", "string", 4800, [f"name {i}" for i in range(250)]),
                col(
                    dated,
                    "date",
                    moments,
                    [f"20{10 + i % 15}-{1 + i % 12:02}-{1 + i % 28:02}" for i in range(250)],
                ),
            ],
        )

    for dated in ("valid_from", "effective_date", "apply_dt", "적용일자"):
        assert not records_events(code_list(dated)), dated
        assert is_dictionary(code_list(dated)), dated
        # Even a date for most rows: when a code applies is no moment of an event.
        assert not records_events(code_list(dated, moments=3000)), dated
    # A moment for most rows under a name of its own: a log.
    assert records_events(code_list("logged_at", moments=3000))
