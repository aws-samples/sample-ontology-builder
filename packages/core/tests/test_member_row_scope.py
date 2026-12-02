"""A member's row scope (core.query.row_scope): the rows of each table a rule is of, the
rows of the tables referring to those by every join at once, the tables it cannot say whose
rows are out of view; held by the SQL that runs, whatever wrote it, and by the knowledge the
member sees."""

import pytest
from test_query_semantics import column, join, loaded, snapshot, table

from core.knowledge.model import ConceptBinding, KnowledgeSnapshot
from core.query.firewall import DataScope, visible
from core.query.row_scope import (
    Restriction,
    RowScope,
    fenced_tables,
    kept_values,
    restricted_sql,
    restrictions,
    rows_read,
    rows_stored,
    ruled_tables,
)

STORE = table("dvd.store", [column("store_id", "int", "identifier")], role="dimension")
STAFF = table(
    "dvd.staff",
    [column("staff_id", "int", "identifier"), column("store_id", "int", "identifier")],
    role="dimension",
)
FILM = table(
    "dvd.film",
    [column("film_id", "int", "identifier"), column("title", "string", "attribute")],
    "dimension",
)
INVENTORY = table(
    "dvd.inventory",
    [
        column("inventory_id", "int", "identifier"),
        column("store_id", "int", "identifier", values=["1", "2"]),
        column("film_id", "int", "identifier"),
    ],
    role="dimension",
)
RENTAL = table(
    "dvd.rental",
    [
        column("rental_id", "int", "identifier"),
        column("inventory_id", "int", "identifier"),
        column("staff_id", "int", "identifier"),
    ],
)
PAYMENT = table(
    "dvd.payment",
    [
        column("payment_id", "int", "identifier"),
        column("rental_id", "int", "identifier"),
        column("amount", "double", "measure"),
    ],
)
# Joined to a store's copy by two columns: which pair says whose it is, unsaid.
REVIEW = table(
    "dvd.review",
    [column("inventory_id", "int", "identifier"), column("film_id", "int", "identifier")],
)
# Two tables referring to each other below a ruled one: a loop.
LEFT = table(
    "dvd.left_side",
    [
        column("id", "int", "identifier"),
        column("right_id", "int", "identifier"),
        column("staff_id", "int", "identifier"),
    ],
)
RIGHT = table(
    "dvd.right_side", [column("id", "int", "identifier"), column("left_id", "int", "identifier")]
)

JOINS = [
    join("dvd.staff", "dvd.store", ("store_id", "store_id")),
    join("dvd.inventory", "dvd.store", ("store_id", "store_id")),
    join("dvd.inventory", "dvd.film", ("film_id", "film_id")),
    join("dvd.rental", "dvd.inventory", ("inventory_id", "inventory_id")),
    join("dvd.rental", "dvd.staff", ("staff_id", "staff_id")),
    join("dvd.payment", "dvd.rental", ("rental_id", "rental_id")),
    join("dvd.review", "dvd.inventory", ("inventory_id", "inventory_id"), ("film_id", "film_id")),
    join("dvd.left_side", "dvd.staff", ("staff_id", "staff_id")),
    join("dvd.left_side", "dvd.right_side", ("right_id", "id")),
    join("dvd.right_side", "dvd.left_side", ("left_id", "id")),
]


def _concepts(shot: KnowledgeSnapshot, *bindings: ConceptBinding) -> KnowledgeSnapshot:
    from core.knowledge.model import Concept

    store = Concept(name="store", label="Store", bindings=list(bindings))
    return shot.model_copy(update={"concepts": [store]})


DVD = _concepts(
    snapshot([STORE, STAFF, FILM, INVENTORY, RENTAL, PAYMENT, REVIEW, LEFT, RIGHT], JOINS),
    ConceptBinding(table="dvd.store", columns=["store_id"], identity=True),
    ConceptBinding(table="dvd.staff", columns=["store_id"]),
    ConceptBinding(table="dvd.inventory", columns=["store_id"]),
    # Of another shape than the store's key: no reading of its rows.
    ConceptBinding(table="dvd.film", columns=["film_id"], aligned=False),
)
STORE_1 = (RowScope(values=frozenset({"1"}), concept="store"),)
ROWS = {
    "dvd.store": [(1,), (2,)],
    "dvd.staff": [(10, 1), (20, 2)],
    "dvd.film": [(7, "Alpha"), (8, "Beta")],
    "dvd.inventory": [(100, 1, 7), (200, 2, 8), (300, 1, 8)],
    # 1000: store 1's copy by store 1's staff; 1001: store 1's copy by store 2's staff;
    # 1002: store 2's copy; 1003: no copy said.
    "dvd.rental": [(1000, 100, 10), (1001, 300, 20), (1002, 200, 20), (1003, None, 10)],
    "dvd.payment": [(1, 1000, 5.0), (2, 1001, 7.0), (3, 1002, 9.0)],
}
LOCATIONS = {t.id: (t.database, t.name) for t in DVD.tables}


def _run(sql: str, rows=STORE_1) -> list[tuple]:
    db = loaded(DVD, ROWS)
    return db.execute(restricted_sql(sql, LOCATIONS, restrictions(DVD, rows)[0])).fetchall()


def test_a_concept_rule_is_of_every_table_holding_its_key_alike():
    assert ruled_tables(DVD, STORE_1) == {
        "dvd.store": [("store_id", frozenset({"1"}))],
        "dvd.staff": [("store_id", frozenset({"1"}))],
        "dvd.inventory": [("store_id", frozenset({"1"}))],
    }
    assert ruled_tables(DVD, (RowScope(values=frozenset({"1"}), concept="nothing"),)) == {}


def test_a_table_referring_to_kept_rows_is_read_by_every_join_at_once():
    found, fenced = restrictions(DVD, STORE_1)
    assert found["dvd.rental"] == Restriction(
        via=(
            ("inventory_id", "dvd.inventory", "inventory_id", ()),
            ("staff_id", "dvd.staff", "staff_id", ()),
        )
    )
    assert found["dvd.payment"].via == (("rental_id", "dvd.rental", "rental_id", ()),)
    # A film says what a thing is, not whose: read whole.
    assert "dvd.film" not in found and "dvd.film" not in fenced
    # Two columns, or a loop: what they keep is unsaid.
    assert fenced == {"dvd.review", "dvd.left_side", "dvd.right_side"}
    assert fenced_tables(DVD, ()) == set()


def test_the_sql_reads_only_the_kept_rows_whatever_names_them():
    assert _run("SELECT store_id FROM dvd.store ORDER BY 1") == [(1,)]
    # A rental is store 1's when its copy and its staff are: 1001's staff is store 2's,
    # 1003 has no copy.
    assert _run("SELECT r.rental_id FROM dvd.rental r ORDER BY 1") == [(1000,)]
    assert _run('SELECT sum(amount) FROM "DVD"."PAYMENT"') == [(5.0,)]
    joined = (
        "SELECT f.title, count(*) FROM dvd.rental AS r "
        "JOIN dvd.inventory i ON r.inventory_id = i.inventory_id "
        "JOIN dvd.film f ON i.film_id = f.film_id GROUP BY 1"
    )
    assert _run(joined) == [("Alpha", 1)]
    # Read through a CTE and a subquery alike; a CTE of a table's name is the CTE.
    assert _run(
        "WITH inventory AS (SELECT * FROM dvd.inventory) SELECT count(*) FROM inventory"
    ) == [(2,)]
    assert _run(
        "SELECT count(*) FROM (SELECT inventory_id FROM dvd.inventory WHERE film_id = 8) x"
    ) == [(1,)]
    # A table no rule reaches is read whole.
    assert _run("SELECT count(*) FROM dvd.film") == [(2,)]
    # No rule: the SQL as it is.
    assert restricted_sql("SELECT 1 FROM dvd.store", LOCATIONS, {}) == "SELECT 1 FROM dvd.store"


def test_rules_over_one_table_keep_the_rows_both_keep():
    both = (
        RowScope(values=frozenset({"1"}), concept="store"),
        RowScope(values=frozenset({"200", "300"}), table="dvd.inventory", column="inventory_id"),
    )
    assert _run("SELECT inventory_id FROM dvd.inventory ORDER BY 1", both) == [(300,)]
    assert kept_values(DVD, both)[("dvd.inventory", "inventory_id")] == frozenset({"200", "300"})
    two = (*both, RowScope(values=frozenset({"2", "1"}), concept="store"))
    assert kept_values(DVD, two)[("dvd.inventory", "store_id")] == frozenset({"1"})


def test_the_view_leaves_out_fenced_tables_and_other_rows_values():
    seen = visible(DVD, DataScope(rows=STORE_1))
    ids = {t.id for t in seen.tables}
    assert "dvd.review" not in ids and "dvd.left_side" not in ids
    assert {"dvd.rental", "dvd.payment", "dvd.film"} <= ids
    inventory = next(t for t in seen.tables if t.id == "dvd.inventory")
    assert next(c for c in inventory.columns if c.name == "store_id").values == ["1"]


def test_rules_are_kept_and_read_back_as_they_were():
    rules = (
        RowScope(values=frozenset({"2", "1"}), concept="store"),
        RowScope(values=frozenset({"x"}), table="dvd.rental", column="staff_id"),
    )
    assert rows_read(rows_stored(rules)) == rules
    assert rows_read(None) == ()


@pytest.mark.parametrize(
    "made",
    [
        dict(values=frozenset({"1"})),
        dict(values=frozenset({"1"}), concept="store", table="dvd.store", column="store_id"),
        dict(values=frozenset({"1"}), table="dvd.store"),
        dict(values=frozenset(), concept="store"),
    ],
)
def test_a_rule_names_one_thing_and_keeps_some_values(made):
    with pytest.raises(ValueError):
        RowScope(**made)
