"""Rows kept one of each thing where nothing says which (definition table cond.one_row, D60, of no
order): the row is picked last, so a number of rows is one of things, each counted once in each
group, and a value of the row is asked only where every row that can be the thing's is asked the
same (plan/any_row.py). The numbers were counted by hand, and the interpreter gives them too.
Synthetic data."""

from collections.abc import Callable
from dataclasses import fields, replace
from typing import Any

import pytest
from oracle.engine import differ

from core.knowledge.model import Filter as MetricFilter
from core.knowledge.model import GeoColumns, MetricKnowledge, RowIdentity
from core.query.plan import PlanBug, PlanRefusal, compile_plan
from core.query.plan.any_row import things_counted
from core.query.plan.bound import BoundComing, BoundMeasure, BoundOnce, BoundOneRow
from core.query.plan.check import changes_meaning, check_i5, check_i12, check_one_rows
from core.query.plan.errors import Unsupported
from core.query.plan.nodes import (
    Aggregate,
    Filter,
    JoinN1,
    JoinPeriods,
    Part,
    Pick,
    Project,
    Ratio,
    RowMarks,
    SemiJoin,
    TimedAgg,
    TimelessAgg,
    read_paths,
    walk,
)
from core.query.spec import (
    Between,
    ColumnRef,
    Condition,
    ConditionTree,
    DatePoint,
    Derived,
    Dimension,
    During,
    Gap,
    InnerQuery,
    LabelBranch,
    Labels,
    Measure,
    Near,
    Overall,
    Period,
    QuerySpec,
    RowsFigure,
    RowsHaving,
    RowsIn,
    Window,
)
from packages.core.tests.test_plan_one_row import (
    BY_DAY,
    CHECK_COLUMNS,
    CHECKED,
    CHECKS,
    DAY,
    JANUARY,
    KEY,
    KEYED,
    LENT,
    LENT_COLUMNS,
    NUMBER,
    ON_DAY,
    ROWS,
    SECOND,
    SENT,
    STATE,
    TO_TOOL,
    TOOL_COLUMNS,
    TOOLS,
    UNKEYED,
    YARD,
    YARD_ROWS,
    A,
    D,
    T,
    answered,
    by_state,
    counted,
    of,
    one,
    scored,
    slept,
)
from packages.core.tests.test_query_semantics import column, join, snapshot, table

OFF = Condition(table=CHECKS, column="state", op="=", value="off")
LONG = Condition(table=CHECKS, column="nights", op=">", value="3")
B = Condition(table=CHECKS, column="no", op="=", value="b")


def rows(*filters, dimensions=(), measures=None, **more) -> QuerySpec:
    """How many of the checks there are, of those the filters keep."""
    return of(*filters, measures=measures or [counted()], dimensions=dimensions, **more)


def derived(op: str, *measures: Measure, **said) -> list[Measure]:
    return [*measures, Measure(label="made", derive=Derived(op=op, of=0, **said))]


def refused(spec: QuerySpec, knowledge=KEYED) -> tuple[str, dict]:
    with pytest.raises(PlanRefusal) as said:
        compile_plan(knowledge, spec, today_is=T)
    return said.value.code, said.value.params


NOT_PLANNED = ("plan.unplanned", {"field": "one_row"})


# The checks' things are the days each number was checked on: a's fifth (ok), a's ninth (off, ok)
# and b's fifth (ok, off). The row of no number is of none.
@pytest.mark.parametrize(
    ("spec", "told"),
    [
        (rows(BY_DAY), [(3,)]),
        # One with rows in two groups is counted in both.
        (rows(BY_DAY, dimensions=[STATE]), [("ok", 3), ("off", 2)]),
        (rows(BY_DAY, dimensions=[SENT]), [(D(2026, 1, 1), 2), (D(2026, 2, 1), 2)]),
        (rows(BY_DAY, dimensions=[by_state(CHECKED)]), [("yes", 3), ("no", 2)]),
        (rows(BY_DAY, dimensions=[NUMBER]), [("a", 2), ("b", 1)]),
        # Kept by what any of its rows is, whether the question asks it or the figure.
        (rows(BY_DAY, OFF), [(2,)]),
        (rows(ConditionTree(all_of=[BY_DAY, OFF])), [(2,)]),
        (rows(measures=[counted(BY_DAY, OFF)]), [(2,)]),
        (rows(BY_DAY, measures=[counted(), counted(OFF)]), [(3, 2)]),
        (rows(OFF, measures=[counted(), counted(BY_DAY)]), [(2, 2)]),
        (rows(BY_DAY, period=JANUARY), [(2,)]),
        (rows(BY_DAY, OFF, period=JANUARY), [(0,)]),
        # Among its own rows alone, and the same thing said twice is one.
        (rows(one(CHECKS, "no", "on_day", among=[OFF])), [(2,)]),
        (rows(one(CHECKS, "no", "on_day", among=[OFF]), one(CHECKS, "on_day", "no")), [(2,)]),
        (rows(one(CHECKS, "no", "on_day", among=[LONG]), BY_DAY, CHECKED), [(2,)]),
        # Beside the rows themselves, of which a figure that asks for no thing is.
        (
            rows(measures=[counted(), counted(BY_DAY, A)], dimensions=[STATE]),
            [("ok", 4, 2), ("off", 2, 1)],
        ),
        # The things with a row that holds a value.
        (rows(BY_DAY, measures=[counted(column="state")]), [(3,)]),
        # Said by one column, a thing has rows of several days.
        (rows(one(CHECKS, "no"), dimensions=[DAY]), [(D(2026, 1, 1), 2)]),
        (rows(one(CHECKS, "on_day"), dimensions=[NUMBER]), [("a", 2), ("b", 1), (None, 1)]),
    ],
)
def test_a_number_of_rows_is_one_of_things_each_counted_once_in_each_group(spec, told):
    assert sorted(answered(spec), key=str) == sorted(told, key=str)
    # Which of its rows is picked says nothing of the number: no key is needed.
    assert sorted(answered(spec, UNKEYED), key=str) == sorted(told, key=str)


AMONG_OFF = one(CHECKS, "no", "on_day", among=[OFF])


@pytest.mark.parametrize(
    "spec",
    [
        rows(AMONG_OFF, CHECKED),
        rows(ConditionTree(all_of=[AMONG_OFF, CHECKED])),
        rows(AMONG_OFF, measures=[counted(), counted(CHECKED)]),
        rows(CHECKED, measures=[counted(AMONG_OFF)]),
        rows(measures=[counted(AMONG_OFF, CHECKED)]),
        rows(AMONG_OFF, one(CHECKS, "no", "on_day", among=[CHECKED])),
    ],
)
def test_another_value_of_what_a_row_is_kept_among_is_no_row_s(spec):
    out = differ(KEYED, spec, ROWS)
    assert (out.kind, out.refusal.split(":")[0]) == ("refused_both", "spec.contradiction")


def test_what_a_row_is_kept_among_is_asked_of_no_row_that_need_not_be_it():
    assert answered(rows(ConditionTree(any_of=[AMONG_OFF, CHECKED]))) == [(6,)]
    assert answered(rows(ConditionTree(none_of=[AMONG_OFF]), CHECKED)) == [(3,)]


def test_a_value_counted_is_of_the_things_that_hold_one():
    rows_of = [
        (1, "a", D(2026, 1, 5), None, None, 1),
        (2, "a", D(2026, 1, 5), None, "ok", 1),
        (3, "b", D(2026, 1, 5), None, None, 1),
    ]
    spec = rows(BY_DAY, measures=[counted(), counted(column="state", label="told")])
    assert answered(spec, rows={CHECKS: rows_of}) == [(2, 1)]


def test_a_number_of_things_beside_a_value_of_the_row_kept():
    """The question's condition read two ways: another row of a thing may be off, and only one of
    its rows has the nights that are added up."""
    nights = Measure(table=CHECKS, aggregation="sum", column="nights", label="nights")
    kept = 2 + 3 + 7  # the least key's of each
    assert answered(rows(BY_DAY, measures=[counted(OFF), nights])) == [(2, kept)]
    two = [counted(OFF), nights.model_copy(update={"filters": [A]})]
    assert answered(rows(BY_DAY, measures=two)) == [(2, 2 + 3)]
    three = [counted(OFF), counted(A, label="of a"), nights]
    assert answered(rows(BY_DAY, measures=three)) == [(2, 2, kept)]
    # Beside each state's number of things, the nights of all the rows kept.
    whole = nights.model_copy(update={"overall": Overall()})
    told = answered(rows(BY_DAY, measures=[counted(), whole], dimensions=[STATE]))
    assert sorted(told) == [("off", 2, kept), ("ok", 3, kept)]
    # Within each number's it is one value, within each state's another row would be another's.
    of_state, of_number = (
        whole.model_copy(update={"overall": Overall(within=[i])}) for i in range(2)
    )
    both = {"dimensions": [STATE, NUMBER]}
    assert refused(rows(BY_DAY, measures=[counted(), of_state], **both)) == NOT_PLANNED
    assert sorted(answered(rows(BY_DAY, measures=[counted(), of_number], **both))) == [
        ("off", "a", 1, 5),
        ("off", "b", 1, 7),
        ("ok", "a", 2, 5),
        ("ok", "b", 1, 7),
    ]
    # Each asks the same of all a thing's rows: of the row kept, both.
    alike = compile_plan(KEYED, rows(BY_DAY, measures=[counted(A), nights]), today_is=T)
    assert "DISTINCT" not in alike.sql
    assert [len(n.own) for n in walk(alike.plan) if isinstance(n, TimelessAgg)] == [1, 0]
    assert answered(rows(BY_DAY, measures=[counted(A), nights])) == [(2, kept)]


def test_a_question_s_own_condition_makes_no_figure_one_of_its_own_rows():
    """An inner query's things are those of its rows, where one of its figures holds by itself to
    the row kept that the question asks for."""
    nights = Measure(table=CHECKS, aggregation="sum", column="nights", label="nights")
    inner = InnerQuery(
        measures=[counted(OFF), nights],
        dimensions=[Dimension(table=CHECKS, column="no", label="no")],
        filters=[BY_DAY],
    )
    each = [Measure(table="over", aggregation="count", label="numbers")]
    spec = QuerySpec(answerable=True, measures=each, over=inner)
    assert answered(spec) == [(2,)]
    said = compile_plan(KEYED, spec, today_is=T)
    assert "over.population" in {n.code for n in said.notes}
    ok = counted(CHECKED, label="ok")
    for asked, own, code in (
        ([BY_DAY], [counted(OFF), ok], "over.population_any"),
        # Held to by a figure in its own words it is one of its own.
        ([], [counted(BY_DAY), slept(BY_DAY)], "over.population_any"),
        ([BY_DAY], [counted(BY_DAY), slept(BY_DAY)], "over.population_any"),
        # One figure alone is no other's.
        ([BY_DAY], [counted(OFF)], "over.population"),
    ):
        those = inner.model_copy(update={"measures": own, "filters": asked})
        said = compile_plan(KEYED, spec.model_copy(update={"over": those}), today_is=T)
        assert code in {n.code for n in said.notes}


@pytest.mark.parametrize(
    ("measures", "dimensions", "made"),
    [
        # Two numbers of one group: no thing is in both where each asks what all its rows say.
        (derived("sum", counted(BY_DAY, A), counted(BY_DAY, B), other=1), [], [(2, 1, 3)]),
        (derived("sum", counted(BY_DAY, OFF), counted(BY_DAY, B), other=1), [], None),
        (derived("sum", counted(BY_DAY, A), counted(BY_DAY, CHECKED), other=1), [], None),
        (derived("sum", counted(BY_DAY, column="state"), counted(BY_DAY), other=1), [], None),
        (derived("sum", counted(BY_DAY, SECOND), counted(BY_DAY), other=1), [], None),
        (derived("sum", counted(one(CHECKS, "no", among=[OFF])), counted(), other=1), [], None),
        (derived("difference", counted(BY_DAY), counted(BY_DAY, OFF), other=1), [], [(3, 2, 1)]),
        # Over the groups: none of its things is in two.
        # (The row of no number is of none, and a group of its own where only a figure asks it.)
        (
            derived("share", counted(BY_DAY)),
            [NUMBER],
            [("a", 2, 2 / 3), ("b", 1, 1 / 3), (None, 0, 0)],
        ),
        (derived("share", counted(BY_DAY)), [STATE], None),
        (derived("running_total", counted(BY_DAY)), [DAY], [(D(2026, 1, 1), 3, 3)]),
        (derived("running_total", counted(BY_DAY)), [SENT], None),
        # What they are picked among at one value is no other of any row.
        (
            derived("share", counted(one(CHECKS, "no", among=[CHECKED]))),
            [STATE],
            [("off", 0, 0), ("ok", 2, 1)],
        ),
    ],
)
def test_numbers_of_things_are_added_up_only_where_no_thing_is_counted_twice(
    measures, dimensions, made
):
    spec = rows(measures=measures, dimensions=dimensions)
    if made is not None:
        assert sorted(answered(spec), key=str) == [pytest.approx(row) for row in made]
        return
    out = differ(KEYED, spec, {CHECKS: []})
    assert (out.kind, out.refusal.split(":")[0]) == ("refused_both", "derive.not_additive")


def state(op: str, *values: str) -> Condition:
    value = [*values] if op == "in" else values[0]
    return Condition(table=CHECKS, column="state", op=op, value=value)


THREE_NIGHTS = {"expression": {"column": {"table": CHECKS, "column": "nights"}}, "value": 3}


@pytest.mark.parametrize(
    ("among", "alike"),
    [
        (state("=", "ok"), True),
        (state("in", "ok"), True),
        (ConditionTree(all_of=[LONG, CHECKED]), True),
        (state("!=", "off"), False),
        (state("in", "ok", "off"), False),
        (ConditionTree(any_of=[CHECKED, LONG]), False),
        (ConditionTree(none_of=[OFF]), False),
        (ConditionTree.model_validate({"compared": {**THREE_NIGHTS, "op": ">="}}), False),
    ],
)
def test_all_the_rows_a_thing_is_picked_among_are_of_one_state_where_that_is_its_value(
    among, alike
):
    """Each number's checks as one, broken down by their state."""
    spec = rows(one(CHECKS, "no", among=[among]), dimensions=[STATE])
    [m] = compile_plan(KEYED, spec, today_is=T).bound.measures
    assert m.once.spread is not alike
    share = spec.model_copy(update={"measures": derived("share", counted())})
    out = differ(KEYED, share, ROWS)
    assert out.kind == ("match" if alike else "refused_both"), out.refusal


def test_what_the_question_picks_among_is_the_same_of_all_its_figures():
    """The things of each figure are among the rows that are ok, so that a figure of those that are
    ok asks nothing of its own; the same words of one figure alone tell its things apart."""
    among = one(CHECKS, "no", among=[CHECKED])
    ok, every = counted(CHECKED, label="ok"), counted()
    assert answered(rows(among, measures=derived("sum", ok, every, other=1))) == [(2, 2, 4)]
    alone = rows(measures=derived("sum", counted(among), counted(one(CHECKS, "no")), other=1))
    assert refused(alone)[0] == "derive.not_additive"


def test_the_groups_of_the_rows_kept_are_told_with_no_figure():
    """(A question of no figure is none of the interpreter's: the rows by hand alone.)"""
    for more, told in (
        ({"dimensions": [NUMBER]}, [("a",), ("b",)]),
        ({"dimensions": [NUMBER], "period": ON_DAY}, [("a",), ("b",)]),
        ({"dimensions": [DAY]}, [(D(2026, 1, 1),)]),
    ):
        assert sorted(differ(KEYED, of(BY_DAY, measures=[], **more), ROWS).actual) == told
    assert refused(of(BY_DAY, measures=[], dimensions=[NUMBER], period=JANUARY)) == NOT_PLANNED


def test_the_row_kept_of_each_thing_among_those_an_order_keeps():
    """Each number's last check, and of those one of each day and row: the same two."""
    last, each = one(CHECKS, "no", by="on_day"), one(CHECKS, "no", "on_day", "id")
    assert answered(of(last, each)) == [(2, 5 + 11)]
    assert refused(of(last, BY_DAY)) == NOT_PLANNED


def test_a_value_of_a_row_that_nothing_tells_from_another_is_refused():
    named = [t.model_copy(update={"label": "checks made"}) for t in UNKEYED.tables]
    for knowledge, label in (
        (UNKEYED, CHECKS),
        (UNKEYED.model_copy(update={"tables": named}), "checks made"),
    ):
        said = {"table": CHECKS, "table_label": label, "each": "no, on_day"}
        assert refused(of(BY_DAY), knowledge) == ("condition.one_row_order", said)


def said_of(spec: QuerySpec, knowledge=KEYED) -> list[tuple[str, dict]]:
    plan = compile_plan(knowledge, spec, today_is=T)
    return [(n.code, n.params) for n in plan.notes if n.code.startswith("one_row.")]


def test_the_answer_says_that_rows_of_one_thing_were_counted_once():
    each = {"each": "no, on_day"}
    assert said_of(rows(BY_DAY)) == [("one_row.once", {"measure": "rows", **each})]
    apart = ("one_row.once_per_group", {"measure": "rows", **each})
    assert said_of(rows(BY_DAY, dimensions=[STATE])) == [apart]
    assert said_of(rows(BY_DAY, dimensions=[NUMBER]))[0][0] == "one_row.once"
    # Said once of the figures it is so of; a ratio's two are one.
    off, kept = counted(OFF, label="off"), {"measure": "rows, off", **each}
    assert said_of(rows(BY_DAY, measures=[counted(), off])) == [("one_row.once", kept)]
    two = rows(measures=[counted(), counted(BY_DAY, label="days")])
    assert said_of(two) == [("one_row.once", {"measure": "days", **each})]
    rate = [Measure(metric=f"{VISITS}.rate", label="rate")]
    assert said_of(visits("slot", measures=rate), KNOWN) == [
        ("one_row.once", {"measure": "rate", "each": "slot"})
    ]
    # Beside a value of the row of the least key, what that value is of is named and no more: not
    # what the number of things asks, and not what every row of a thing says.
    both = compile_plan(
        KEYED, rows(BY_DAY, measures=[counted(OFF), slept()], dimensions=[NUMBER]), today_is=T
    )
    assert [n.params["columns"] for n in both.notes if n.code == "one_row.unordered"] == ["nights"]


@pytest.mark.parametrize(
    ("which", "told"),
    [
        (one(CHECKS, "no", among=[OFF]), "checks.no is not null 그리고 checks.state = off"),
        (
            one(CHECKS, "no", among=[ConditionTree(any_of=[OFF, LONG])]),
            "checks.no is not null 그리고 (checks.state = off 또는 checks.nights > 3)",
        ),
        (one(CHECKS, "no", by="on_day"), "checks.on_day = no마다 가장 늦은 checks의 on_day"),
    ],
)
def test_the_answer_says_what_a_row_has_to_be(which, told):
    """Of no order, that it can be a thing's: no row is said to be the one of the least key."""
    plan = compile_plan(KEYED, rows(which), today_is=T)
    assert [n.text for n in plan.notes if n.code == "filter.tree"] == [f"{told}인 행만 셌습니다."]
    assert "one_row.unordered" not in {n.code for n in plan.notes}


def _named(knowledge, spec: QuerySpec) -> list[dict]:
    plan = compile_plan(knowledge, spec, today_is=T)
    return [n.params for n in plan.notes if n.code == "one_row.unordered"]


def _numbered(aggregation: str, left: ColumnRef, right, table_: str = CHECKS) -> Measure:
    of_right = right if isinstance(right, dict) else {"column": right.model_dump()}
    number_ = {"op": "*", "left": {"column": left.model_dump()}, "right": of_right}
    said = {"table": table_, "aggregation": aggregation, "label": "number", "expression": number_}
    return Measure.model_validate(said)


def test_what_is_read_of_a_row_kept_in_no_order_is_named():
    """Of the one of the least key: another row of its thing may hold another value."""
    words = {"no": "number", "on_day": "day", "nights": "stay", "id": "line"}
    named = [c.model_copy(update={"label": words.get(c.name)}) for c in CHECK_COLUMNS]
    book = snapshot([table(CHECKS, named, label="check book", **KEY)])
    nights = ColumnRef(table=CHECKS, column="nights")
    said = {"table": "check book", "each": "number, day", "key": "line"}
    assert _named(book, rows(BY_DAY, measures=[slept()])) == [said | {"columns": "stay"}]
    twice = _numbered("sum", nights, {"number": 2})
    assert _named(book, rows(BY_DAY, measures=[twice])) == [said | {"columns": "stay"}]
    states = counted(aggregation="count_distinct", column="state", label="states")
    both = rows(BY_DAY, measures=[twice, states, slept()])
    assert _named(book, both) == [said | {"columns": "stay, state"}]
    last = counted(aggregation="last", column="state", by="sent_on", label="last")
    assert _named(book, rows(BY_DAY, measures=[last])) == [said | {"columns": "state, sent_on"}]
    # What says the thing is the same of any of its rows.
    newest = counted(aggregation="max", column="on_day", label="newest")
    assert _named(book, rows(BY_DAY, measures=[newest])) == []
    # A parent's is named as its own.
    lent = ColumnRef(table=LENT, column="nights")
    weighed = _numbered("sum", lent, ColumnRef(table=TOOLS, column="weight"), LENT)
    spec = QuerySpec(answerable=True, measures=[weighed], filters=[one(LENT, "on_day")])
    [told] = _named(YARD, spec)
    assert (told["table"], told["columns"]) == ("lent", "nights, tools.weight")


@pytest.mark.parametrize(
    ("which", "figure", "of_rows", "of_what"),
    [
        (
            one(CHECKS, "no"),
            counted(),
            "any row per checks.no",
            "count(distinct d.checks.no)",
        ),
        (
            one(CHECKS, "no", "on_day", among=[LONG]),
            counted(column="state"),
            "any row per checks.no, checks.on_day of (d.checks.nights > 3)",
            "count(distinct d.checks.no, d.checks.on_day where d.checks.state is not null)",
        ),
        (
            one(CHECKS, "no", by="on_day", among=[LONG]),
            counted(column="state"),
            "the first row per checks.no by checks.on_day desc, checks.id desc"
            " of (d.checks.nights > 3)",
            "count(d.checks.state)",
        ),
    ],
)
def test_the_plan_tells_what_is_counted(which, figure, of_rows, of_what):
    plan = compile_plan(KEYED, rows(which, measures=[figure]), today_is=T)
    tree = str(plan.explain)
    assert f"predicate: {of_rows}  <- filters[0]" in tree
    assert f"m0={of_what} <- measures[0]" in tree
    # No row is numbered for a number of things, and one column is counted as it is.
    things = "distinct" in of_what
    assert ("RowMarks" in tree, "ROW_NUMBER" in plan.sql) == (not things, not things)
    assert ("COUNT(DISTINCT" in plan.sql) == things
    assert ("ROW(" in plan.sql) == ("d.checks.no, " in of_what)


# --------------------------------------------------------------------------------------
# What tells a thing's rows apart
# --------------------------------------------------------------------------------------

VISITS, PEOPLE, CALLS, STAYS = "d.visits", "d.people", "d.calls", "d.stays"
DAILY, SHOPS = "d.daily", "d.shops"
PLACE = GeoColumns(lat="lat", lng="lng")
GROUND = [column("lat", "double", "other"), column("lng", "double", "other")]
OF_X = [MetricFilter(column="kind", op="=", value="x")]


def metric(name: str, aggregation: str, column: str | None = None, **said) -> MetricKnowledge:
    said = {"table": VISITS, "target_column": column, "time_column": None} | said
    return MetricKnowledge(
        id=f"{VISITS}.{name}", name=name, label=name, aggregation=aggregation, **said
    )


KNOWN = snapshot(
    [
        table(
            VISITS,
            [
                column("id", "bigint", "identifier"),
                column("slot", "string", "code"),
                column("who", "string", "identifier"),
                column("card", "string", "identifier"),
                column("day", "date", "time"),
                column("sent_on", "date", "time"),
                column("kind", "string", "code"),
                column("nights", "bigint", "measure"),
                *GROUND,
            ],
            key_columns=["id"],
            key_verified=True,
            geo=PLACE,
            row_identities=[RowIdentity(column="who", marker="-", instead="card")],
        ),
        table(
            PEOPLE,
            [
                column("who", "string", "identifier"),
                column("joined_on", "date", "time"),
                column("town", "string", "code"),
            ],
            "dimension",
            key_columns=["who"],
            key_verified=True,
        ),
        table(
            CALLS,
            [
                column("id", "bigint", "identifier"),
                column("who", "string", "identifier"),
                column("day", "date", "time"),
                column("kind", "string", "code"),
                column("minutes", "bigint", "measure"),
                column("slot", "string", "code"),
            ],
            key_columns=["id"],
            key_verified=True,
        ),
        table(
            STAYS,
            [
                column("who", "string", "identifier"),
                column("since", "date", "time"),
                column("till", "date", "time"),
            ],
        ),
        table(
            DAILY,
            [
                column("base_dt", "date", "time", partition_key=True),
                column("who", "string", "identifier"),
                column("grade", "string", "code"),
            ],
            "snapshot",
            temporal_partition_keys=["base_dt"],
            latest_partition={"base_dt": "2026-07-29"},
            key_columns=["base_dt", "who"],
            key_verified=True,
        ),
        table(SHOPS, [column("shop", "string", "identifier"), *GROUND], "dimension", geo=PLACE),
    ],
    [
        join(VISITS, PEOPLE, ("who", "who")),
        join(CALLS, PEOPLE, ("who", "who")),
        join(STAYS, PEOPLE, ("who", "who")),
        join(VISITS, DAILY, ("who", "who")).model_copy(update={"aligned_on": ("day", "base_dt")}),
    ],
    [
        metric("late", "sum", "nights", time_column="sent_on"),
        metric("late_rows", "count", time_column="sent_on"),
        metric("own", "sum", "nights", filters=OF_X),
        metric("own_rows", "count", filters=OF_X),
        metric("rate", "count", filters=OF_X, divide_by=f"{VISITS}.all_rows"),
        metric("all_rows", "count"),
    ],
)
KIND = Condition(table=VISITS, column="kind", op="!=", value="x")
MONTH = Period(
    start=D(2026, 7, 1), end=D(2026, 7, 31), column=ColumnRef(table=VISITS, column="day")
)


def at(table_: str, name: str) -> ColumnRef:
    return ColumnRef(table=table_, column=name)


def by(name: str, table_: str = VISITS, **said) -> dict[str, Any]:
    return {"dimensions": [Dimension(table=table_, column=name, label="by", **said)]}


def labelled(when) -> dict[str, Any]:
    labels = Labels(branches=[LabelBranch(when=when, label="yes")], otherwise="no")
    return {"dimensions": [Dimension(table=VISITS, label="by", labels=labels)]}


CALLED = RowsIn(table=CALLS, subject=PEOPLE)
NEXT = RowsIn(table=CALLS, subject=PEOPLE, date="day", of=at(VISITS, "day"), after=1)
SOON = CALLED.model_copy(
    update={"date": "day", "of": at(VISITS, "day"), "start_days": 0, "end_days": 7}
)
SINCE = Window(column=at(VISITS, "day"), anchor=at(PEOPLE, "joined_on"), end_days=90)
LAST_CALL = Window(
    column=at(VISITS, "day"),
    anchor=at(CALLS, "day"),
    anchor_pick="latest",
    per=PEOPLE,
    end_days=90,
)
LASTING = During(column=at(VISITS, "day"), table=STAYS, start="since", end="till", per=PEOPLE)
FIRST_CALL = Between(
    start=DatePoint(table=VISITS, column="sent_on"),
    end=DatePoint(table=CALLS, column="day", pick="earliest", per=PEOPLE),
)

GROUP, OWN, EVERY = "group", "own", "every"
# What a question reads of a row, the columns it reads, and of what: which group the row is in,
# what one figure asks, or what every figure does.
READ: dict[str, tuple[dict[str, Any], list[str], str]] = {
    "a breakdown": (by("kind"), ["kind"], GROUP),
    "ranges": (by("nights", bins=[1, 3]), ["nights"], GROUP),
    "a month": (by("day", time_grain="month"), ["day"], GROUP),
    "an identifier another stands in for": (by("who"), ["who", "card"], GROUP),
    "a label": (labelled(KIND), ["kind"], GROUP),
    "a parent's": (by("town", PEOPLE), ["who"], GROUP),
    "a parent's of the row's own day": (by("grade", DAILY), ["who", "day"], GROUP),
    "rows elsewhere, broken down": (by("", rows_in=CALLED), ["who", "card"], GROUP),
    "a month later, broken down": (by("", rows_in=NEXT), ["who", "card", "day"], GROUP),
    "a condition": ({"filters": [KIND]}, ["kind"], EVERY),
    "a period": ({"period": MONTH}, ["day"], EVERY),
    "rows elsewhere": ({"rows_in": [CALLED]}, ["who", "card"], EVERY),
    "a month later": ({"rows_in": [NEXT]}, ["who", "card", "day"], EVERY),
    "days after": ({"rows_in": [SOON]}, ["who", "card", "day"], EVERY),
    "a window": ({"windows": [SINCE]}, ["day", "who"], EVERY),
    "a window of a day picked": ({"windows": [LAST_CALL]}, ["day", "who", "card"], EVERY),
    "a place": (
        {"near": [Near(table=VISITS, target=SHOPS, within_m=100)]},
        ["lat", "lng"],
        EVERY,
    ),
    "a figure's condition": ({"own": {"filters": [KIND]}}, ["kind"], OWN),
    "a figure's rows elsewhere": ({"own": {"rows_in": [CALLED]}}, ["who", "card"], OWN),
}


def visits(*each: str, **parts) -> QuerySpec:
    """The visits and the nights of the ones kept, one of each thing said by `each`."""
    kept = [one(VISITS, *each), *parts.pop("filters", [])]
    return QuerySpec(answerable=True, filters=kept, **parts)


def number(**said) -> Measure:
    return Measure(table=VISITS, **({"aggregation": "count", "label": "visits"} | said))


def total(**said) -> Measure:
    said = {"aggregation": "sum", "column": "nights", "label": "nights"} | said
    return Measure(table=VISITS, **said)


def once_of(spec: QuerySpec):
    bound = compile_plan(KNOWN, spec, today_is=T).bound
    assert bound is not None
    [m] = bound.measures
    assert m.once is not None
    return m.once


@pytest.mark.parametrize("read", READ)
def test_a_row_is_asked_only_what_all_the_rows_of_its_thing_say(read):
    parts, columns, whose = READ[read]
    own = parts.get("own", {})
    parts = {k: v for k, v in parts.items() if k != "own"}

    def asked(m: Measure, *each: str) -> QuerySpec:
        # `slot`: a column that no part reads, beside those that say the thing.
        return visits("slot", *each, measures=[m], **parts)

    told = once_of(asked(number(**own), *columns))
    assert (told.spread, told.mixed) == (False, False)
    compile_plan(KNOWN, asked(total(**own), *columns), today_is=T)
    for missing in columns:
        each = [c for c in columns if c != missing]
        once = once_of(asked(number(**own), *each))
        assert (once.spread, once.mixed) == (whose == GROUP, whose == OWN), missing
        assert refused(asked(total(**own), *each), KNOWN) == NOT_PLANNED, missing


def test_a_stretch_of_days_is_asked_of_a_row_too():
    """(No tree is planned beside one yet, plan/resolve._unplanned: asked of what is bound.)"""
    lasting = QuerySpec(answerable=True, measures=[total()], during=LASTING)
    asked = compile_plan(KNOWN, lasting, today_is=T).bound

    def kept(*each: str):
        bound = compile_plan(KNOWN, visits(*each, measures=[total()]), today_is=T).bound
        return replace(asked, filters=bound.filters)

    read = ["day", "who", "card"]
    assert things_counted(kept("slot", *read)) == kept("slot", *read)
    for missing in read:
        with pytest.raises(Unsupported) as said:
            things_counted(kept("slot", *(c for c in read if c != missing)))
        assert said.value.params == {"field": "one_row"}


@pytest.mark.parametrize(
    ("own", "columns"),
    [({"column": "kind"}, ["kind"]), ({"between": FIRST_CALL}, ["sent_on", "who", "card"])],
)
def test_what_a_number_asks_by_itself_tells_its_things_apart(own, columns):
    """Whether the row holds the value counted, or the two days a time between is of."""
    counts = [number(**own)]
    assert not once_of(visits("slot", *columns, measures=counts)).mixed
    for missing in columns:
        each = [c for c in columns if c != missing]
        assert once_of(visits("slot", *each, measures=counts)).mixed, missing


def test_a_window_of_a_number_s_own_is_taken_to_tell_its_things_apart():
    each = ("slot", "day", "who")
    assert not once_of(visits(*each, measures=[number()], windows=[SINCE])).mixed
    assert once_of(visits(*each, measures=[number(window=SINCE)])).mixed
    # A value of the row kept in it is told where the window is of all the rows of its thing.
    compile_plan(KNOWN, visits(*each, measures=[total(window=SINCE)]), today_is=T)
    for others in (("slot", "day"), ("slot", "who")):
        assert refused(visits(*others, measures=[total(window=SINCE)]), KNOWN) == NOT_PLANNED


def test_a_relationship_is_of_all_the_rows_of_a_thing_said_by_it_alone():
    town = by("town", PEOPLE)
    assert not once_of(visits("who", measures=[number()], **town)).spread
    assert once_of(visits("slot", measures=[number()], **town)).spread


def test_a_value_every_row_holds_tells_none_apart():
    assert not once_of(visits("slot", measures=[number(column="id")])).mixed
    assert once_of(visits("slot", measures=[number(column="kind")])).mixed


def test_the_days_a_value_of_the_row_kept_is_between_are_its_own():
    """The days from a visit sent to its person's first call, of the visit of the least key."""
    seen = [
        (i, slot, "a", None, D(2026, 7, 1), sent, "x", 1, None, None)
        for i, (slot, sent) in enumerate(
            [("s", D(2026, 6, 28)), ("s", D(2026, 6, 1)), ("t", D(2026, 6, 30))]
        )
    ]
    waited = Measure(table=VISITS, aggregation="avg", between=FIRST_CALL, label="days")
    spec = visits("slot", measures=[waited])
    assert answered(spec, KNOWN, CALL_ROWS | {VISITS: seen}) == [((3 + 1) / 2,)]


def test_the_day_a_metric_is_dated_by_is_the_one_its_rows_are_told_by():
    month = by("day", time_grain="month")
    dated = {"measures": [Measure(metric=f"{VISITS}.late", label="late")]}
    of_rows = {"measures": [Measure(metric=f"{VISITS}.late_rows", label="late")]}
    period = MONTH.model_copy(update={"column": None})
    for parts, spread in ((month, True), ({"period": period}, False)):
        compile_plan(KNOWN, visits("slot", "sent_on", **parts, **dated), today_is=T)
        assert refused(visits("slot", "day", **parts, **dated), KNOWN) == NOT_PLANNED
        assert once_of(visits("slot", "sent_on", **parts, **of_rows)).spread is False
        assert once_of(visits("slot", "day", **parts, **of_rows)).spread is spread
    assert once_of(visits("slot", "kind", **by("kind"), **of_rows)).spread is False


def test_a_ratio_is_of_things_over_things():
    """The visits of kind x over all of them, one of each slot: of s two in kind x, of t none."""
    seen = [
        (i, slot, "a", None, D(2026, 7, 1), None, kind, 1, None, None)
        for i, (slot, kind) in enumerate([("s", "x"), ("s", "x"), ("t", "y"), ("t", "y")])
    ]
    rate = [Measure(metric=f"{VISITS}.rate", label="rate")]
    rows_of = CALL_ROWS | {VISITS: [*seen, (9, "t", "a", None, None, None, "y", 1, None, None)]}
    assert answered(visits("slot", measures=rate), KNOWN, rows_of) == [(1 / 2,)]


def test_a_metric_s_own_condition_is_the_figure_s():
    own, of_rows = (Measure(metric=f"{VISITS}.{n}", label=n) for n in ("own", "own_rows"))
    compile_plan(KNOWN, visits("slot", "kind", measures=[own]), today_is=T)
    assert refused(visits("slot", measures=[own]), KNOWN) == NOT_PLANNED
    assert once_of(visits("slot", "kind", measures=[of_rows])).mixed is False
    assert once_of(visits("slot", measures=[of_rows])).mixed is True


def test_a_time_since_the_row_before_is_of_the_rows_kept():
    gap = Gap(by="day", per="who")
    waited = Measure(table=VISITS, aggregation="avg", gap=gap, label="waited")
    waits = waited.model_copy(update={"aggregation": "count"})
    for m in (waited, waits):
        for each in (("slot", "day"), ("slot", "who")):
            assert refused(visits(*each, measures=[m]), KNOWN) == NOT_PLANNED


def test_a_case_of_a_number_chooses_by_what_all_the_rows_of_a_thing_say():
    assert answered(rows(BY_DAY, measures=[scored(A)])) == [(2 + 3,)]
    assert refused(rows(BY_DAY, measures=[scored(CHECKED)])) == NOT_PLANNED


# --------------------------------------------------------------------------------------
# A condition a row need not hold, things of several kinds, rows of another table
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("spec", "told"),
    [
        # Whether a row is the one of its thing: the row of the least key, 1, 2 and 4.
        (rows(ConditionTree(any_of=[BY_DAY, A])), [(4,)]),
        (rows(ConditionTree(none_of=[BY_DAY])), [(2,)]),
        (rows(BY_DAY, ConditionTree(any_of=[BY_DAY, A])), [(3,)]),
        (rows(dimensions=[by_state(BY_DAY)]), [("yes", 3), ("no", 3)]),
        (rows(ConditionTree(any_of=[BY_DAY, CHECKED])), None),
        (rows(ConditionTree(none_of=[BY_DAY]), dimensions=[STATE]), None),
        (rows(dimensions=[by_state(BY_DAY), STATE]), None),
        # A value counted is asked of it too.
        (rows(ConditionTree(any_of=[BY_DAY, A]), measures=[counted(column="on_day")]), [(4,)]),
        (rows(ConditionTree(any_of=[BY_DAY, A]), measures=[counted(column="state")]), None),
        # Of things said by other columns there is no one number, nor beside an order's.
        (rows(BY_DAY, one(CHECKS, "state")), None),
        (rows(BY_DAY, measures=[counted(one(CHECKS, "no"))]), None),
    ],
)
def test_a_row_that_need_not_be_the_one_is_asked_whether_it_is(spec, told):
    if told is None:
        assert refused(spec) == NOT_PLANNED
        return
    assert sorted(answered(spec)) == sorted(told)
    # Another one each time, where the rows have no key.
    out = differ(UNKEYED, spec, {CHECKS: []})
    assert (out.kind, out.refusal.split(":")[0]) == ("refused_both", "condition.one_row_order")


def test_a_number_of_things_among_the_rows_kept_by_an_order():
    """The last check of each state, and of those each number's days once."""
    last = one(CHECKS, "state", by="on_day")
    assert answered(rows(last, BY_DAY)) == [(1,)]
    assert answered(rows(last, BY_DAY, dimensions=[NUMBER])) == [("a", 1)]


def test_things_of_a_parent_are_left_to_another_path():
    loans = Measure(table=LENT, aggregation="count", label="loans")
    nights = Measure(table=LENT, aggregation="sum", column="nights", label="nights")
    for measure in (loans, nights):
        for kept in ([one(TOOLS, "shed")], [one(LENT, "tool"), one(TOOLS, "tool")]):
            spec = QuerySpec(answerable=True, measures=[measure], filters=kept)
            assert refused(spec, YARD) == NOT_PLANNED


def test_the_loans_of_a_day_are_counted_once_for_each_shed_that_lent_that_day():
    loans = Measure(table=LENT, aggregation="count", label="loans")
    shed = Dimension(table=TOOLS, column="shed", label="shed")
    by_day = one(LENT, "on_day")

    def lent(*filters, dimensions=()) -> QuerySpec:
        said = {"filters": [by_day, *filters], "dimensions": list(dimensions)}
        return QuerySpec(answerable=True, measures=[loans], **said)

    # s lent on both days, r on the second (its other tool is retired); a loan of no tool too.
    assert sorted(answered(lent(dimensions=[shed]), YARD, YARD_ROWS), key=str) == [
        ("r", 1),
        ("s", 2),
        (None, 1),
    ]
    heavy = Condition(table=TOOLS, column="weight", op=">", value="6")
    assert answered(lent(heavy), YARD, YARD_ROWS) == [(1,)]


CALL = one(CALLS, "slot", "day")
WEB = Condition(table=CALLS, column="kind", op="=", value="web")


def called(*each: str, **said) -> QuerySpec:
    """The people with calls, one kept of each thing said by `each`."""
    kept = CALLED.model_copy(update={"kept": [one(CALLS, *each)], **said})
    people = [Measure(table=PEOPLE, aggregation="count", label="people")]
    return QuerySpec(answerable=True, measures=people, rows_in=[kept])


LAST_ONE = one(CALLS, "who", by="day")
LATEST_CALL = CALLED.model_copy(update={"kept": [LAST_ONE]})
CALL_ROWS = {
    PEOPLE: [(who, D(2026, 1, 1), "t") for who in "abc"],
    VISITS: [],
    CALLS: [
        (1, "a", D(2026, 7, 1), "web", 1, "s"),
        (2, "a", D(2026, 7, 1), "app", 2, "s"),
        (3, "b", D(2026, 7, 1), "app", 4, "s"),
        (4, "a", D(2026, 7, 2), "app", 8, "s"),
        (5, "b", D(2026, 7, 2), None, 16, "u"),
        (6, "c", D(2026, 7, 3), "web", 32, None),
    ],
}


def coming(op: str, value: float, aggregation: str = "count", name: str | None = None):
    return {"having": RowsHaving(aggregation=aggregation, column=name, op=op, value=value)}


def made(*figures: RowsFigure, value: float = 1, op: str = ">=") -> dict[str, Any]:
    formula = None
    if len(figures) > 1:
        sides = {"left": {"measure": 0}, "right": {"measure": 1}}
        formula = {"op": "+", **sides}
    said = {"aggregation": "made", "figures": figures, "formula": formula}
    return {"having": RowsHaving.model_validate({**said, "op": op, "value": value})}


ALL = RowsFigure(aggregation="count")
WEBBED = RowsFigure(aggregation="count", filters=[WEB])
MINUTES = RowsFigure(aggregation="sum", column="minutes")
JULY = Period(start=D(2026, 7, 2), end=D(2026, 7, 3))


@pytest.mark.parametrize(
    ("spec", "people"),
    [
        # Of a slot's day two people have a row of one thing: each has it.
        (called("slot", "day"), 2),
        (called("slot", "day", filters=[WEB]), 1),
        (called("slot", "day", period=JULY), 2),
        (called("slot", "day", present=False), 1),
        # How many things: a's two, b's two; of those with a kind, a's two and b's one.
        (called("slot", "day", **coming(">=", 2)), 2),
        (called("slot", "day", **coming(">=", 3)), 0),
        (called("slot", "day", **coming(">=", 2, name="kind")), 1),
        (called("slot", "day", **made(ALL, value=2)), 2),
        (called("slot", "day", **made(WEBBED)), 1),
        (called("slot", "day", **made(ALL, WEBBED, value=3)), 1),
        # What they come to by a value of the row is of the row kept: whose it is says the thing.
        (called("slot", "day", **coming(">=", 1, "sum", "minutes")), None),
        (called("slot", "day", "who", **coming(">=", 20, "sum", "minutes")), 1),
        (called("slot", "day", **made(MINUTES)), None),
        (called("slot", "who", **made(MINUTES, value=5)), 1),
        (called("slot", "who", period=JULY, **made(MINUTES)), None),
        (called("slot", "who", "day", period=JULY, **made(MINUTES, value=9)), 1),
        (called("slot", "who", filters=[WEB], **made(MINUTES)), None),
        (called("slot", "who", **made(MINUTES.model_copy(update={"filters": [WEB]}))), None),
        # The things by one figure's own condition, and the minutes of the row kept, together.
        # (a: one of its things with a web call and one minute; b: two things and twenty.)
        (called("slot", "who", **made(WEBBED, MINUTES, value=2, op="=")), 1),
        (called("slot", "who", **made(ALL, MINUTES, value=22, op="=")), 1),
    ],
)
def test_the_rows_a_subject_has_elsewhere_are_of_things_too(spec, people):
    if people is None:
        assert refused(spec, KNOWN) == NOT_PLANNED
        return
    assert answered(spec, KNOWN, CALL_ROWS) == [(people,)]


@pytest.mark.parametrize(
    ("each", "column", "people"),
    [
        # The other rows of each thing: a's app call of the first day alone.
        (("slot", "day", "who"), None, 1),
        (("slot", "day", "who"), "slot", 1),
        (("slot", "day", "who"), "id", 1),
        (("slot", "day", "who"), "kind", None),
        (("slot", "day"), None, None),
    ],
)
def test_the_rows_elsewhere_that_are_not_the_one_are_asked_what_all_of_a_thing_say(
    each, column, people
):
    others = {"kept": [ConditionTree(none_of=[one(CALLS, *each)])]}
    spec = called("slot", **others, **coming(">=", 1, name=column))
    if people is None:
        assert refused(spec, KNOWN) == NOT_PLANNED
    else:
        assert answered(spec, KNOWN, CALL_ROWS) == [(people,)]


def test_what_is_read_of_a_row_elsewhere_kept_in_no_order_is_named():
    said = {"table": "calls", "each": "slot, who", "key": "id", "columns": "minutes"}
    twenty = coming(">=", 20, "sum", "minutes")
    for spec in (
        called("slot", "who", **twenty),
        called("slot", "who", **made(MINUTES)),
        called("slot", "who", **made(MINUTES, MINUTES)),
    ):
        assert _named(KNOWN, spec) == [said]
    # That there is one, how many there are, and what says the thing ask none of them.
    others = {"kept": [ConditionTree(none_of=[one(CALLS, "slot", "who")])]}
    for more in ({}, coming(">=", 2), others, others | coming(">=", 1, name="slot")):
        assert _named(KNOWN, called("slot", "who", **more)) == []


def test_the_things_with_a_time_between_two_days_are_those_with_a_row_of_both():
    """Each person's visits as one: of a two sent and one not, of b one, of z who never called."""
    of = [("a", D(2026, 7, 1)), ("a", D(2026, 7, 2)), ("a", None), ("b", D(2026, 7, 1))]
    of += [("z", D(2026, 7, 1)), (None, D(2026, 7, 1))]
    seen = [
        (i, "s", who, None, D(2026, 7, 1), sent, "x", 1, None, None)
        for i, (who, sent) in enumerate(of)
    ]
    waits = number(between=FIRST_CALL, label="waits")
    spec = visits("who", measures=[number(), waits])
    assert answered(spec, KNOWN, CALL_ROWS | {VISITS: seen}) == [(3, 2)]


def test_what_a_subject_s_rows_come_to_is_said_in_things():
    plan = compile_plan(KNOWN, called("slot", "day", **coming(">=", 2, name="kind")), today_is=T)
    [said] = [n for n in plan.notes if n.code == "rows_in.having"]
    assert said.params["figure"].text == (
        "calls.kind is not null인 행의 calls.slot, calls.day 고유 수"
    )
    assert "count(distinct d.calls.slot, d.calls.day where d.calls.kind is not null) >= 2" in str(
        plan.explain
    )
    plan = compile_plan(KNOWN, called("slot", **made(ALL, value=2)), today_is=T)
    [said] = [n for n in plan.notes if n.code == "rows_in.having"]
    assert said.params["figure"].text == "calls.slot 고유 수"
    for more, told in (
        (coming(">=", 2), "count(*) >= 2"),
        (coming(">=", 9, "sum", "minutes"), "sum(d.calls.minutes) >= 9"),
    ):
        plain = CALLED.model_copy(update=more)
        spec = QuerySpec(answerable=True, measures=[number()], rows_in=[plain])
        assert told in str(compile_plan(KNOWN, spec, today_is=T).explain)
    minutes = {"column": {"table": CALLS, "column": "minutes"}}
    twice = {"op": "*", "left": minutes, "right": {"number": 2}}
    doubled = RowsFigure.model_validate({"aggregation": "sum", "expression": twice})
    plan = compile_plan(KNOWN, called("slot", "who", **made(doubled, value=9)), today_is=T)
    [said] = [n for n in plan.notes if n.code == "rows_in.having"]
    assert said.params["figure"].text == "(calls.minutes * 2) 합계"


@pytest.mark.parametrize("each", [("slot", "who"), ("slot", "day", "who")])
@pytest.mark.parametrize("tied", [NEXT, SOON])
def test_the_day_a_row_elsewhere_is_tied_by_is_asked_of_it(each, tied):
    others = ConditionTree(none_of=[one(CALLS, *each)])  # asks which row is the one
    kept = tied.model_copy(update={"kept": [others]})
    spec = QuerySpec(answerable=True, measures=[number()], rows_in=[kept])
    if "day" in each:
        compile_plan(KNOWN, spec, today_is=T)
    else:
        assert refused(spec, KNOWN) == NOT_PLANNED


def _asking(*measures: Measure, **parts) -> QuerySpec:
    return QuerySpec(answerable=True, measures=list(measures), **parts)


def _calls(kept: ConditionTree, tie: RowsIn = CALLED, **said) -> QuerySpec:
    return _asking(number(), rows_in=[tie.model_copy(update={"kept": [kept], **said})])


def _case(x: ConditionTree, of_: str, name: str) -> dict[str, Any]:
    value = {"column": {"table": of_, "column": name}}
    return {"case": {"branches": [{"when": x.model_dump(exclude_none=True), "then": value}]}}


def _slept_by(x: ConditionTree) -> Measure:
    said = {"table": VISITS, "aggregation": "sum", "label": "nights"}
    return Measure.model_validate(said | {"expression": _case(x, VISITS, "nights")})


def _talked(x: ConditionTree) -> dict[str, Any]:
    said = {"aggregation": "sum", "expression": _case(x, CALLS, "minutes")}
    return {"period": JULY} | made(RowsFigure.model_validate(said))


A_MONTH = by("day", time_grain="month")
LATE = Measure(metric=f"{VISITS}.late", label="late")
ANY_CALL = one(CALLS, "who", by="id")
# How a question reads its rows, or those of a subject elsewhere, in time.
IN_TIME: dict[str, tuple[str, Callable[[ConditionTree], QuerySpec]]] = {
    "a period": (VISITS, lambda x: _asking(number(), filters=[x], period=MONTH)),
    "a month": (VISITS, lambda x: _asking(number(), filters=[x], **A_MONTH)),
    "a window": (VISITS, lambda x: _asking(number(), filters=[x], windows=[SINCE])),
    "a figure's window": (VISITS, lambda x: _asking(number(window=SINCE), filters=[x])),
    "a figure's condition": (VISITS, lambda x: _asking(number(filters=[x]), period=MONTH)),
    "a label": (VISITS, lambda x: _asking(number(), period=MONTH, **labelled(x))),
    "a case": (VISITS, lambda x: _asking(_slept_by(x), period=MONTH)),
    "months of no figure": (VISITS, lambda x: _asking(filters=[x], **A_MONTH)),
    "groups in a period": (VISITS, lambda x: _asking(filters=[x], period=MONTH, **by("kind"))),
    "groups in a window": (VISITS, lambda x: _asking(filters=[x], windows=[SINCE], **by("kind"))),
    "rows elsewhere": (CALLS, lambda x: _calls(x, period=JULY)),
    "a month later": (CALLS, lambda x: _calls(x, NEXT)),
    "days after": (CALLS, lambda x: _calls(x, SOON)),
    "what they come to": (
        CALLS,
        lambda x: _calls(
            ANY_CALL, period=JULY, **made(MINUTES.model_copy(update={"filters": [x]}))
        ),
    ),
    "a case of them": (CALLS, lambda x: _calls(ANY_CALL, **_talked(x))),
}


@pytest.mark.parametrize("read", IN_TIME)
def test_no_row_is_read_in_time_along_what_says_which_is_the_one(read):
    of_, asked = IN_TIME[read]
    said = {"column": "day", "column_label": "day", "each": "who"}
    along = asked(one(of_, "who", by="day"))
    assert refused(along, KNOWN) == ("condition.one_row_period", said)
    assert differ(KNOWN, along, CALL_ROWS).kind == "refused_both"
    compile_plan(KNOWN, asked(one(of_, "who", by="id")), today_is=T)


def test_a_figure_is_read_in_time_by_the_date_of_its_own():
    def asked(order: str) -> QuerySpec:
        return _asking(LATE, filters=[one(VISITS, "who", by=order)], **A_MONTH)

    code, said = refused(asked("sent_on"), KNOWN)
    assert (code, said["column"]) == ("condition.one_row_period", "sent_on")
    compile_plan(KNOWN, asked("day"), today_is=T)


def test_the_rows_kept_elsewhere_are_of_that_table_and_not_both_there_and_not():
    for of_ in (VISITS, PEOPLE):
        name = "kind" if of_ == VISITS else "town"
        web = Condition(table=of_, column=name, op="=", value="web")
        spec = _asking(number(), rows_in=[CALLED.model_copy(update={"kept": [WEB, web]})])
        assert refused(spec, KNOWN) == ("rows_in.filter_table", {"table": of_, "other": CALLS})
    # The same rows asked to be there and not to be: of a row kept alike, not of one kept another.
    none = CALLED.model_copy(update={"kept": [LAST_ONE], "present": False})
    for kept, both in ([LAST_ONE], True), ([ANY_CALL], False), ([LAST_ONE, WEB], False):
        there = CALLED.model_copy(update={"kept": kept})
        spec = _asking(number(), rows_in=[none, there])
        if both:
            assert refused(spec, KNOWN)[0] == "rows_in.opposite"
        else:
            compile_plan(KNOWN, spec, today_is=T)


# --------------------------------------------------------------------------------------
# The plan's own check
# --------------------------------------------------------------------------------------


def rebuilt(node, change):
    """The plan with each of its nodes as `change` leaves it."""
    if isinstance(node, tuple):
        return tuple(rebuilt(x, change) for x in node)
    if not isinstance(node, Part):
        return node
    parts = {f.name: rebuilt(getattr(node, f.name), change) for f in fields(node)}
    return change(replace(node, **parts))


def _with(plan: Part, change) -> Part:
    """The plan with each of its figures as `change` leaves it, a subject's elsewhere too."""

    def measured(n):
        if isinstance(n, TimedAgg | TimelessAgg):
            return replace(n, measure=change(n.measure))
        if isinstance(n, SemiJoin) and isinstance(n.having, BoundComing):
            figures = tuple(change(m) for m in n.having.figures)
            return replace(n, having=replace(n.having, figures=figures))
        if isinstance(n, SemiJoin) and n.having is not None:
            return replace(n, having=change(n.having))
        return n

    return rebuilt(plan, measured)


APART = ("bug.node", {"node": "BoundOnce", "detail": "rows of a thing counted apart"})


@pytest.mark.parametrize(
    ("spec", "knowledge"),
    [
        (rows(BY_DAY), KEYED),
        (rows(measures=[counted(BY_DAY)]), KEYED),
        (called("slot", "day", **coming(">=", 2)), KNOWN),
        (called("slot", "day", **made(ALL, value=2)), KNOWN),
    ],
)
def test_rows_picked_last_are_counted_as_things_or_the_plan_is_wrong(spec, knowledge):
    plan = compile_plan(knowledge, spec, today_is=T).plan
    check_one_rows(plan)

    def of_rows(m: BoundMeasure):
        return replace(m, once=None)

    def of_others(m: BoundMeasure):
        return m if m.once is None else replace(m, once=replace(m.once, each=m.once.each[:1]))

    for wrong in (of_rows, of_others):
        with pytest.raises(PlanBug) as found:
            check_one_rows(_with(plan, wrong))
        assert (found.value.code, found.value.params) == APART


def test_things_are_of_rows_picked_last_and_each_condition_is_of_them():
    """Two conditions of one thing: one of them made of another thing, or neither asked."""
    same = one(CHECKS, "on_day", "no", among=[OFF])
    plan = compile_plan(KEYED, rows(BY_DAY, same), today_is=T).plan
    assert plan is not None
    check_one_rows(plan)
    [first, _] = [n.source for n in walk(plan) if isinstance(n, Filter)]

    def of_a_number(n):
        if not isinstance(n, Filter) or n.source != first:
            return n
        assert isinstance(n.predicate, BoundOneRow)
        return replace(n, predicate=replace(n.predicate, each=n.predicate.each[:1]))

    def asked_nothing(n):
        return n.input if isinstance(n, Filter) else n

    for wrong in (of_a_number, asked_nothing):
        with pytest.raises(PlanBug) as found:
            check_one_rows(rebuilt(plan, wrong))
        assert (found.value.code, found.value.params) == APART


@pytest.mark.parametrize(
    ("made", "spread", "mixed", "added"),
    [
        (derived("share", counted()), False, True, True),
        (derived("share", counted()), True, False, False),
        (derived("running_total", counted()), False, True, True),
        (derived("running_total", counted()), True, False, False),
        (derived("sum", counted(), counted(A), other=1), True, False, True),
        (derived("sum", counted(), counted(A), other=1), False, True, False),
        (derived("difference", counted(), counted(A), other=1), True, True, True),
    ],
)
def test_things_are_added_up_by_a_plan_only_where_none_is_in_two(made, spread, mixed, added):
    plan = compile_plan(KEYED, rows(BY_DAY, measures=made, dimensions=[DAY]), today_is=T).plan
    assert plan is not None

    def shared(m: BoundMeasure):
        return replace(m, once=BoundOnce(m.once.each, spread, mixed)) if m.once else m

    changed = _with(plan, shared)
    if added:
        check_i5(changed)
        return
    with pytest.raises(PlanBug) as found:
        check_i5(changed)
    assert found.value.code == "bug.additive"


def test_a_ratio_of_things_is_added_up_by_no_other_figure():
    rate = Measure(metric=f"{VISITS}.rate", label="rate")
    slot = Dimension(table=VISITS, column="slot", label="slot")
    of_things = visits("slot", measures=derived("share", rate), dimensions=[slot])
    for spec in (of_things, of_things.model_copy(update={"filters": []})):
        assert refused(spec, KNOWN)[0] == "derive.not_additive"
    share = rows(BY_DAY, measures=derived("share", counted()), dimensions=[DAY])
    plan = compile_plan(KEYED, share, today_is=T).plan
    assert plan is not None
    check_i5(plan)

    def over_itself(n):
        if not (isinstance(n, Project) and isinstance(n.input, Aggregate)):
            return n
        outputs = [replace(o, value=Ratio("m0", "m0")) if o.name == "m0" else o for o in n.outputs]
        return replace(n, outputs=tuple(outputs))

    with pytest.raises(PlanBug) as found:
        check_i5(rebuilt(plan, over_itself))
    assert found.value.code == "bug.additive"


LAST_OF = one(CHECKS, "no", by="on_day")
NIGHTS = Measure(table=CHECKS, aggregation="sum", column="nights", label="nights")
OVER_NUMBERS = [Measure(table="over", aggregation="count", label="numbers")]


def over_checks(*own: Measure) -> QuerySpec:
    inner = InnerQuery(measures=list(own), dimensions=[NUMBER])
    return QuerySpec(answerable=True, measures=OVER_NUMBERS, over=inner)


@pytest.mark.parametrize(
    ("spec", "knowledge", "told_of"),
    [
        (rows(LAST_OF), KEYED, CHECKS),
        (rows(LAST_OF, measures=[], dimensions=[NUMBER]), KEYED, CHECKS),
        (rows(measures=[counted(LAST_OF), counted(label="all")]), KEYED, CHECKS),
        (rows(dimensions=[by_state(LAST_OF)]), KEYED, CHECKS),
        (rows(measures=[scored(LAST_OF)]), KEYED, CHECKS),
        # Of an inner query one of whose figures alone asks it.
        (over_checks(counted(LAST_OF), counted(OFF, label="off")), KEYED, CHECKS),
        (over_checks(scored(LAST_OF)), KEYED, CHECKS),
        (
            QuerySpec(
                answerable=True,
                measures=[Measure(table=LENT, aggregation="count", label="loans")],
                filters=[one(TOOLS, "shed", by="since")],
            ),
            YARD,
            TOOLS,
        ),
        (called("who").model_copy(update={"rows_in": [LATEST_CALL]}), KNOWN, CALLS),
    ],
)
def test_a_row_asked_to_be_the_one_is_told_where_its_table_is_read(spec, knowledge, told_of):
    plan = compile_plan(knowledge, spec, today_is=T).plan
    assert plan is not None
    check_one_rows(plan)

    def untold(n):
        if isinstance(n, RowMarks):
            return n.input
        return replace(n, picks=(), rules=()) if isinstance(n, JoinN1) else n

    with pytest.raises(PlanBug) as found:
        check_one_rows(rebuilt(plan, untold))
    said = {"node": "RowMarks", "detail": f"no row of {told_of} told"}
    assert (found.value.code, found.value.params) == ("bug.node", said)


def test_a_row_is_told_among_those_the_rules_of_its_table_keep():
    lost = column("lost_yn", "string", "code", excludes_rows_when="Y")
    key = {"key_columns": ["tool"], "key_verified": True}
    tools = table(TOOLS, [*TOOL_COLUMNS, lost], "dimension", **key)
    known = snapshot([table(LENT, LENT_COLUMNS), tools], [TO_TOOL])
    heaviest = one(TOOLS, "shed", by="weight")
    for counted_of, node in ((TOOLS, "RowMarks"), (LENT, "JoinN1")):
        number_of = [Measure(table=counted_of, aggregation="count", label="rows")]
        spec = QuerySpec(answerable=True, measures=number_of, filters=[heaviest])
        plan = compile_plan(known, spec, today_is=T).plan
        assert plan is not None

        def of_all(n):
            if isinstance(n, Filter) and n.scope == "rule":
                return n.input
            return replace(n, rules=()) if isinstance(n, JoinN1) else n

        with pytest.raises(PlanBug) as found:
            check_one_rows(rebuilt(plan, of_all))
        said = {"node": node, "detail": "rows told by other rules"}
        assert (found.value.code, found.value.params) == ("bug.node", said)


def _refuses(node: Part, what: str, **said) -> None:
    with pytest.raises(PlanBug) as found:
        replace(node, **said)
    assert (found.value.code, found.value.params["node"]) == ("bug.node", type(node).__name__)
    assert what in found.value.params["detail"]


def test_rows_are_told_apart_among_a_table_s_own_by_its_rules_alone():
    def nodes(kind, spec: QuerySpec, knowledge) -> list:
        compiled = compile_plan(knowledge, spec, today_is=T)
        assert compiled.bound is not None
        [(_, kept), *_] = compiled.bound.filters
        return [n for n in walk(compiled.plan) if isinstance(n, kind)] + [kept]

    marks, _ = nodes(RowMarks, rows(LAST_OF), KEYED)
    heaviest = one(TOOLS, "shed", by="weight")
    loans = [Measure(table=LENT, aggregation="count", label="loans")]
    of_loans = QuerySpec(answerable=True, measures=loans, filters=[heaviest])
    beside, of_parent = nodes(JoinN1, of_loans, YARD)
    own = "the rows told apart are the counted table's own"
    _refuses(marks, own, picks=())
    _refuses(marks, own, picks=(*marks.picks, *beside.picks))
    last_loan = {"filters": [one(LENT, "tool", by="on_day")]}
    lent, _ = nodes(RowMarks, of_loans.model_copy(update=last_loan), YARD)
    _refuses(lent, own, picks=(replace(lent.picks[0], each=of_parent.each),))
    parents = "the rows told apart are the parent's own"
    _refuses(beside, parents, picks=(*beside.picks, *lent.picks))
    _refuses(beside, parents, picks=(of_parent,))
    # Not of rows another condition kept first.
    asked_first = Filter(input=marks.input, predicate=marks.picks[0], scope="row")
    _refuses(marks, "by its rules alone", input=asked_first)


@pytest.mark.parametrize(
    ("parts", "kind", "what"),
    [
        ({"rows_in": [CALLED]}, SemiJoin, "the other rows are a table's rows"),
        ({"windows": [LAST_CALL]}, Pick, "the rows picked among are a table's rows"),
        (
            {"during": LASTING, **by("since", STAYS)},
            JoinPeriods,
            "the period rows are a table's rows",
        ),
    ],
)
def test_the_rows_elsewhere_are_a_table_s_joined_and_kept(parts, kind, what):
    spec = QuerySpec(answerable=True, measures=[number()], **parts)
    plan = compile_plan(KNOWN, spec, today_is=T).plan
    assert plan is not None
    [node] = [n for n in walk(plan) if isinstance(n, kind)]
    _refuses(node, what, other=plan)


def test_the_answer_has_to_say_that_one_row_of_each_thing_was_kept():
    plan = compile_plan(KEYED, rows(LAST_OF), today_is=T).plan
    [kept] = [
        n for n in walk(plan) if isinstance(n, Filter) and isinstance(n.predicate, BoundOneRow)
    ]
    assert changes_meaning(kept)
    with pytest.raises(PlanBug) as found:
        check_i12(plan, {id(n) for n in walk(plan) if n is not kept})
    assert (found.value.code, found.value.params) == ("bug.note", {"node": "Filter"})


def test_what_a_subject_s_figure_holds_to_is_read_where_the_question_writes_it():
    """The row kept that all the figures of a person's calls are of is one of the list's own."""
    spec = called("slot", "who", **made(WEBBED, MINUTES))
    plan = compile_plan(KNOWN, spec, today_is=T).plan
    assert plan is not None
    read = {path for n in walk(plan) for path in read_paths(n)}
    assert "rows_in[0].kept[0].one_row" in read
    assert not [path for path in read if ".." in path]


def test_a_figure_of_the_row_kept_holds_it_by_itself():
    nights = Measure(table=CHECKS, aggregation="sum", column="nights", label="nights")
    plan = compile_plan(KEYED, rows(BY_DAY, measures=[counted(OFF), nights]), today_is=T).plan
    [kept] = [n for n in walk(plan) if isinstance(n, TimelessAgg) and n.measure.once is None]
    assert [c.source for c in kept.own] == [""]
    assert not [path for n in walk(plan) for path in read_paths(n) if path.startswith(".")]
    check_one_rows(plan)

    def let_go(n):
        return replace(n, own=()) if isinstance(n, TimelessAgg) and n.measure.once is None else n

    with pytest.raises(PlanBug) as found:
        check_one_rows(rebuilt(plan, let_go))
    assert (found.value.code, found.value.params) == APART
