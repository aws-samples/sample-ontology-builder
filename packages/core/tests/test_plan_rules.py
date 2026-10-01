"""The rows the plan leaves out by a rule are phase 1's: one entity graph for every path
(knowledge.sql row_rules -> Inherited; e5's ruling of 2026-10-01). A rule passes down
only along a reference to its table's key (a pointer to another entity carries none), a
row rule stays with its table, an entity's tables joined key to key are one check, each
ancestor is checked once; a daily parent is read on the row's own day when the join is
aligned by date, else on its newest partition, and the answer says which."""

import sys
from collections import Counter
from datetime import date
from pathlib import Path

import pytest
import sqlglot
from sqlglot import exp

from knoria_core.knowledge.model import ColumnKnowledge, JoinKnowledge, TableKnowledge
from knoria_core.query.compiler import compile_spec
from knoria_core.query.plan import compile_plan
from knoria_core.query.spec import Measure, Period, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from aliases import repeated_checks
from test_query_release_1_1 import (
    BOUGHT,
    BUYERS,
    ENTITIES,
    ENTITY_ROWS,
    PRODUCTS,
    REFUNDS,
    SALES,
    TOPPED,
    TOPPED_ROWS,
)
from test_query_semantics import _plain, _ran, column, join, loaded, run, snapshot, table

T = date(2026, 9, 27)


def planned(knowledge, spec, rows):
    compiled = compile_plan(knowledge, spec, today_is=T)
    got = [tuple(_plain(v) for v in r) for r in _ran(loaded(knowledge, rows), compiled.sql)]
    return got, compiled


def count(table_id: str) -> QuerySpec:
    return QuerySpec(
        answerable=True, measures=[Measure(table=table_id, aggregation="count", label="수")]
    )


def reads(sql: str) -> Counter:
    """How many times the SQL reads each table."""
    return Counter(t.name for t in sqlglot.parse_one(sql, read="trino").find_all(exp.Table))


@pytest.mark.parametrize("counted, kept", [("g.characters", 1), ("g.users", 1)])
def test_each_ancestor_entity_s_rule_is_phase_1_s_and_its_parents_read_no_more(counted, kept):
    """Phase 1 checks each ancestor entity apart; the plan checks the rules whose chains
    begin alike under one read of the parent: the same rows left out, no table read more
    often than phase 1 reads it, no check made twice."""
    got, compiled = planned(ENTITIES, count(counted), ENTITY_ROWS)
    assert got == run(ENTITIES, count(counted), ENTITY_ROWS) == [(kept,)]
    assert not repeated_checks(compiled.sql)
    assert not reads(compiled.sql) - reads(compile_spec(ENTITIES, count(counted)).sql)


@pytest.mark.parametrize(
    "counted", ["g.users", "g.business", "g.user_goods", "g.goods", "g.characters"]
)
def test_a_pointer_to_another_entity_carries_no_rule_on_the_plan_either(counted):
    """Users point at their top character: a marked top character marks no user."""
    got, compiled = planned(TOPPED, count(counted), TOPPED_ROWS)
    assert got == run(TOPPED, count(counted), TOPPED_ROWS) == [(2,)]
    if counted in ("g.users", "g.business", "g.user_goods"):
        assert "characters" not in reads(compiled.sql)


def test_a_row_rule_stays_with_its_table_on_the_plan_either():
    shop = snapshot(
        [BUYERS, BOUGHT, REFUNDS],
        [
            join("s.purchases", "s.players", ("player_id", "player_id")),
            join("s.refunds", "s.purchases", ("purchase_id", "purchase_id")),
        ],
    )
    rows = {
        "s.players": [("u1", "N"), ("qa", "Y")],
        "s.purchases": [("b1", "u1", "REFUND"), ("b2", "u1", "REFUND"), ("b3", "qa", "REFUND")],
        "s.refunds": [("r1", "b1"), ("r2", "b2"), ("r3", "b3")],
    }
    got, _ = planned(shop, count("s.refunds"), rows)
    assert got == run(shop, count("s.refunds"), rows) == [(2,)]


@pytest.mark.parametrize("scope, revenue", [(None, 10.0), ("entity", 10.0), ("row", 15.0)])
def test_a_rule_a_person_confirmed_is_of_its_rows_is_not_passed_down_by_the_plan(scope, revenue):
    products = PRODUCTS.model_copy(
        update={
            "columns": [
                c.model_copy(update={"exclusion_scope": scope}) if c.excludes_rows_when else c
                for c in PRODUCTS.columns
            ]
        }
    )
    shop = snapshot(
        [products, SALES], [join("s.sales", "s.products", ("product_id", "product_id"))]
    )
    rows = {"s.products": [("p1", "N"), ("p2", "Y")], "s.sales": [("p1", 10.0), ("p2", 5.0)]}
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="s.sales", aggregation="sum", column="amt", label="매출")],
    )
    got, _ = planned(shop, spec, rows)
    assert got == run(shop, spec, rows) == [(revenue,)]


def test_an_ancestor_referred_to_two_ways_is_one_check_per_reference():
    """A sale's item's brand and its shop's brand are two references (they may be two
    brands): a check each, as phase 1 makes them, and no check made twice."""
    brands = table(
        "s.brands",
        [
            column("brand_id", "string", "identifier"),
            column("is_test", "string", "code", excludes_rows_when="Y"),
        ],
        role="dimension",
        key_columns=["brand_id"],
        key_verified=True,
    )
    products = table(
        "s.items",
        [column("item_id", "string", "identifier"), column("brand_id", "string", "identifier")],
        role="dimension",
        key_columns=["item_id"],
        key_verified=True,
    )
    shops = table(
        "s.shops",
        [column("shop_id", "string", "identifier"), column("brand_id", "string", "identifier")],
        role="dimension",
        key_columns=["shop_id"],
        key_verified=True,
    )
    sold = table(
        "s.sold",
        [column("item_id", "string", "identifier"), column("shop_id", "string", "identifier")],
    )
    shop = snapshot(
        [brands, products, shops, sold],
        [
            join("s.sold", "s.items", ("item_id", "item_id")),
            join("s.sold", "s.shops", ("shop_id", "shop_id")),
            join("s.items", "s.brands", ("brand_id", "brand_id")),
            join("s.shops", "s.brands", ("brand_id", "brand_id")),
        ],
    )
    rows = {
        "s.brands": [("b1", "N"), ("b2", "Y")],
        "s.items": [("i1", "b1"), ("i2", "b2")],
        "s.shops": [("h1", "b1"), ("h2", "b2")],
        "s.sold": [("i1", "h1"), ("i1", "h2"), ("i2", "h1")],
    }
    got, compiled = planned(shop, count("s.sold"), rows)
    assert got == run(shop, count("s.sold"), rows) == [(1,)]
    assert not repeated_checks(compiled.sql)
    assert reads(compiled.sql) == reads(compile_spec(shop, count("s.sold")).sql)


DAILY_USERS = TableKnowledge(
    id="d.users",
    source_id="s",
    database="d",
    name="users",
    role="snapshot",
    columns=[
        ColumnKnowledge(name="base_dt", type="string", role="time", partition_key=True),
        ColumnKnowledge(name="guid", type="string", role="identifier"),
        ColumnKnowledge(name="excl_yn", type="string", role="code", excludes_rows_when="Y"),
    ],
    key_columns=["base_dt", "guid"],
    key_verified=True,
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-02"},
)
DAILY_SALES = TableKnowledge(
    id="d.sales",
    source_id="s",
    database="d",
    name="sales",
    role="event",
    columns=[
        ColumnKnowledge(name="base_dt", type="string", role="time", partition_key=True),
        ColumnKnowledge(name="guid", type="string", role="identifier"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-02"},
)
DAILY_ROWS = {
    # u2 is excluded on the 1st only; on the newest day (the 2nd), u1 is.
    "d.users": [
        ("2026-07-01", "u1", "N"),
        ("2026-07-01", "u2", "Y"),
        ("2026-07-02", "u1", "Y"),
        ("2026-07-02", "u2", "N"),
    ],
    "d.sales": [("2026-07-01", "u1"), ("2026-07-01", "u2"), ("2026-07-02", "u2")],
}


@pytest.mark.parametrize(
    "aligned, kept, said",
    [
        # Each sale meets its own day's user: u2's sale of the 1st goes.
        (("base_dt", "base_dt"), 2, ("rows.inherited_row_day", None)),
        # Not aligned: the users as of the newest day; u1's sale goes.
        (None, 2, ("rows.inherited_day", "2026-07-02")),
    ],
)
def test_a_daily_parent_s_rule_reaches_through_its_key_on_the_day_the_answer_says(
    aligned, kept, said
):
    link = JoinKnowledge(
        id="sales->users",
        child_table="d.sales",
        parent_table="d.users",
        pairs=[("guid", "guid")],
        cardinality="N:1",
        inner_safe=True,
        aligned_on=aligned,
    )
    knowledge = snapshot([DAILY_SALES, DAILY_USERS], [link])
    # Both days' sales (with no period, the newest partition's alone).
    spec = count("d.sales").model_copy(
        update={"period": Period(start=date(2026, 7, 1), end=date(2026, 7, 2))}
    )
    got, compiled = planned(knowledge, spec, DAILY_ROWS)
    assert got == run(knowledge, spec, DAILY_ROWS) == [(kept,)]
    for notes in (compiled.notes, compile_spec(knowledge, spec).notes):
        days = [
            (n.code, n.params.get("day")) for n in notes if n.code.startswith("rows.inherited_")
        ]
        assert days == [said]


def test_the_rules_whose_chains_begin_alike_are_checked_under_one_read_of_the_parent():
    """A subject's own rule and its owner's, reached through it: the subject is read
    once, both rules checked on its row (the sample case read three parents again, 39x)."""
    subjects = table(
        "x.subjects",
        [
            column("subject_id", "string", "identifier"),
            column("owner_id", "string", "identifier"),
            column("excluded_yn", "string", "code", excludes_rows_when="Y"),
        ],
        role="dimension",
        key_columns=["subject_id"],
        key_verified=True,
    )
    owners = table(
        "x.owners",
        [
            column("owner_id", "string", "identifier"),
            column("excluded_yn", "string", "code", excludes_rows_when="Y"),
        ],
        role="dimension",
        key_columns=["owner_id"],
        key_verified=True,
    )
    held = table(
        "x.held", [column("subject_id", "string", "identifier"), column("n", "double", "measure")]
    )
    known = snapshot(
        [held, subjects, owners],
        [
            join("x.held", "x.subjects", ("subject_id", "subject_id")),
            join("x.subjects", "x.owners", ("owner_id", "owner_id")),
        ],
    )
    rows = {
        "x.subjects": [("s1", "o1", "N"), ("s2", "o1", "Y"), ("s3", "o2", "N")],
        "x.owners": [("o1", "N"), ("o2", "Y")],
        "x.held": [("s1", 1.0), ("s2", 2.0), ("s3", 4.0)],
    }
    got, compiled = planned(known, count("x.held"), rows)
    # s2 is excluded itself, s3 by its owner.
    assert got == run(known, count("x.held"), rows) == [(1,)]
    assert reads(compiled.sql) == {"held": 1, "subjects": 1, "owners": 1}
