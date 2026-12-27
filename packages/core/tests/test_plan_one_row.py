"""One row kept of each thing (definition table cond.one_row, D60): of a table's rows alike in the
columns that say the thing, the one latest by a column, picked before anything the question asks
of it. Both the compiled SQL (on DuckDB) and the interpreter answer, and every number here was
counted by hand. Synthetic data."""

import json
from datetime import date, datetime

import pytest
from oracle.engine import differ
from pydantic import ValidationError
from sqlglot import exp, parse_one

from core.query.parent_figures import parent_over_child
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.as_of import as_of_its_end
from core.query.plan.errors import Unsupported
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Dimension,
    InnerQuery,
    LabelBranch,
    Labels,
    Measure,
    OneRow,
    Overall,
    Period,
    QuerySpec,
    RowOrder,
    RowsHaving,
    RowsIn,
)
from packages.core.tests.test_query_semantics import column, join, snapshot, table

LOANS, CHECKS, TOOLS = "d.loans", "d.checks", "d.tools"
T = date(2026, 9, 27)
D = date

# A loan written again as versions of its number: one version of no number, one number's versions
# alike, one row of no number.
LOAN_COLUMNS = [
    column("id", "bigint", "identifier"),
    column("no", "string", "code"),
    column("version", "bigint", "measure"),
    column("state", "string", "code"),
    column("nights", "bigint", "measure"),
]
LOAN_ROWS = [
    (1, "a", 1, "ok", 2),
    (2, "a", 2, "off", 3),
    (3, "b", 1, "ok", 5),
    (4, "b", None, "off", 7),
    (5, None, 9, "ok", 11),
    (6, "c", 1, "ok", 13),
    (7, "c", 1, None, 17),
]
CHECK_COLUMNS = [
    column("id", "bigint", "identifier"),
    column("no", "string", "code"),
    column("on_day", "date", "time"),
    column("sent_on", "date", "time"),
    column("state", "string", "code"),
    column("nights", "bigint", "measure"),
]
CHECK_ROWS = [
    (1, "a", D(2026, 1, 5), D(2026, 1, 6), "ok", 2),
    (2, "a", D(2026, 1, 9), D(2026, 2, 1), "off", 3),
    (3, "a", D(2026, 1, 9), D(2026, 2, 2), "ok", 5),
    (4, "b", D(2026, 1, 5), D(2026, 1, 7), "ok", 7),
    (5, "b", D(2026, 1, 5), D(2026, 2, 7), "off", 11),
    (6, None, D(2026, 1, 1), D(2026, 1, 1), "ok", 13),
]
ROWS = {LOANS: LOAN_ROWS, CHECKS: CHECK_ROWS}
KEY = {"key_columns": ["id"], "key_verified": True}


def known(**key):
    return snapshot([table(LOANS, LOAN_COLUMNS, **key), table(CHECKS, CHECK_COLUMNS, **key)])


KEYED, UNKEYED = known(**KEY), known()


def one(of: str, *each: str, **said) -> ConditionTree:
    return ConditionTree(one_row=OneRow(table=of, each=list(each), **said))


def none_of(*those) -> ConditionTree:
    return ConditionTree(none_of=list(those))


LAST = one(LOANS, "no", by="version")
OK = Condition(table=LOANS, column="state", op="=", value="ok")
OFF = Condition(table=LOANS, column="state", op="=", value="off")
CHECKED = Condition(table=CHECKS, column="state", op="=", value="ok")
JANUARY = Period(
    start=D(2026, 1, 1), end=D(2026, 1, 31), column=ColumnRef(table=CHECKS, column="sent_on")
)


def figures(of: str, *own) -> list[Measure]:
    return [
        Measure(table=of, aggregation="count", label="rows", filters=list(own)),
        Measure(table=of, aggregation="sum", column="nights", label="nights"),
    ]


def asked(of: str, *filters, own=(), **more) -> QuerySpec:
    return QuerySpec(answerable=True, measures=figures(of, *own), filters=list(filters), **more)


def answered(spec: QuerySpec, knowledge=KEYED, rows=ROWS):
    """What the compiled SQL answers, the interpreter's answer too."""
    out = differ(knowledge, spec, rows)
    assert out.kind == "match", (out.kind, out.detail, out.refusal, out.undefined)
    return out.actual


@pytest.mark.parametrize(
    ("filters", "of_each"),
    [
        # a: its second version; b: the one numbered; c: two alike, the later key. Not the row of
        # no number.
        ([LAST], (3, 3 + 5 + 17)),
        ([one(LOANS, "no", by="version", earliest=True)], (3, 2 + 5 + 13)),
        # What the question asks of the row is asked of the one picked, never changing which it is.
        ([LAST, OK], (1, 5)),
        ([one(LOANS, "no", by="version", among=[OK])], (3, 2 + 5 + 13)),
        # A number none of whose rows can be it has none: c's are not off.
        ([one(LOANS, "no", by="version", among=[OFF])], (2, 3 + 7)),
        # Those not picked are the other rows of each number, and the row of none is neither.
        ([none_of(LAST)], (3, 2 + 7 + 13)),
        ([none_of(LAST, OK)], (1, 7)),
        # (but it is not ok and last whichever it is: a row that is not ok is not both)
        ([none_of(ConditionTree(all_of=[LAST, OK]))], (5, 2 + 3 + 7 + 13 + 17)),
        ([ConditionTree(any_of=[LAST, OK])], (6, 2 + 3 + 5 + 11 + 13 + 17)),
    ],
)
def test_the_row_kept_of_each_number(filters, of_each):
    assert answered(asked(LOANS, *filters)) == [of_each]


def test_a_figures_own_row_of_each_thing_leaves_the_others_as_they_are():
    assert answered(asked(LOANS, own=[LAST])) == [(3, 58)]
    assert answered(asked(LOANS, OK, own=[LAST])) == [(1, 2 + 5 + 11 + 13)]


def test_a_figure_over_every_row_stands_beside_one_of_the_rows_kept():
    rows, state = figures(LOANS)[0], Dimension(table=LOANS, column="state", label="state")
    kept = rows.model_copy(update={"filters": [LAST]})

    def beside(each: Measure, every: Measure, by: Dimension = state) -> list:
        whole = every.model_copy(update={"overall": Overall(), "label": "whole"})
        spec = QuerySpec(answerable=True, measures=[each, whole], dimensions=[by])
        assert answered(spec, UNKEYED)
        return answered(spec)

    # Kept: a's is off, b's ok, c's of no state. Of each state's rows, four, two and one.
    assert beside(kept, rows) == [("off", 1, 7), ("ok", 1, 7), (None, 1, 7)]
    assert beside(rows, kept) == [("ok", 4, 3), ("off", 2, 3), (None, 1, 3)]
    # Groups made by which is kept: the row of no number is not known to be.
    which = Labels(branches=[LabelBranch(when=LAST, label="last")], otherwise="other")
    by = Dimension(table=LOANS, label="which", labels=which)
    assert beside(rows, rows, by) == [("last", 3, 7), ("other", 4, 7)]


def test_rows_alike_are_told_apart_by_the_next_column_then_by_the_key():
    then = one(LOANS, "no", by="version", then=[RowOrder(column="nights", earliest=True)])
    assert answered(asked(LOANS, then), UNKEYED) == [(3, 3 + 5 + 13)]
    # No key known: any of those alike, as the interpreter takes any.
    assert answered(asked(LOANS, LAST), UNKEYED)[0][0] == 3


def test_without_an_order_the_row_of_the_least_key_is_kept_and_without_a_key_none_is():
    by_day = one(CHECKS, "no", "on_day")
    assert answered(asked(CHECKS, by_day)) == [(3, 2 + 3 + 7)]
    assert answered(asked(CHECKS, one(CHECKS, "no", "on_day", among=[CHECKED]))) == [(3, 2 + 5 + 7)]
    out = differ(UNKEYED, asked(CHECKS, by_day), ROWS)
    assert (out.kind, out.refusal.split(":")[0]) == ("refused_both", "condition.one_row_order")


def test_a_period_is_of_the_row_kept_and_never_along_what_says_which_it_is():
    # Of a, the later key of the two of the ninth, sent in February; of b, its later key's.
    assert answered(asked(CHECKS, one(CHECKS, "no", by="on_day"), period=JANUARY)) == [(0, 0)]
    first = one(CHECKS, "no", by="on_day", earliest=True)
    assert answered(asked(CHECKS, first, period=JANUARY)) == [(2, 2 + 7)]
    month = Dimension(table=CHECKS, column="sent_on", time_grain="month", label="month")
    then = one(CHECKS, "no", by="on_day", then=[RowOrder(column="sent_on")])
    for spec in (
        asked(CHECKS, one(CHECKS, "no", by="sent_on"), period=JANUARY),
        asked(CHECKS, one(CHECKS, "no", by="sent_on"), dimensions=[month]),
        asked(CHECKS, own=[one(CHECKS, "no", by="sent_on")], period=JANUARY),
        asked(CHECKS, then, period=JANUARY),
    ):
        out = differ(KEYED, spec, ROWS)
        assert out.kind == "refused_both", (out.kind, out.detail)
        assert out.refusal.split(":")[0] == "condition.one_row_period"
    # A figure read in time is held to its own condition alone.
    whole = asked(CHECKS, dimensions=[month], own=[one(CHECKS, "no", by="on_day")])
    assert answered(whole)


def _up_to(day: date, start: date | None = None) -> Period:
    return Period(start=start or day, end=day, column=ColumnRef(table=CHECKS, column="sent_on"))


def test_the_state_of_a_day_is_of_the_rows_up_to_the_end_of_the_period():
    state = one(CHECKS, "no", by="sent_on", as_of=True)
    # At the end of January the last sent of a is its first, of b its first.
    assert answered(asked(CHECKS, state, period=JANUARY)) == [(2, 2 + 7)]
    # The first day of the period is not read: both were sent before the 31st.
    assert answered(asked(CHECKS, state, period=_up_to(D(2026, 1, 31)))) == [(2, 2 + 7)]
    assert answered(asked(CHECKS, state, period=_up_to(D(2026, 2, 1)))) == [(2, 3 + 7)]
    # Before anything was sent there is none, and with no period the last of all.
    assert answered(asked(CHECKS, state, period=_up_to(D(2026, 1, 5)))) == [(0, 0)]
    assert answered(asked(CHECKS, state)) == [(2, 5 + 11)]
    # What else is asked of the row is asked of the one of that day.
    assert answered(asked(CHECKS, state, CHECKED, period=_up_to(D(2026, 2, 1)))) == [(1, 7)]
    both = ConditionTree(all_of=[state, CHECKED])
    assert answered(asked(CHECKS, both, period=_up_to(D(2026, 2, 1)))) == [(1, 7)]
    # Each figure its own, over one inner query too.
    rows, nights = (m.model_copy(update={"filters": [state]}) for m in figures(CHECKS))
    spec = QuerySpec(answerable=True, measures=[rows, nights], period=_up_to(D(2026, 2, 1)))
    assert answered(spec) == [(2, 3 + 7)]
    inner = InnerQuery(
        measures=[nights], dimensions=[Dimension(table=CHECKS, column="state", label="state")]
    )
    most = Measure(table="over", aggregation="max", column="m0", label="most")
    spec = QuerySpec(answerable=True, measures=[most], over=inner, period=_up_to(D(2026, 2, 1)))
    assert answered(spec) == [(7,)]


def test_the_state_of_a_day_holds_the_whole_of_that_day():
    at = [
        column("id", "bigint", "identifier"),
        column("no", "string", "code"),
        column("at", "timestamp", "time"),
    ]
    marks = "d.marks"
    known_marks = snapshot([table(marks, at, **KEY)])
    held = {
        marks: [
            (1, "a", datetime(2026, 1, 31, 8, 0)),
            (2, "a", datetime(2026, 1, 31, 23, 59, 59)),
            (3, "a", datetime(2026, 2, 1, 0, 0)),
        ]
    }
    last = Measure(table=marks, aggregation="max", column="id", label="last")
    state = one(marks, "no", by="at", as_of=True)
    end = Period(
        start=D(2026, 1, 1), end=D(2026, 1, 31), column=ColumnRef(table=marks, column="at")
    )
    spec = QuerySpec(answerable=True, measures=[last], filters=[state], period=end)
    assert answered(spec, known_marks, held) == [(2,)]


def test_the_state_of_a_day_beside_what_else_reads_the_period_is_not_answered():
    state = one(CHECKS, "no", by="sent_on", as_of=True)
    # Each month has an end of its own, whichever date it is of, and where the rows are grouped.
    month, seen = (
        Dimension(table=CHECKS, column=of, time_grain="month", label="month")
        for of in ("sent_on", "on_day")
    )
    most = Measure(table="over", aggregation="max", column="m0", label="most")
    inner = InnerQuery(measures=figures(CHECKS), dimensions=[seen], filters=[state])
    for spec in (
        asked(CHECKS, state, period=JANUARY, dimensions=[month]),
        asked(CHECKS, state, period=JANUARY, dimensions=[seen]),
        QuerySpec(answerable=True, measures=[most], over=inner, period=JANUARY),
    ):
        out = differ(KEYED, spec, ROWS)
        assert (out.kind, out.refusal.split(":")[0]) == ("refused_both", "condition.one_row_period")
        with pytest.raises(PlanRefusal) as several:
            compile_plan(KEYED, spec, today_is=T)
        said = {"column": "sent_on", "column_label": "sent_on", "each": "no"}
        assert several.value.params == said
    labels = Labels(branches=[LabelBranch(when=state, label="last")], otherwise="before")
    shipped = RowsIn(table=LOANS, subject=CHECKS)
    for spec in (
        asked(CHECKS, own=[state], period=JANUARY),  # the nights of every row beside it
        asked(CHECKS, none_of(state), period=JANUARY),
        asked(CHECKS, state, none_of(one(CHECKS, "state", by="sent_on", as_of=True))),
        asked(CHECKS, ConditionTree(any_of=[state, CHECKED]), period=JANUARY),
        asked(CHECKS, dimensions=[Dimension(table=CHECKS, label="kept", labels=labels)]),
        asked(CHECKS, state, period=JANUARY, rows_in=[shipped]),
        asked(CHECKS, one(CHECKS, "no", by="state", as_of=True), period=JANUARY),
    ):
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(KEYED, spec, today_is=T)
        assert refused.value.code == "plan.unplanned"
    with pytest.raises(ValidationError):
        OneRow(table=CHECKS, each=["no"], as_of=True)  # a state is put in order by a day


def test_the_state_of_a_day_is_written_into_what_the_row_is_picked_among():
    state = one(CHECKS, "no", by="sent_on", among=[CHECKED], as_of=True)
    spec = asked(CHECKS, state, period=JANUARY)
    said = as_of_its_end(KEYED, spec)
    up_to = Condition(table=CHECKS, column="sent_on", op="<", value="2026-02-01")
    assert said.period is None
    assert said.filters == [one(CHECKS, "no", by="sent_on", among=[CHECKED, up_to])]
    # A question that asks for no state is as it was.
    plain = asked(CHECKS, one(CHECKS, "no", by="on_day"), period=JANUARY)
    assert as_of_its_end(KEYED, plain) is plain
    with pytest.raises(PlanRefusal) as unknown:
        compile_plan(KEYED, asked(CHECKS, one(CHECKS, "no", by="gone", as_of=True)), today_is=T)
    assert unknown.value.code == "column.unknown"


def test_nothing_else_is_read_in_the_period_of_a_state():
    state = one(CHECKS, "no", by="sent_on", as_of=True)
    by_state = Dimension(table=CHECKS, column="state", label="state")
    spec = asked(CHECKS, state, period=JANUARY, dimensions=[by_state])
    inner = InnerQuery(measures=spec.measures, dimensions=[by_state], filters=[state])
    over = QuerySpec(answerable=True, measures=spec.measures, over=inner, period=JANUARY)
    assert as_of_its_end(KEYED, spec).period is None and as_of_its_end(KEYED, over).period is None

    def with_one(part, *names: str) -> list:
        return [part.model_copy(update={name: ["said"]}) for name in names]

    read = with_one(spec, "parts", "funnel", "during", "windows", "rows_in", "near", "top_share")
    read += [over.model_copy(update={"over": x}) for x in with_one(inner, "windows", "rows_in")]
    read.append(over.model_copy(update={"over": inner.model_copy(update={"period": JANUARY})}))
    rows, nights = spec.measures
    for m in with_one(nights, "rows_in", "gap", "between", "window", "period_shift"):
        read.append(spec.model_copy(update={"measures": [rows, m]}))
    for d in with_one(by_state, "rows_in", "membership"):
        read.append(spec.model_copy(update={"dimensions": [d]}))
    for beside in read:
        with pytest.raises(Unsupported) as refused:
            as_of_its_end(KEYED, beside)
        assert refused.value.params == {"field": "one_row.as_of"}


# A tool of a shed, the shed's newest left out by a rule; a loan of a tool, one of none.
TOOL_COLUMNS = [
    column("tool", "string", "identifier"),
    column("shed", "string", "code"),
    column("retired_yn", "string", "code", excludes_rows_when="Y"),
    column("weight", "bigint", "measure"),
    column("since", "date", "time"),
]
TOOL_ROWS = [
    ("t1", "s", "N", 2, D(2026, 1, 1)),
    ("t2", "s", "N", 3, D(2026, 1, 2)),
    ("t3", "r", "Y", 5, D(2026, 1, 3)),
    ("t4", "r", "N", 7, D(2026, 1, 1)),
]
LENT_COLUMNS = [
    column("id", "bigint", "identifier"),
    column("tool", "string", "identifier"),
    column("on_day", "date", "time"),
    column("nights", "bigint", "measure"),
]
LENT_ROWS = [
    (1, "t1", D(2026, 2, 1), 1),
    (2, "t1", D(2026, 2, 1), 2),
    (3, "t2", D(2026, 2, 1), 4),
    (4, "t3", D(2026, 2, 1), 8),
    (5, "t4", D(2026, 2, 2), 16),
    (6, None, D(2026, 2, 1), 32),
    (7, "t1", D(2026, 2, 2), 64),
]
LENT, SHEDS = "d.lent", "d.sheds"
TO_TOOL = join(LENT, TOOLS, ["tool", "tool"])
TO_SHED = join(TOOLS, SHEDS, ["shed", "shed"])
SHED_COLUMNS = [column("shed", "string", "identifier"), column("floor", "bigint", "measure")]


def yard(sheds: list):
    tools = table(TOOLS, TOOL_COLUMNS, "dimension", key_columns=["tool"], key_verified=True)
    of_sheds = table(SHEDS, sheds, "dimension", key_columns=["shed"], key_verified=True)
    return snapshot([table(LENT, LENT_COLUMNS, **KEY), tools, of_sheds], [TO_TOOL, TO_SHED])


YARD = yard(SHED_COLUMNS)
YARD_ROWS = {LENT: LENT_ROWS, TOOLS: TOOL_ROWS, SHEDS: [("s", 1), ("r", 2)]}
NEWEST = one(TOOLS, "shed", by="since")


def test_the_parents_row_is_picked_among_those_its_rules_keep():
    # s: t2, and r: t4, its newest left out before one is picked. The loan of no tool is neither.
    assert answered(asked(LENT, NEWEST), YARD, YARD_ROWS) == [(2, 4 + 16)]
    assert answered(asked(LENT, none_of(NEWEST)), YARD, YARD_ROWS) == [(3, 1 + 2 + 64)]
    # Both: the last loan of each tool, of the newest tool of each shed.
    last = one(LENT, "tool", by="on_day")
    assert answered(asked(LENT, NEWEST, last), YARD, YARD_ROWS) == [(2, 4 + 16)]
    assert answered(asked(LENT, last), YARD, YARD_ROWS) == [(3, 4 + 16 + 64)]


def test_a_parents_row_left_out_by_its_own_parents_rule_is_not_the_one():
    # The heaviest tool of each day one was bought: of the first day r's t4, or t1 where the shed r
    # is closed.
    heaviest = one(TOOLS, "since", by="weight")
    assert answered(asked(LENT, heaviest), YARD, YARD_ROWS) == [(2, 4 + 16)]
    closed = column("closed_yn", "string", "code", excludes_rows_when="Y")
    known_closed = yard([*SHED_COLUMNS, closed])
    rows = YARD_ROWS | {SHEDS: [("s", 1, "N"), ("r", 2, "Y")]}
    assert answered(asked(LENT, heaviest), known_closed, rows) == [(4, 1 + 2 + 64 + 4)]
    assert answered(asked(LENT, none_of(heaviest)), known_closed, rows) == [(0, 0)]
    # What takes a subquery to tell is told of the row first: a window orders by columns alone.
    sql = parse_one(differ(known_closed, asked(LENT, heaviest), rows).sql, read="duckdb")
    assert sql.find(exp.Exists) and not any(w.find(exp.Select) for w in sql.find_all(exp.Window))


def test_the_rows_of_another_table_are_kept_one_of_each_thing():
    tools = [Measure(table=TOOLS, aggregation="count", label="tools")]
    late = Condition(table=LENT, column="on_day", op="=", value="2026-02-02")

    def with_last(**said) -> QuerySpec:
        kept = RowsIn(table=LENT, kept=[one(LENT, "tool", by="on_day")], **said)
        return QuerySpec(answerable=True, measures=tools, rows_in=[kept])

    assert answered(with_last(filters=[late]), YARD, YARD_ROWS) == [(2,)]  # t1, t4
    assert answered(with_last(filters=[late], present=False), YARD, YARD_ROWS) == [(1,)]  # t2
    # Of its last loan alone: t1's 64 nights, t4's 16, not t1's three loans together.
    long = RowsHaving(aggregation="sum", column="nights", op="<", value=65)
    assert answered(with_last(having=long), YARD, YARD_ROWS) == [(3,)]
    in_time = Period(start=D(2026, 2, 1), end=D(2026, 2, 1))
    out = differ(YARD, with_last(period=in_time), YARD_ROWS)
    assert (out.kind, out.refusal.split(":")[0]) == ("refused_both", "condition.one_row_period")


def test_an_inner_query_counts_the_rows_kept():
    inner = InnerQuery(
        measures=[Measure(table=LENT, aggregation="count", label="loans")],
        dimensions=[Dimension(table=LENT, column="on_day", label="day")],
        filters=[one(LENT, "tool", by="on_day")],
    )
    most = Measure(table="over", aggregation="max", column="m0", label="most")
    # On the first, t2's; on the second, t1's and t4's.
    spec = QuerySpec(answerable=True, measures=[most], over=inner)
    assert answered(spec, YARD, YARD_ROWS) == [(2,)]


def test_a_parents_number_is_averaged_over_rows_that_count_no_parent_twice():

    def refused(*each: str, of: str = TOOLS, number: str = "weight") -> bool:
        read = {"column": {"table": of, "column": number}}
        mean = {"table": LENT, "aggregation": "avg", "expression": read, "label": "mean"}
        spec = QuerySpec.model_validate({"answerable": True, "measures": [mean]})
        spec = spec.model_copy(update={"filters": [one(LENT, *each)]} if each else {})
        bound = compile_plan(YARD, spec, today_is=T).bound
        assert bound is not None
        if not (told := parent_over_child(bound) is not None):
            assert answered(spec, YARD, YARD_ROWS) == [((2 + 3 + 7) / 3,)]
        return told

    assert refused()
    assert not refused("tool")
    # One of each tool's day, of each day, of each number of nights: a tool of two days twice.
    assert refused("tool", "on_day")
    assert refused("on_day")
    assert refused("nights")
    # A shed of two tools twice, by one loan of each tool.
    assert refused("tool", of=SHEDS, number="floor")


def test_which_row_was_kept_is_said_where_nothing_puts_them_in_order():
    def said(spec: QuerySpec, code: str = "one_row.unordered") -> list[dict]:
        plan = compile_plan(KEYED, spec, today_is=T)
        return [n.params for n in plan.notes if n.code == code]

    by_day = one(CHECKS, "no", "on_day")
    rows = figures(CHECKS)[0]
    assert [n["columns"] for n in said(asked(CHECKS, by_day))] == ["nights"]
    # A count is the same whichever row is kept, and so is what says the thing.
    alone = asked(CHECKS, by_day).model_copy(update={"measures": [rows]})
    assert said(alone) == []
    day = Dimension(table=CHECKS, column="on_day", label="day")
    assert said(alone.model_copy(update={"dimensions": [day]})) == []
    # One value of it is asked of every row that can be kept: another row says the same.
    ok = one(CHECKS, "no", "on_day", among=[CHECKED])
    state = Dimension(table=CHECKS, column="state", label="state")
    assert said(alone.model_copy(update={"filters": [ok], "dimensions": [state]})) == []
    # An order says which.
    ordered = asked(CHECKS, one(CHECKS, "no", by="on_day"))
    assert said(ordered) == []
    assert said(ordered, "filter.tree")
    # Of another figure's rows nothing is said.
    assert said(asked(CHECKS, own=[by_day])) == []


BY_DAY = one(CHECKS, "no", "on_day")
STATE = Dimension(table=CHECKS, column="state", label="state")
SENT = Dimension(table=CHECKS, column="sent_on", time_grain="month", label="month")
NUMBER = Dimension(table=CHECKS, column="no", label="no")
DAY = Dimension(table=CHECKS, column="on_day", time_grain="month", label="month")
A = Condition(table=CHECKS, column="no", op="=", value="a")


def by_state(when) -> Dimension:
    labels = Labels(branches=[LabelBranch(when=when, label="yes")], otherwise="no")
    return Dimension(table=CHECKS, label="which", labels=labels)


def scored(*conditions) -> Measure:
    """The nights of the rows that meet each of the conditions, as a number of every row."""
    nights = {"column": {"table": CHECKS, "column": "nights"}}
    when = ConditionTree(all_of=list(conditions)) if len(conditions) > 1 else conditions[0]
    case = {"branches": [{"when": when.model_dump(exclude_none=True), "then": nights}]}
    return Measure.model_validate(
        {"table": CHECKS, "aggregation": "sum", "label": "score", "expression": {"case": case}}
    )


def counted(*conditions, **said) -> Measure:
    said = {"aggregation": "count", "label": "rows"} | said
    return Measure(table=CHECKS, filters=list(conditions), **said)


def slept(*conditions) -> Measure:
    """The nights of the rows kept: a value of the row, whichever is."""
    return counted(*conditions, aggregation="sum", column="nights", label="nights")


def of(*filters, measures=None, dimensions=(), **more) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=figures(CHECKS) if measures is None else measures,
        dimensions=list(dimensions),
        filters=list(filters),
        **more,
    )


ON_DAY = JANUARY.model_copy(update={"column": ColumnRef(table=CHECKS, column="on_day")})
SECOND = one(CHECKS, "state", by="on_day")


@pytest.mark.parametrize(
    ("spec", "told"),
    [
        # What says the thing, and what is told by it, is asked of whichever row is kept.
        (of(BY_DAY, dimensions=[NUMBER]), [("a", 2, 5), ("b", 1, 7)]),
        (of(BY_DAY, dimensions=[DAY]), [("2026-01-01", 3, 12)]),
        (of(BY_DAY, A), [(2, 5)]),
        (of(ConditionTree(any_of=[BY_DAY, A])), [(4, 2 + 3 + 5 + 7)]),
        (of(BY_DAY, period=ON_DAY), [(3, 12)]),
        (of(measures=[counted(), slept(BY_DAY, A)], dimensions=[STATE]), None),
        (of(BY_DAY, measures=[counted(), scored(A)]), [(3, 5)]),
        (of(measures=[counted(), scored(BY_DAY, A)]), [(6, 5)]),
        (of(BY_DAY, measures=[counted(column="on_day", aggregation="count")]), [(3,)]),
        # Of the rows that are so, every one that can be kept is.
        (of(one(CHECKS, "no", among=[CHECKED]), dimensions=[STATE]), [("ok", 2, 2 + 7)]),
        # Another of the thing's rows would be of another group, or of none.
        (of(BY_DAY, dimensions=[STATE]), None),
        (of(BY_DAY, dimensions=[SENT]), None),
        (of(BY_DAY, dimensions=[by_state(CHECKED)]), None),
        (of(dimensions=[by_state(ConditionTree(all_of=[BY_DAY, CHECKED]))]), None),
        (of(BY_DAY, CHECKED), None),
        (of(BY_DAY, period=JANUARY), None),
        (of(measures=[slept(BY_DAY, CHECKED)]), None),
        (of(BY_DAY, measures=[counted(), slept(CHECKED)]), None),
        (of(CHECKED, measures=[counted(), slept(BY_DAY)]), None),
        (of(ConditionTree(any_of=[BY_DAY, CHECKED])), None),
        (of(none_of(BY_DAY, CHECKED)), None),
        (of(BY_DAY, measures=[scored(CHECKED)]), None),
        (of(measures=[counted(), scored(BY_DAY, CHECKED)]), None),
        # Nor is what is kept by an order, or of things said by other columns, one row of it.
        (of(BY_DAY, SECOND), None),
        (of(BY_DAY, one(CHECKS, "state")), None),
        (of(BY_DAY, measures=[], dimensions=[STATE]), None),
    ],
)
def test_a_row_kept_in_no_order_is_asked_only_what_every_row_of_the_thing_says(spec, told):
    """Of a value of the row, or of whether a row is the one. (A number of rows is one of things,
    test_things_counted.)"""
    if told is not None:
        assert [tuple(map(str, r)) for r in answered(spec)] == [tuple(map(str, r)) for r in told]
        return
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(KEYED, spec, today_is=T)
    assert (refused.value.code, refused.value.params) == ("plan.unplanned", {"field": "one_row"})


def test_a_row_kept_in_no_order_reaches_one_parent_by_what_says_the_thing():
    shed = Dimension(table=TOOLS, column="shed", label="shed")
    heavy = Condition(table=TOOLS, column="weight", op=">", value="2")
    loans = [Measure(table=LENT, aggregation="count", label="loans")]
    nights = [Measure(table=LENT, aggregation="sum", column="nights", label="nights")]
    tools = [Measure(table=TOOLS, aggregation="count", label="tools")]

    def lent(*filters, dimensions=(), measures=loans, **more) -> QuerySpec:
        said = {"measures": measures, "filters": list(filters), "dimensions": list(dimensions)}
        return QuerySpec(answerable=True, **said, **more)

    # Each tool's loans of a day, one: three of the two tools of s, one of r's.
    by_tool = one(LENT, "tool", "on_day")
    assert answered(lent(by_tool, dimensions=[shed]), YARD, YARD_ROWS) == [("s", 3), ("r", 1)]
    assert answered(lent(by_tool, heavy), YARD, YARD_ROWS) == [(2,)]
    late = Condition(table=LENT, column="on_day", op="=", value="2026-02-02")
    long = Condition(table=LENT, column="nights", op=">", value="2")

    def on_tools(*filters, each=("tool", "on_day"), **said) -> QuerySpec:
        kept = RowsIn(table=LENT, kept=[one(LENT, *each)], filters=list(filters), **said)
        return QuerySpec(answerable=True, measures=tools, rows_in=[kept])

    assert answered(on_tools(late), YARD, YARD_ROWS) == [(2,)]
    twice = RowsHaving(aggregation="count", op=">=", value=2)
    assert answered(on_tools(having=twice), YARD, YARD_ROWS) == [(1,)]
    second = Period(start=D(2026, 2, 2), end=D(2026, 2, 2))
    assert answered(on_tools(period=second), YARD, YARD_ROWS) == [(2,)]
    # The nights of the loans kept: t1's of the first day is its first one, of one night.
    long_lent = {"having": RowsHaving(aggregation="sum", column="nights", op=">=", value=16)}
    assert answered(on_tools(**long_lent), YARD, YARD_ROWS) == [(2,)]
    for spec in (
        # One loan of a day is of one of the tools lent on it.
        lent(one(LENT, "on_day"), dimensions=[shed], measures=nights),
        lent(one(LENT, "on_day"), heavy, measures=nights),
        # Which of a shed's tools is kept says whose loans are counted.
        lent(one(TOOLS, "shed")),
        # Of another table's: whose they are, when, and what they are.
        on_tools(each=("on_day",), **long_lent),
        on_tools(each=("tool",), period=second, **long_lent),
        on_tools(long, **long_lent),
    ):
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(YARD, spec, today_is=T)
        assert (refused.value.code, refused.value.params) == (
            "plan.unplanned",
            {"field": "one_row"},
        )


def test_the_table_is_read_once_and_no_word_of_the_condition_reaches_the_model():
    out = differ(KEYED, asked(LOANS, LAST), ROWS)
    assert out.sql.count('"d"."loans"') == 1 and "JOIN" not in out.sql
    assert "one_row" not in json.dumps(QuerySpec.model_json_schema())
    assert "one_row" not in asked(LOANS, none_of(OK)).model_dump_json()
    assert "kept" not in RowsIn(table=LENT).model_dump_json()


def one_rows_refused() -> list[tuple[QuerySpec, object]]:
    """The refusals of a row kept of each thing, each a spec and its knowledge (test_plan_check)."""
    return [
        (asked(CHECKS, one(CHECKS, "no")), UNKEYED),
        (asked(CHECKS, one(CHECKS, "no", by="sent_on"), period=JANUARY), KEYED),
    ]
