"""A join the analysis measured one to one is followed as a many to one is: a row reads
its parent through it, a rows_in ties by it, and a parent measured to repeat its key is
no join to read through, whatever its cardinality."""

import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from core.query.plan import ResolveError, compile_plan
from core.query.plan.errors import PlanBug
from core.query.plan.nodes import JoinN1, SemiJoin, walk
from core.query.spec import ColumnRef, Dimension, Measure, Period, QuerySpec, RowsIn

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_resolve import SHOP, T
from test_plan_shapes import ROWS
from test_query_semantics import _plain, _ran, loaded

JULY = Period(
    start=date(2026, 7, 1),
    end=date(2026, 7, 31),
    column=ColumnRef(table="dw.orders", column="ordered_on"),
)


def _knowledge(**changed):
    """SHOP with the orders -> users join measured otherwise."""
    return SHOP.model_copy(
        update={
            "joins": [
                j.model_copy(update=changed) if j.child_table == "dw.orders" else j
                for j in SHOP.joins
            ]
        }
    )


def _by_guild(**fields):
    return QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.orders", aggregation="count", label="건수")],
        dimensions=[Dimension(table="dw.users", column="guild_id", label="길드")],
        **fields,
    )


def _rows(knowledge, spec):
    c = compile_plan(knowledge, spec, today_is=T)
    rows = [tuple(_plain(v) for v in r) for r in _ran(loaded(knowledge, ROWS), c.sql)]
    return c, sorted(rows, key=repr)


def test_a_row_reads_its_parent_through_a_one_to_one_join():
    one = _knowledge(cardinality="1:1")
    c, got = _rows(one, _by_guild(period=JULY))
    [join] = [n for n in walk(c.plan) if isinstance(n, JoinN1)]
    assert join.via[-1].evidence.cardinality == "1:1"
    # As through the many to one: July's orders, the cancelled one left out, and the one
    # of no user in no guild.
    assert got == [("g1", 1), (None, 1)]
    _, many = _rows(SHOP, _by_guild(period=JULY))
    assert got == many


def test_a_parent_measured_to_repeat_its_key_is_not_read_through():
    for cardinality in ("N:1", "1:1"):
        repeats = _knowledge(cardinality=cardinality, parent_unique=False)
        with pytest.raises(ResolveError) as refused:
            compile_plan(repeats, _by_guild(), today_is=T)
        assert refused.value.code == "path.none"
    # Not measured (None) is read through, as before the analysis measured it.
    assert compile_plan(_knowledge(parent_unique=None), _by_guild(), today_is=T).sql


def test_rows_elsewhere_tie_to_their_subject_by_a_one_to_one_join():
    one = _knowledge(cardinality="1:1")
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.logs", aggregation="count", label="로그")],
        rows_in=[RowsIn(table="dw.orders")],
    )
    c = compile_plan(one, spec, today_is=T)
    [elsewhere] = [n for n in walk(c.plan) if isinstance(n, SemiJoin)]
    assert elsewhere.subject.id == "dw.users"
    assert [x.name for x in elsewhere.theirs] == ["user_id"]


def test_a_join_node_is_made_for_a_parent_of_one_row_per_key_only():
    c = compile_plan(_knowledge(cardinality="1:1"), _by_guild(), today_is=T)
    [join] = [n for n in walk(c.plan) if isinstance(n, JoinN1)]
    repeated = join.via[-1].evidence.__class__(
        cardinality="1:1", coverage=None, parent_unique=False, inner_safe=True, beaten=()
    )
    with pytest.raises(PlanBug) as bug:
        JoinN1(input=join.input, via=(replace(join.via[-1], evidence=repeated),))
    assert bug.value.code == "bug.node"


def test_a_near_unique_parent_is_read_through_and_said():
    # A few of its keys held by two rows (link_relationships.near_unique): followed, and
    # the answer says how many, its figures as SQL computes them (no dedup).
    near = _knowledge(parent_unique=False, parent_repeats=2)
    c = compile_plan(near, _by_guild(), today_is=T)
    [join] = [n for n in walk(c.plan) if isinstance(n, JoinN1)]
    assert join.via[-1].evidence.parent_repeats == 2
    [said] = [n for n in c.notes if n.code == "join.parent_repeats"]
    assert said.params == {"table": "users", "keys": 2}
    # Named by its label where it has one.
    labelled = near.model_copy(
        update={
            "tables": [
                t.model_copy(update={"label": "유저"}) if t.id == "dw.users" else t
                for t in near.tables
            ]
        }
    )
    named = compile_plan(labelled, _by_guild(), today_is=T).notes
    assert [n.params["table"] for n in named if n.code == "join.parent_repeats"] == ["유저"]
    # Not marked a near key: refused, as a repeating parent always was.
    with pytest.raises(ResolveError):
        compile_plan(_knowledge(parent_unique=False), _by_guild(), today_is=T)
    # The node takes such a parent only marked so.
    assert JoinN1(input=join.input, via=(join.via[-1],)).via[-1].evidence.parent_unique is False
