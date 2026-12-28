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
    rule_reads,
    ruled_tables,
    unheld,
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
