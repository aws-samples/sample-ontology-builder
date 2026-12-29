"""A member's row scope (core.query.row_scope): the rows of each table a rule is of, the
rows of the tables referring to those by every join at once, the tables it cannot say whose
rows are out of view; held by the SQL that runs, whatever wrote it, and by the knowledge the
member sees."""

import random

import pytest
from test_query_semantics import _ran, column, compiled, join, loaded, snapshot, table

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
    rule_reads,
    ruled_tables,
    unheld,
)
from core.query.spec import QuerySpec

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


@pytest.mark.parametrize(
    "joined",
    ["dvd.inventory i JOIN {} ON {} ON {}", "(dvd.inventory i JOIN {} ON {}) ON {}"],
    ids=["as a join's right side", "in brackets"],
)
def test_a_join_written_inside_another_keeps_its_table_its_conditions_and_its_rules(joined):
    """Against SQL written by hand with no join inside a join. The first of the two tables,
    read as its kept rows, had taken the join written with it out of the SQL: store 1 counted
    both its copies, whatever the join asked of them."""
    store = "i.store_id = s.store_id"
    of_beta = joined.format("dvd.film f", "f.film_id = i.film_id AND f.title = 'Beta'", store)
    assert _run(
        """SELECT s.store_id, count(d.inventory_id) FROM (SELECT * FROM dvd.store) s LEFT JOIN (
        SELECT i.* FROM dvd.inventory i, dvd.film f WHERE f.film_id = i.film_id
        AND f.title = 'Beta') d ON d.store_id = s.store_id GROUP BY 1"""
    ) == [(1, 1)]
    assert _run(
        f"SELECT s.store_id, count(i.inventory_id) FROM dvd.store s LEFT JOIN {of_beta} GROUP BY 1"
    ) == [(1, 1)]
    # The table of the inner join is read as its kept rows too: 1001 is of store 2's staff.
    film = "i.film_id = f.film_id"
    rented = joined.format("dvd.rental r", "r.inventory_id = i.inventory_id", film)
    assert _run(
        f"SELECT f.title, count(i.inventory_id) FROM dvd.film f LEFT JOIN {rented} "
        "GROUP BY 1 ORDER BY 1"
    ) == [("Alpha", 1), ("Beta", 0)]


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


def _reads(scope: DataScope, sql: str, whole: KnowledgeSnapshot = DVD) -> list[tuple]:
    """What the SQL of a person of `scope` reads, run as their view of `whole` says."""
    seen = visible(whole, scope)
    places = {t.id: (t.database, t.name) for t in seen.tables}
    places |= {t: at[1:] for t, at in rule_reads(seen, scope.rows).items()}
    held = restrictions(seen, scope.rows)[0]
    return loaded(DVD, ROWS).execute(restricted_sql(sql, places, held)).fetchall()


@pytest.mark.parametrize(
    "rule",
    [
        RowScope(values=frozenset({"1"}), concept="nothing"),
        # Its rows gone, those referring to them would be read whole.
        RowScope(values=frozenset({"1"}), table="dvd.no_such_table", column="store_id"),
        RowScope(values=frozenset({"1"}), table="dvd.staff", column="no_such_column"),
        # A concept no table holds a key of alike.
        RowScope(values=frozenset({"1"}), concept="unkeyed"),
    ],
)
def test_a_rule_of_nothing_the_knowledge_holds_lets_no_row_be_read(rule):
    from core.knowledge.model import Concept

    unkeyed = Concept(
        name="unkeyed",
        label="Unkeyed",
        bindings=[ConceptBinding(table="dvd.film", columns=["film_id"], aligned=False)],
    )
    whole = DVD.model_copy(update={"concepts": [*DVD.concepts, unkeyed]})
    every = {t.id for t in whole.tables}
    # Beside a rule that holds, too: what the lost one kept them from is not known.
    for rows in ((rule,), (*STORE_1, rule)):
        assert unheld(whole, rows) == (rule,)
        assert restrictions(whole, rows) == ({}, every)
        assert fenced_tables(whole, rows) == every
        seen = visible(whole, DataScope(rows=rows))
        assert seen.tables == [] and seen.joins == [] and seen.concepts == []
    assert unheld(whole, STORE_1) == () and unheld(whole, ()) == ()


def test_a_rule_follows_the_concept_its_own_was_merged_into():
    from core.knowledge.edit import ConceptMerge, recorded
    from core.knowledge.model import Concept

    # Two names for one thing, a chain of them: what the rule was of is what they are now.
    named = [Concept(name=n, label=n.title()) for n in ("branch", "outlet")]
    merged = recorded(
        DVD.model_copy(update={"concepts": [*DVD.concepts, *named]}),
        [
            ConceptMerge(concept="store", into="branch"),
            ConceptMerge(concept="branch", into="outlet"),
        ],
    )
    assert [c.name for c in merged.concepts] == ["outlet"]
    outlet = merged.concepts[0].model_copy(update={"bindings": DVD.concepts[0].bindings})
    whole = merged.model_copy(update={"concepts": [outlet]})

    assert ruled_tables(whole, STORE_1) == ruled_tables(DVD, STORE_1)
    assert unheld(whole, STORE_1) == ()
    # In the person's view as well, which is shown none of the edits.
    scope = DataScope(rows=STORE_1)
    assert _reads(scope, "SELECT rental_id FROM dvd.rental", whole) == [(1000,)]


def test_a_concept_added_again_is_none_of_what_its_name_was_merged_into_before():
    from core.knowledge.edit import ConceptAdd, ConceptMerge, ConceptRemove, recorded
    from core.knowledge.model import Concept

    # An old "store" was merged away; the rule is of today's, added by the same name since.
    film = Concept(name="film", label="Film")
    merged = recorded(
        DVD.model_copy(update={"concepts": [*DVD.concepts, film]}),
        [ConceptMerge(concept="store", into="film"), ConceptAdd(name="store", label="Store")],
    )
    keyed = {
        "store": DVD.concepts[0].bindings,
        "film": [
            ConceptBinding(table="dvd.film", columns=["film_id"], identity=True),
            ConceptBinding(table="dvd.inventory", columns=["film_id"]),
        ],
    }
    whole = merged.model_copy(
        update={
            "concepts": [c.model_copy(update={"bindings": keyed[c.name]}) for c in merged.concepts]
        }
    )
    assert ruled_tables(whole, STORE_1) == ruled_tables(DVD, STORE_1)
    # Removed, it is of nothing: no row is read, rather than the films' numbered by a store.
    gone = recorded(whole, [ConceptRemove(concept="store")])
    assert unheld(gone, STORE_1) == STORE_1
    assert visible(gone, DataScope(rows=STORE_1)).tables == []
    # Merged away since, it is what it was merged into then.
    then = recorded(whole, [ConceptMerge(concept="store", into="film")])
    assert set(ruled_tables(then, STORE_1)) >= {"dvd.film"} and unheld(then, STORE_1) == ()


def test_a_view_is_held_to_the_rules_as_the_whole_knowledge_holds_them():
    # Whose an inventory is is said by a column the person may not see: their SQL reads
    # its kept rows all the same.
    unseen = DataScope(denied_columns=frozenset({"dvd.inventory.store_id"}), rows=STORE_1)
    assert _reads(unseen, "SELECT inventory_id FROM dvd.inventory ORDER BY 1") == [(100,), (300,)]
    assert _reads(unseen, "SELECT rental_id FROM dvd.rental") == [(1000,)]
    assert rule_reads(visible(DVD, unseen), STORE_1) == {}
    # And a rental's by tables they may not see: read for the rule alone, every path at once.
    few = DataScope(tables=frozenset({"dvd.rental", "dvd.payment", "dvd.film"}), rows=STORE_1)
    seen = visible(DVD, few)
    assert {t.id for t in seen.tables} == {"dvd.film", "dvd.rental", "dvd.payment"}
    assert rule_reads(seen, STORE_1) == {
        "dvd.inventory": ("s", "dvd", "inventory"),
        "dvd.staff": ("s", "dvd", "staff"),
    }
    assert _reads(few, "SELECT rental_id FROM dvd.rental") == [(1000,)]
    assert _reads(few, "SELECT payment_id FROM dvd.payment") == [(1,)]
    # What no rule reaches is read whole, and for no rule of theirs.
    assert _reads(few, "SELECT count(*) FROM dvd.film") == [(2,)]
    alone = visible(DVD, DataScope(tables=frozenset({"dvd.film"}), rows=STORE_1))
    assert rule_reads(alone, STORE_1) == {} and rule_reads(seen, ()) == {}
    # Seen again as the same person sees it, the view is as it was.
    again = visible(seen, few)
    assert restrictions(again, STORE_1) == restrictions(seen, STORE_1)
    assert rule_reads(again, STORE_1) == rule_reads(seen, STORE_1)


def test_a_view_of_other_rules_is_read_by_none():
    # What a view was cut by says nothing of other rules: a concept not in it may be kept
    # from the person, not gone.
    seen = visible(DVD, DataScope(tables=frozenset({"dvd.film"})))
    assert fenced_tables(seen, STORE_1) == {"dvd.film"}
    assert fenced_tables(seen, ()) == set()


def test_a_rule_of_a_table_known_by_another_name_is_the_view_s_too():
    whole = DVD.model_copy(update={"table_aliases": {"old.staff": "dvd.staff"}})
    rows = (RowScope(values=frozenset({"10"}), table="old.staff", column="staff_id"),)
    few = DataScope(tables=frozenset({"dvd.film", "dvd.inventory"}), rows=rows)
    seen = visible(whole, few)
    assert {t.id for t in seen.tables} == {"dvd.film", "dvd.inventory"}
    assert fenced_tables(seen, few.translated(seen.table_aliases).rows).isdisjoint(
        {"dvd.film", "dvd.inventory"}
    )


# ---- a table joined with itself --------------------------------------------------------------
# A rental may take the place of an earlier one, a staff member answer to another, a note to a
# note. Which row one goes back to says nothing of whose either is.

AGAIN = join("dvd.rental", "dvd.rental", ("again_of", "rental_id"))
BOSS = join("dvd.staff", "dvd.staff", ("answers_to", "staff_id"))
NOTE = table(
    "dvd.note", [column("note_id", "int", "identifier"), column("reply_to", "int", "identifier")]
)
REPLY = join("dvd.note", "dvd.note", ("reply_to", "note_id"))


def _with(whole: KnowledgeSnapshot, name: str, added: str, **extra) -> KnowledgeSnapshot:
    """`whole` with one more column of a table."""
    more = [column(added, "int", "identifier", **extra)]
    tables = [
        t.model_copy(update={"columns": [*t.columns, *more]}) if t.id == name else t
        for t in whole.tables
    ]
    return whole.model_copy(update={"tables": tables})


APART = _with(DVD, "dvd.rental", "again_of", values=["1000", "1002"])
APART = _with(APART, "dvd.staff", "answers_to")
APART = APART.model_copy(update={"tables": [*APART.tables, NOTE]})
SHOP = APART.model_copy(update={"joins": [*DVD.joins, AGAIN, BOSS, REPLY]})
EVERY = ROWS | {
    # The boss of store 1's 10 is store 2's 20, that of its 11 its own 10.
    "dvd.staff": [(10, 1, 20), (11, 1, 10), (20, 2, None)],
    # Of store 1: 1000, 1004 that takes its place, and 1005 that takes the place of store 2's
    # 1002. Of store 2: 1002 and 1006, which takes the place of store 1's 1000.
    "dvd.rental": [
        (1000, 100, 10, None), (1001, 300, 20, None), (1002, 200, 20, None),
        (1003, None, 10, None), (1004, 300, 11, 1000), (1005, 100, 11, 1002),
        (1006, 200, 20, 1000),
    ],
    "dvd.payment": [(1, 1000, 5.0), (3, 1002, 9.0), (4, 1004, 11.0), (5, 1005, 13.0),
                    (6, 1006, 17.0)],
    "dvd.note": [(1, None), (2, 1)],
}  # fmt: skip
# What is left of them for one kept to store 1, by hand.
THEIRS = EVERY | {
    "dvd.store": [(1,)],
    "dvd.staff": [(10, 1, 20), (11, 1, 10)],
    "dvd.inventory": [(100, 1, 7), (300, 1, 8)],
    "dvd.rental": [(1000, 100, 10, None), (1004, 300, 11, 1000), (1005, 100, 11, 1002)],
    "dvd.payment": [(1, 1000, 5.0), (4, 1004, 11.0), (5, 1005, 13.0)],
}


def _theirs(sql: str) -> list[tuple]:
    """What the SQL reads of all the rows for one kept to store 1. It must be what it reads where
    there are no other rows than theirs, and not what it reads of all of them."""
    seen = visible(SHOP, DataScope(rows=STORE_1))
    held = restricted_sql(sql, PLACES, restrictions(seen, STORE_1)[0])
    ran = [
        sorted(_ran(loaded(SHOP, rows), text), key=repr)
        for rows, text in ((EVERY, held), (THEIRS, sql), (EVERY, sql))
    ]
    assert ran[0] == ran[1] != ran[2], held
    return ran[0]


PLACES = {t.id: (t.database, t.name) for t in SHOP.tables}


def test_a_table_joined_with_itself_is_read_as_its_other_joins_keep_it():
    """It had been taken for a loop: the table and all that refers to it were out of view."""
    found, fenced = restrictions(SHOP, STORE_1)
    assert (found, fenced) == restrictions(APART, STORE_1)
    assert [column for column, *_ in found["dvd.rental"].via] == ["inventory_id", "staff_id"]
    seen = visible(SHOP, DataScope(rows=STORE_1))
    assert {"dvd.rental", "dvd.payment", "dvd.staff", "dvd.note"} <= {t.id for t in seen.tables}
    # Another store's rental may be one that theirs goes back to: its number is not shown them.
    rental = next(t for t in seen.tables if t.id == "dvd.rental")
    assert [c.values for c in rental.columns] == [[]] * 4


@pytest.mark.parametrize(
    ("sql", "read"),
    [
        # The earlier one of 1005 is store 2's: there is none for them.
        (
            "SELECT a.rental_id, b.rental_id, b.staff_id FROM dvd.rental a "
            "LEFT JOIN dvd.rental b ON a.again_of = b.rental_id",
            [(1000, None, None), (1004, 1000, 10), (1005, None, None)],
        ),
        (
            "SELECT a.rental_id FROM dvd.rental a JOIN dvd.rental b ON a.again_of = b.rental_id",
            [(1004,)],
        ),
        # Nor is 1006 one that takes the place of theirs.
        (
            "SELECT b.rental_id, count(a.rental_id) FROM dvd.rental b "
            "LEFT JOIN dvd.rental a ON a.again_of = b.rental_id GROUP BY 1",
            [(1000, 1), (1004, 0), (1005, 0)],
        ),
        (
            "SELECT a.rental_id, b.staff_id FROM dvd.rental a, dvd.rental b "
            "WHERE a.again_of = b.rental_id",
            [(1004, 10)],
        ),
        (
            'SELECT a.rental_id, "RENTAL".staff_id FROM dvd.rental a '
            'JOIN "DVD"."RENTAL" ON a.again_of = "RENTAL".rental_id',
            [(1004, 10)],
        ),
        (
            "SELECT count(*) FROM dvd.payment p JOIN (dvd.rental a JOIN dvd.rental b "
            "ON a.again_of = b.rental_id) ON p.rental_id = a.rental_id",
            [(1,)],
        ),
        (
            "SELECT rental_id FROM dvd.rental a WHERE NOT EXISTS "
            "(SELECT 1 FROM dvd.rental b WHERE b.again_of = a.rental_id)",
            [(1004,), (1005,)],
        ),
        (
            "SELECT rental_id FROM dvd.rental WHERE again_of NOT IN "
            "(SELECT rental_id FROM dvd.rental)",
            [(1005,)],
        ),
        (
            "SELECT a.rental_id, (SELECT max(b.staff_id) FROM dvd.rental b "
            "WHERE b.rental_id = a.again_of) FROM dvd.rental a",
            [(1000, None), (1004, 10), (1005, None)],
        ),
        (
            "WITH first AS (SELECT * FROM dvd.rental WHERE again_of IS NULL) "
            "SELECT f.rental_id, count(r.rental_id) FROM first f "
            "LEFT JOIN dvd.rental r ON r.again_of = f.rental_id GROUP BY 1",
            [(1000, 1)],
        ),
        (
            "WITH RECURSIVE chain (rental_id, root) AS (SELECT rental_id, rental_id "
            "FROM dvd.rental WHERE again_of IS NULL UNION ALL SELECT r.rental_id, c.root "
            "FROM dvd.rental r JOIN chain c ON r.again_of = c.rental_id) SELECT * FROM chain",
            [(1000, 1000), (1004, 1000)],
        ),
        (
            "SELECT rental_id FROM dvd.rental UNION SELECT rental_id FROM dvd.rental b",
            [(1000,), (1004,), (1005,)],
        ),
        # Of a table the rule is of itself: 10 answers to one they may not read.
        (
            "SELECT s.staff_id, b.staff_id, b.store_id FROM dvd.staff s "
            "LEFT JOIN dvd.staff b ON s.answers_to = b.staff_id",
            [(10, None, None), (11, 10, 1)],
        ),
    ],
)
def test_sql_that_reads_a_table_twice_reads_the_kept_rows_in_both_places(sql, read):
    assert _theirs(sql) == read


RENTALS = {"table": "dvd.rental", "aggregation": "count", "label": "rentals"}
PAID = {"table": "dvd.payment", "column": "amount", "aggregation": "sum", "label": "paid"}
OF_EARLIER = {"table": "dvd.rental", "column": "staff_id", "via": [AGAIN.id], "label": "staff"}
ITS_STORE = {
    "table": "dvd.staff", "column": "store_id", "label": "store",
    "via": [AGAIN.id, "dvd.rental->dvd.staff"],
}  # fmt: skip


@pytest.mark.parametrize(
    ("measures", "dimensions", "read"),
    [
        ([RENTALS], [OF_EARLIER], [(10, 1), (None, 2)]),
        ([RENTALS], [ITS_STORE], [(1, 1), (None, 2)]),
        # A figure of each of two tables, one of them counted and read beside the other.
        (
            [RENTALS, PAID],
            [{"table": "dvd.rental", "column": "staff_id", "label": "staff"}],
            [(10, 1, 5.0), (11, 2, 24.0)],
        ),
    ],
    ids=["the earlier one's staff", "and their store", "two figures"],
)
def test_a_compiled_question_that_reads_a_table_twice_reads_the_kept_rows_in_both(
    measures, dimensions, read
):
    """Written from what the person sees of the knowledge, as their questions are."""
    asked = QuerySpec.model_validate(
        {"answerable": True, "measures": measures, "dimensions": dimensions}
    )
    sql = compiled(visible(SHOP, DataScope(rows=STORE_1)), asked).sql
    assert sql.count('"dvd"."rental"') == 2
    assert _theirs(sql) == sorted(read, key=repr)


def test_a_table_the_rule_is_of_is_held_to_it_whatever_joins_it_with_itself():
    of_store = Restriction(own=(("store_id", frozenset({"1"})),))
    assert restrictions(SHOP, STORE_1)[0]["dvd.staff"] == of_store
    # By a column of its own: 11 alone, not the 10 they answer to.
    alone = (RowScope(values=frozenset({"11"}), table="dvd.staff", column="staff_id"),)
    found, fenced = restrictions(SHOP, alone)
    assert (found, fenced) == restrictions(APART, alone)
    assert found["dvd.staff"] == Restriction(own=(("staff_id", frozenset({"11"})),))
    both = "SELECT s.staff_id, b.staff_id FROM dvd.staff s LEFT JOIN dvd.staff b ON "
    held = restricted_sql(f"{both} s.answers_to = b.staff_id", PLACES, found)
    assert _ran(loaded(SHOP, EVERY), held) == [(11, None)]
    # Of the rentals by their number: the one that theirs goes back to is not theirs.
    one = (RowScope(values=frozenset({"1004"}), table="dvd.rental", column="rental_id"),)
    found = restrictions(SHOP, one)[0]
    again = "SELECT a.rental_id, b.rental_id FROM dvd.rental a LEFT JOIN dvd.rental b ON "
    held = restricted_sql(f"{again} a.again_of = b.rental_id", PLACES, found)
    assert _ran(loaded(SHOP, EVERY), held) == [(1004, None)]
    kept = visible(SHOP, DataScope(rows=one))._row_view.names.kept
    assert kept[("dvd.rental", "again_of")] == frozenset({"1004"})


def test_tables_that_do_not_say_whose_they_are_stay_out_of_view_joined_with_themselves_or_not():
    """Two that refer to each other, three that do in a ring, one joined by two columns, and what
    refers to any of them."""
    ring = [f"dvd.ring{n}" for n in range(3)]
    below = {"dvd.of_ring": ring[2], "dvd.of_review": "dvd.review"}
    named = ("id", "inventory_id", "next_id", "staff_id", "own_id")
    tables = [table(t, [column(c, "int", "identifier") for c in named]) for t in (*ring, *below)]
    joins = [
        *(join(t, ring[(n + 1) % 3], ("next_id", "id")) for n, t in enumerate(ring)),
        join(ring[0], "dvd.staff", ("staff_id", "staff_id")),
        join("dvd.of_ring", ring[2], ("next_id", "id")),
        join("dvd.of_review", "dvd.review", ("inventory_id", "inventory_id")),
    ]
    whole = APART.model_copy(
        update={"tables": [*APART.tables, *tables], "joins": [*APART.joins, *joins]}
    )
    out = {"dvd.review", "dvd.left_side", "dvd.right_side", *ring, *below}
    assert fenced_tables(whole, STORE_1) == out
    own = {t: join(t, t, ("own_id", "id")) for t in sorted(out)}
    for of in ({"dvd.left_side"}, {ring[1], "dvd.of_ring"}, {"dvd.review", "dvd.of_review"}, out):
        shop = whole.model_copy(update={"joins": [*(own[t] for t in of), *whole.joins]})
        assert restrictions(shop, STORE_1) == restrictions(whole, STORE_1)
        assert out.isdisjoint(t.id for t in visible(shop, DataScope(rows=STORE_1)).tables)


def test_a_table_that_nothing_but_itself_leads_to_is_read_whole():
    """Notes: no rule reaches them, whichever note each answers, and none ever did."""
    found, fenced = restrictions(SHOP, STORE_1)
    assert "dvd.note" not in found and "dvd.note" not in fenced
    sql = "SELECT a.note_id, b.note_id FROM dvd.note a JOIN dvd.note b ON a.reply_to = b.note_id"
    assert _ran(loaded(SHOP, EVERY), restricted_sql(sql, PLACES, found)) == [(2, 1)]


@pytest.mark.parametrize("seed", range(60))
def test_no_join_of_a_table_with_itself_changes_which_rows_a_person_reads(seed):
    """Whatever tables there are and however they are joined, loops and joins by two columns among
    them: what is kept and what is out of view are as where no table is joined with itself."""
    chance = random.Random(seed)
    names = [f"g.t{n}" for n in range(7)]
    columns = [column(c, "int", "identifier") for c in ("id", "of", "by", "own")]
    pairs = {tuple(chance.sample(names, 2)) for _ in range(chance.randrange(3, 13))}

    def joined(child, parent, by):
        two = [("by", "by")] if chance.random() < 0.15 else []
        return join(child, parent, (by, "id"), *two)

    others = [joined(child, parent, "of") for child, parent in sorted(pairs)]
    own = [joined(t, t, "own") for t in names if chance.random() < 0.5]
    apart = snapshot([table(n, columns) for n in names], others)
    both = [*others, *own]
    chance.shuffle(both)
    rows = (RowScope(values=frozenset({"1"}), table=chance.choice(names), column="id"),)
    whole = apart.model_copy(update={"joins": both})
    assert restrictions(whole, rows) == restrictions(apart, rows)
    assert all(rule.own or rule.via for rule in restrictions(whole, rows)[0].values())


# A job's site, and where the job was sent. A relationship may hold for some of the sites alone
# (JoinKnowledge.parent_conditions): those of one zone, or of one kind. The person's are the east's.
SITE = table(
    "ops.site",
    [
        column("site_id", "int", "identifier"),
        column("zone", "string", "dimension"),
        column("kind", "string", "code"),
    ],
    role="dimension",
)
JOB = table(
    "ops.job",
    [
        column("job_id", "int", "identifier"),
        column("site_id", "int", "identifier"),
        column("sent_to", "int", "identifier"),
    ],
)
TASK = table(
    "ops.task", [column("task_id", "int", "identifier"), column("job_id", "int", "identifier")]
)
EAST = (RowScope(values=frozenset({"east"}), table="ops.site", column="zone"),)
AT_WORK = {
    "ops.site": [
        (1, "east", "shop"),
        (2, "east", "depot"),
        (3, "west", "shop"),
        (4, "west", "depot"),
        # One key of an east row and of a west one; a west row of no key at all.
        (5, "east", "shop"),
        (5, "west", "depot"),
        (None, "west", "shop"),
    ],
    # 16 is of a site there is none of, 17 of none said.
    "ops.job": [
        (11, 1, None),
        (12, 2, 1),
        (13, 3, 1),
        (14, 4, None),
        (15, 5, 2),
        (16, 9, 1),
        (17, None, 1),
        (18, 1, 3),
        (19, 1, 4),
    ],
    "ops.task": [(job * 10, job) for job in range(11, 20)],
}


def _site(by="site_id", **when):
    """The site one of a job's columns names, where the site's own row is so."""
    to = join("ops.job", "ops.site", (by, "site_id"))
    return to.model_copy(update={"id": f"{by} {when}", "parent_conditions": list(when.items())})


def _at_work(joins, rows):
    """The jobs a person of these rules reads, and the tasks of those jobs."""
    of_job = join("ops.task", "ops.job", ("job_id", "job_id"))
    known = snapshot([SITE, JOB, TASK], [*joins, of_job])
    found, fenced = restrictions(known, rows)
    assert not fenced
    db, places = loaded(known, AT_WORK), {t.id: (t.database, t.name) for t in known.tables}
    jobs, tasks = (
        [n for (n,) in _ran(db, restricted_sql(f"SELECT {key} FROM {t} ORDER BY 1", places, found))]
        for key, t in (("job_id", "ops.job"), ("task_id", "ops.task"))
    )
    assert tasks == [job * 10 for job in jobs]
    return jobs


@pytest.mark.parametrize(
    "joins, read",
    [
        ([_site()], [11, 12, 15, 18, 19]),
        ([_site(zone="east")], [11, 12, 15, 18, 19]),
        ([_site(zone="west")], []),
        # None but 15 meets a west site, and that one is not theirs.
        ([_site(), _site(zone="west")], [11, 12, 18, 19]),
        ([_site(zone="west"), _site()], [11, 12, 18, 19]),
        ([_site(zone="east"), _site(zone="west")], [11, 12, 18, 19]),
        ([_site(kind="shop"), _site(kind="depot")], [11, 12, 18, 19]),
        # Two that hold of the same site: both say it is theirs, or one says nothing.
        ([_site(kind="shop"), _site(zone="east")], [11, 12, 15, 18, 19]),
        ([_site(), _site(zone="west"), _site(zone="north")], [11, 12, 18, 19]),
        # Whose a job is, by its site and by the shop it was sent to: 18's is of the west. 19
        # was sent to no shop, 11 nowhere.
        ([_site(), _site("sent_to", kind="shop")], [11, 12, 15, 19]),
        # Of no site of its own that is said, by the shop alone: 13 is of a west one.
        ([_site(zone="west"), _site("sent_to", kind="shop")], [12, 16, 17]),
        # Held whatever the parent's row says, each must give one of theirs, as ever.
        ([_site(), _site("sent_to")], [12, 15]),
    ],
)
def test_a_join_held_under_a_condition_says_nothing_of_a_row_that_meets_no_such_parent(joins, read):
    """Read as every join at once, a join that holds of the west's sites alone left the east's
    people no job at all: a count of 0, said as an answer."""
    assert _at_work(joins, EAST) == read
    assert _at_work(joins, ()) == list(range(11, 20))


def test_a_row_read_can_hold_the_key_of_another_s_parent_but_nothing_that_parent_says():
    """19 was sent to a depot of the west: the join of the shops says nothing of it, the job's
    site that it is theirs."""
    known = snapshot([SITE, JOB], [_site(), _site("sent_to", kind="shop")])
    sql = restricted_sql(
        "SELECT job_id, sent_to, zone FROM ops.job j LEFT JOIN ops.site s"
        " ON j.sent_to = s.site_id ORDER BY 1",
        {t.id: (t.database, t.name) for t in known.tables},
        restrictions(known, EAST)[0],
    )
    assert _ran(loaded(known, AT_WORK), sql) == [
        (11, None, None),
        (12, 1, "east"),
        (15, 2, "east"),
        (19, 4, None),
    ]


@pytest.mark.parametrize("joins", [[_site(), _site("sent_to")], [_site(zone="west")]])
def test_where_no_join_can_say_nothing_each_reads_its_parent_once(joins):
    """Joins of every parent row, and one alone that must say whose a row is."""
    known = snapshot([SITE, JOB], joins)
    sql = restricted_sql(
        "SELECT job_id FROM ops.job",
        {t.id: (t.database, t.name) for t in known.tables},
        restrictions(known, EAST)[0],
    )
    assert sql.count('"site"') == len(joins) and " OR " not in sql and "NOT " not in sql


@pytest.mark.parametrize("seed", range(4))
def test_the_rows_read_through_conditions_are_those_counted_by_hand(seed):
    """Three tables one under the other, joined by one to four relationships each, some under a
    condition: the rows read are the rows counted here row by row. None that every join gives a
    parent of theirs is left out; none that a join gives only another's is let in."""
    chance = random.Random(seed)
    names, words = ("g.a", "g.b", "g.c"), ("n", "id", "zone", "kind", "x", "y")
    tables = [table(t, [column(w, "string", "identifier") for w in words]) for t in names]
    places = {t.id: (t.database, t.name) for t in tables}
    kept_more = 0
    for _ in range(10):
        rows = {
            t: [
                dict(
                    zip(
                        words,
                        (
                            f"{t}{n}",
                            chance.choice(["1", "2", "3", "4", None]),
                            chance.choice(["east", "west", "north", None]),
                            chance.choice(["shop", "depot"]),
                            *(chance.choice(["1", "2", "3", "4", "9", None]) for _ in "xy"),
                        ),
                        strict=True,
                    )
                )
                for n in range(chance.randrange(1, 8))
            ]
            for t in names
        }
        joins = []
        for child, above in (("g.b", ("g.a",)), ("g.c", ("g.a", "g.b"))):
            for n in range(chance.randrange(1, 5)):
                when = chance.choice(
                    [[], [("zone", "west")], [("zone", "east")], [("kind", "shop")]]
                )
                to = join(child, chance.choice(above), (chance.choice("xy"), "id"))
                joins.append(to.model_copy(update={"id": f"{n}", "parent_conditions": when}))

        def theirs(t, row, at_once, joins=joins, rows=rows):
            if t == "g.a":
                return row["zone"] == "east"
            says = []
            for j in (j for j in joins if j.child_table == t):
                [(mine, key)] = j.pairs
                met = [
                    p
                    for p in rows[j.parent_table]
                    if row[mine] is not None
                    and p[key] == row[mine]
                    and all(p[c] == value for c, value in j.parent_conditions)
                ]
                if met or at_once or not j.parent_conditions:
                    says.append(any(theirs(j.parent_table, p, at_once) for p in met))
            return bool(says) and all(says)

        known = snapshot(tables, joins)
        of_a = (RowScope(values=frozenset({"east"}), table="g.a", column="zone"),)
        found, fenced = restrictions(known, of_a)
        assert not fenced
        db = loaded(known, {t: [tuple(r.values()) for r in rows[t]] for t in names})
        for t in {j.child_table for j in joins}:
            read = {n for (n,) in _ran(db, restricted_sql(f"SELECT n FROM {t}", places, found))}
            every, by_hand = (
                {r["n"] for r in rows[t] if theirs(t, r, at_once)} for at_once in (True, False)
            )
            assert every <= read, "a row every join gives a parent of theirs is left out"
            assert read <= by_hand, "a row that is not theirs is let in"
            assert read == by_hand
            kept_more += read > every
        db.close()
    assert kept_more  # the conditions made a difference in some
