"""One row kept of each thing (definition table cond.one_row, D60): of a table's rows alike in the
columns that say the thing, the one latest by a column, picked before anything the question asks
of it. Both the compiled SQL (on DuckDB) and the interpreter answer, and every number here was
counted by hand. Synthetic data."""

import json
import re
from dataclasses import replace
from datetime import date, datetime

import pytest
from oracle.engine import differ
from pydantic import ValidationError
from sqlglot import exp, parse_one
from test_query_semantics import column, join, snapshot, table

from core.knowledge.model import MetricKnowledge
from core.knowledge.sql import row_rules, with_row_rules
from core.query.parent_figures import parent_over_child
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.as_of import as_of_its_end
from core.query.plan.bound import BoundOneRow
from core.query.plan.errors import Unsupported
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Derived,
    Dimension,
    Expression,
    Gap,
    InnerQuery,
    LabelBranch,
    Labels,
    Measure,
    MeasureCompare,
    OneRow,
    Overall,
    Period,
    QuerySpec,
    RowOrder,
    RowsHaving,
    RowsIn,
    Window,
    condition_columns,
    condition_leaves,
)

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
LONG_STAY = Condition(table=LOANS, column="nights", op=">", value="2")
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
        # None of either, and what is not one of those not picked.
        ([none_of(ConditionTree(any_of=[LAST, OK]))], (1, 7)),
        ([none_of(none_of(LAST))], (3, 3 + 5 + 17)),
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


def test_a_row_kept_of_each_thing_is_written_by_its_table_s_columns_and_an_order_first():
    then = [RowOrder(column="nights")]
    kept = one(LOANS, "no", "id", by="version", then=then, among=[OK, none_of(OFF, LONG_STAY)])
    of_thing, of_order = ["no", "id"], ["version", "nights"]
    read = [*of_thing, *of_order, "state", "state", "nights"]
    assert condition_columns(kept) == [(LOANS, name) for name in read]
    assert list(condition_leaves(none_of(OK, kept))) == [OK, kept.one_row]
    # A figure compared beside it is of a group: it reads no column of the row.
    many = ConditionTree(figure=MeasureCompare(measure=0, op=">", value=1))
    assert condition_columns(none_of(many, kept)) == condition_columns(kept)
    for said in ({"earliest": True}, {"then": then}, {"as_of": True}):
        with pytest.raises(ValidationError) as refused:
            OneRow.model_validate({"table": LOANS, "each": ["no"], **said})
        [error] = refused.value.errors()
        first = "a row is put in order by a column first"
        assert (error["type"], error["msg"]) == ("one_row_order", first)
    most = {"each": ["no"] * 4, "then": then * 4, "among": [OK] * 16, "via": ["a join"] * 32}
    OneRow.model_validate({"table": LOANS, "by": "version", **most})
    for more in [{"each": []}, *({name: [*of, of[0]]} for name, of in most.items())]:
        with pytest.raises(ValidationError):
            OneRow.model_validate({"table": LOANS, "by": "version", **most, **more})


def test_rows_alike_are_told_apart_by_the_next_column_then_by_the_key():
    then = one(LOANS, "no", by="version", then=[RowOrder(column="nights", earliest=True)])
    assert answered(asked(LOANS, then), UNKEYED) == [(3, 3 + 5 + 13)]
    # From the greatest, as the first is, where nothing else is said of it.
    latest = one(LOANS, "no", by="version", then=[RowOrder(column="nights")])
    assert answered(asked(LOANS, latest), UNKEYED) == [(3, 3 + 5 + 17)]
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
    # ... and with them what is made of them, and a word one of them chooses.
    mean = Measure(label="mean", derive=Derived(op="ratio", of=1, other=0))
    more = {"figure": {"measure": 0, "op": ">", "value": 1}}
    many = {"label": "many", "labels": {"branches": [{"when": more, "label": "several"}]}}
    made = [rows, nights, mean, Measure.model_validate(many)]
    assert answered(spec.model_copy(update={"measures": made})) == [(2, 10, 10 / 2, "several")]
    # Of the rows of that day, those that are the last written of their state, of any day.
    last = one(CHECKS, "state", by="id")
    assert answered(asked(CHECKS, state, last, period=_up_to(D(2026, 2, 7)))) == [(1, 11)]
    assert answered(asked(CHECKS, state, last, period=_up_to(D(2026, 2, 1)))) == [(0, 0)]
    # Where every row counted is one of that day, another is asked of the same day: b's is the last
    # of those that were ok by the end of January, so that only a's is left.
    other = none_of(one(CHECKS, "state", by="sent_on", as_of=True))
    assert answered(asked(CHECKS, state, other, period=JANUARY)) == [(1, 2)]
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
        asked(CHECKS, ConditionTree(any_of=[state, CHECKED]), period=JANUARY),
        asked(CHECKS, dimensions=[Dimension(table=CHECKS, label="kept", labels=labels)]),
        asked(CHECKS, state, period=JANUARY, rows_in=[shipped]),
        asked(CHECKS, one(CHECKS, "no", by="state", as_of=True), period=JANUARY),
    ):
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(KEYED, spec, today_is=T)
        told = (refused.value.code, refused.value.params)
        assert told == ("plan.unplanned", {"field": "one_row.as_of"})
    with pytest.raises(ValidationError):
        OneRow(table=CHECKS, each=["no"], as_of=True)  # a state is put in order by a day
    # The columns are named as people call them, a column that is not there as it was written.
    words = {"no": "number", "sent_on": "day sent"}
    named = [c.model_copy(update={"label": words.get(c.name)}) for c in CHECK_COLUMNS]
    worded = snapshot([table(CHECKS, named, **KEY)])
    by_month = one(CHECKS, "no", "gone", by="sent_on", as_of=True)
    with pytest.raises(PlanRefusal) as several:
        compile_plan(worded, asked(CHECKS, by_month, dimensions=[month]), today_is=T)
    said = {"column": "sent_on", "column_label": "day sent", "each": "number, gone"}
    assert several.value.params == said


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


def test_the_parents_row_is_one_its_rules_keep_of_those_it_is_picked_among():
    light = Condition(table=TOOLS, column="weight", op="<", value="6")
    of_light = asked(LENT, one(TOOLS, "shed", by="weight", among=[light]))
    # s: t2, and r none, its tool of five retired and the other of seven.
    assert answered(of_light, YARD, YARD_ROWS) == [(1, 4)]
    # A rule the person may not see is in none of the SQL they are shown, the others are.
    lost = column("lost_yn", "string", "code", excludes_rows_when="Y")
    key = {"key_columns": ["tool"], "key_verified": True}
    tools = table(TOOLS, [*TOOL_COLUMNS, lost], "dimension", **key)
    known_tools = with_row_rules(snapshot([table(LENT, LENT_COLUMNS, **KEY), tools], [TO_TOOL]))
    rules = row_rules(known_tools, tools)
    unseen = replace(rules, own=tuple((c, c.name == "retired_yn") for c, _ in rules.own))
    known_tools._row_rules = {**known_tools._row_rules, TOOLS: unseen}
    plan = compile_plan(known_tools, of_light, today_is=T)
    for sql, left_out in ((plan.sql, set()), (plan.checked_sql, {"retired_yn"})):
        [place] = parse_one(sql, read="trino").find_all(exp.Window)
        asked_of = {c.name for c in place.args["order"].find_all(exp.Column)}
        assert asked_of == {"retired_yn", "lost_yn", "weight", "tool"} - left_out


def test_where_two_tables_meet_each_reads_the_row_kept_of_their_parent_and_not_of_the_other():
    fixed = "d.fixed"
    names = ("id", "bigint", "identifier"), ("tool", "string", "identifier")
    key = {"key_columns": ["tool"], "key_verified": True}
    known_both = snapshot(
        [
            table(LENT, LENT_COLUMNS, **KEY),
            table(fixed, [column(*x) for x in names], **KEY),
            table(TOOLS, TOOL_COLUMNS, "dimension", **key),
        ],
        [TO_TOOL, join(fixed, TOOLS, ["tool", "tool"])],
    )
    repairs = [(1, "t1"), (2, "t2"), (3, "t4"), (4, "t4"), (5, None)]
    held = {LENT: LENT_ROWS, fixed: repairs, TOOLS: TOOL_ROWS}

    def of_both(*filters, **parts) -> QuerySpec:
        counts = [Measure(table=x, aggregation="count", label=x) for x in (LENT, fixed)]
        return QuerySpec(answerable=True, measures=counts, filters=list(filters), **parts)

    # The newest of s is t2 and of r t4, its other retired.
    assert answered(of_both(NEWEST), known_both, held) == [(2, 3)]
    # The relationship said is the loans': a repair's tool is found by its own, and only one.
    said = one(TOOLS, "shed", by="since", via=[TO_TOOL.id])
    assert answered(of_both(said), known_both, held) == [(2, 3)]
    # One of each tool is every tool its rules keep, each a parent's row to both.
    assert answered(of_both(one(TOOLS, "tool", by="since")), known_both, held) == [(5, 4)]
    t1 = Condition(table=LENT, column="tool", op="=", value="t1")
    compile_plan(known_both, of_both(ConditionTree(any_of=[t1, NEWEST])), today_is=T)
    # The last loan of each tool is no repair, though both are of a tool.
    last = one(LENT, "tool", by="on_day")
    labels = Labels(branches=[LabelBranch(when=last, label="last")], otherwise="other")
    which = Dimension(table=LENT, label="which", labels=labels)
    assert _unplanned(of_both(last), known_both) == {"field": "filters[0]"}
    assert _unplanned(of_both(dimensions=[which]), known_both) == {"field": "dimensions[0].labels"}


def test_a_time_since_the_row_before_is_of_the_row_kept_of_each_thing():
    each = Gap(by="on_day", per="no", unit="day")
    since = Measure(table=CHECKS, aggregation="avg", label="since", gap=each)
    spec = QuerySpec(answerable=True, measures=[since])
    # a's three checks are of two days, four apart, and b's two of one.
    assert answered(spec) == [(pytest.approx((4 + 0 + 0) / 3),)]
    a_day = one(CHECKS, "no", "on_day", by="id")
    assert answered(spec.model_copy(update={"filters": [a_day]})) == [(4,)]
    # Beside a figure of the rows kept, and one of a parent's rows kept: t1 was lent on two days.
    beside = [since, figures(CHECKS, one(CHECKS, "no", by="id"))[0]]
    assert answered(spec.model_copy(update={"measures": beside})) == [(pytest.approx(4 / 3), 2)]
    lent = since.model_copy(update={"table": LENT, "gap": each.model_copy(update={"per": "tool"})})
    of_loans = QuerySpec(answerable=True, measures=[lent, figures(LENT, NEWEST)[0]])
    assert answered(of_loans, YARD, YARD_ROWS) == [((0 + 1) / 2, 2)]
    others = of_loans.model_copy(update={"measures": [lent], "filters": [none_of(NEWEST)]})
    assert answered(others, YARD, YARD_ROWS) == [((0 + 1) / 2,)]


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


def test_a_parents_number_is_averaged_by_what_a_figure_and_a_group_keep():
    weight = {"column": {"table": TOOLS, "column": "weight"}}

    def mean(*filters, number=weight) -> Measure:
        said = {"table": LENT, "aggregation": "avg", "label": "mean", "expression": number}
        return Measure.model_validate(said).model_copy(update={"filters": list(filters)})

    def refused(measure: Measure, *filters, **parts) -> bool:
        loans = figures(LENT)[0]
        spec = QuerySpec(answerable=True, measures=[loans, measure], filters=list(filters), **parts)
        bound = compile_plan(YARD, spec, today_is=T).bound
        assert bound is not None
        return parent_over_child(bound) is not None

    last, each_day = one(LENT, "tool", by="on_day"), one(LENT, "on_day")
    long = Condition(table=LENT, column="nights", op=">", value="1")
    a_day = {"dimensions": [Dimension(table=LENT, column="on_day", label="day")]}
    # By the figure's own condition, and by the case that makes its number.
    assert not refused(mean(last)) and refused(mean(long)) and refused(mean(), long)

    # So are they where each loan's is made inside, and averaged outside.
    def in_two(own=(), whole=()) -> bool:
        each = mean(*own).model_copy(update={"aggregation": "max"})
        loan = [Dimension(table=LENT, column="id", label="loan")]
        inner = InnerQuery(measures=[each], dimensions=loan, filters=list(whole))
        of_each = Measure(table="over", aggregation="avg", column="m0", label="mean")
        bound = compile_plan(
            YARD, QuerySpec(answerable=True, measures=[of_each], over=inner), today_is=T
        ).bound
        assert bound is not None
        return parent_over_child(bound) is not None

    assert in_two() and in_two([long]) and in_two(whole=[long])
    assert not in_two([last]) and not in_two(whole=[last])
    case = {"when": last.model_dump(exclude_none=True), "then": weight}
    assert not refused(mean(number={"case": {"branches": [case]}}))
    # A day is of one loan, whose tool may be another day's too.
    assert not refused(mean(), each_day, **a_day) and refused(mean(), **a_day)
    first = QuerySpec(answerable=True, measures=[mean()], filters=[each_day], **a_day)
    assert sorted(answered(first, YARD, YARD_ROWS)) == [(D(2026, 2, 1), 2), (D(2026, 2, 2), 7)]
    # The one row of each tool, of the tools' own rows: a tool is read by every loan of it.
    assert refused(mean(), one(TOOLS, "tool", by="since"))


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


def _unplanned(spec: QuerySpec, knowledge=KEYED) -> dict:
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(knowledge, spec, today_is=T)
    assert refused.value.code == "plan.unplanned"
    return refused.value.params


def test_a_row_is_kept_of_no_table_of_days_and_of_no_inner_query():
    day = column("base_dt", "string", "time", partition_key=True)
    said = {"temporal_partition_keys": ["base_dt"], "latest_partition": {"base_dt": "2026-06-18"}}
    daily = snapshot([table(LOANS, [*LOAN_COLUMNS, day], "snapshot", **said, **KEY)])
    assert _unplanned(asked(LOANS, LAST), daily) == {"field": "filters.0.one_row"}
    by_state = [Dimension(table=LOANS, column="state", label="state")]
    states = Measure(table="over", aggregation="count", label="states")
    spec = QuerySpec(
        answerable=True,
        measures=[states],
        over=InnerQuery(measures=figures(LOANS), dimensions=by_state),
        filters=[one("over", "d0", by="m0")],
    )
    assert _unplanned(spec) == {"field": "filters.0.one_row"}


def test_a_row_is_picked_among_those_its_own_values_say():
    """Not another table's, wherever that is asked, and not by which row another way keeps."""
    of_tool = Condition(table=TOOLS, column="weight", op=">", value="2")
    long = Condition(table=LENT, column="nights", op=">", value="1")
    either = ConditionTree(any_of=[long, of_tool])
    for among, at in (([of_tool], 0), ([either], 0), ([long, one(LENT, "on_day", by="id")], 1)):
        spec = asked(LENT, one(LENT, "tool", by="on_day", among=among))
        assert _unplanned(spec, YARD) == {"field": f"filters.0.one_row.among.{at}"}


def test_a_group_s_label_is_chosen_by_no_row_kept():
    more = ConditionTree.model_validate({"figure": {"measure": 0, "op": ">", "value": 1}})

    def named(when: ConditionTree) -> QuerySpec:
        labels = Labels(branches=[LabelBranch(when=when, label="last")], otherwise="other")
        measures = [*figures(LOANS), Measure(label="which", labels=labels)]
        return asked(LOANS).model_copy(update={"measures": measures})

    for when in (LAST, ConditionTree(any_of=[more, LAST])):
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(KEYED, named(when), today_is=T)
        said = ("labels.row_on_group", {"measure": "which"})
        assert (refused.value.code, refused.value.params) == said
    compile_plan(KEYED, named(more), today_is=T)


def graded(grades: dict[str, list], *measures: Measure, rest=None, **more) -> QuerySpec:
    """The loans' numbers by what they are graded by: each grade asks all of its conditions."""
    branches = [
        LabelBranch(when=ConditionTree(all_of=when), label=name) for name, when in grades.items()
    ]
    grade = Dimension(table=LOANS, label="grade", labels=Labels(branches=branches, otherwise=rest))
    return QuerySpec(
        answerable=True, measures=list(measures) or [NUMBERS], dimensions=[grade], **more
    )


NUMBERS = Measure(table=LOANS, aggregation="count_distinct", column="no", label="numbers")
LAST_OFF = one(LOANS, "no", by="version", among=[OFF])
OVER_THREE = Condition(table=LOANS, column="nights", op=">", value="3")
KEPT = {"good": [LAST, OK], "bad": [OFF, LAST]}


@pytest.mark.parametrize(
    ("spec", "of_each"),
    [
        # The last of a is off and that of b ok; the last of c says neither.
        (graded(KEPT), [("good", 1), ("bad", 1), (None, 1)]),
        # b was last off for seven nights and a for three; c never was, and is with the rest.
        (graded({"long": [LAST_OFF, OVER_THREE]}), [("long", 1), (None, 2)]),
        (graded({"long": [LAST_OFF, OVER_THREE]}, rest="short"), [("long", 1), ("short", 2)]),
        # What else is asked is asked of the row each is graded by: a's last is not ok. (A
        # condition of the figure leaves the grades the question's rows are of, with none in them.)
        (graded(KEPT, filters=[OK]), [("good", 1)]),
        (
            graded(KEPT, NUMBERS.model_copy(update={"filters": [OK]})),
            [("good", 1), ("bad", 0), (None, 0)],
        ),
        # Of what has no such row any row is asked: c was ok once, and for more than ten nights.
        (graded({"long": [LAST_OFF]}, filters=[OK]), [(None, 1)]),
        (graded({"long": [LAST_OFF]}, rest="short", filters=[OK]), [("short", 1)]),
        # Asked twice of the same row, it is one.
        (graded({"good": [LAST, OK, LAST], "bad": [LAST]}), [("good", 1), ("bad", 2)]),
    ],
)
def test_what_things_are_graded_by_one_row_of_each_counts_each_once(spec, of_each):
    assert answered(spec) == of_each


@pytest.mark.parametrize(
    ("spec", "of_each"),
    [
        # The rows of each grade are rows: those that are not the one are of none, a, b and c too.
        (
            graded(KEPT, NUMBERS, figures(LOANS)[0]),
            [("good", 1, 1), ("bad", 1, 1), (None, 3, 5)],
        ),
        # Of another value than the one that says the thing: a row's.
        (
            graded(KEPT, NUMBERS.model_copy(update={"column": "state"})),
            [("good", 1), ("bad", 1), (None, 2)],
        ),
        # How many rows say a number is no number of them.
        (
            graded(KEPT, NUMBERS.model_copy(update={"aggregation": "count"})),
            [("good", 1), ("bad", 1), (None, 4)],
        ),
        # A row need not be the last one, or each grade is told by a row of its own.
        (graded({"good": [ConditionTree(any_of=[LAST, OK])]}), [("good", 3), (None, 1)]),
        (
            graded({"good": [LAST, OK], "bad": [one(LOANS, "no", by="nights"), OFF]}),
            [("good", 1), ("bad", 2), (None, 2)],
        ),
        # Any row of a number is as good as another, and its label is that row's: the least key's.
        (graded({"one": [one(LOANS, "no")]}), [("one", 3), (None, 3)]),
        # Of a number and its state: each has two last rows, one of either.
        (
            graded({"good": [one(LOANS, "no", "state", by="version"), OK]}),
            [("good", 3), (None, 3)],
        ),
    ],
)
def test_what_rows_are_graded_by_leaves_the_others_as_they_are(spec, of_each):
    assert answered(spec) == of_each


def test_a_number_of_the_things_over_another_number_of_them_is_graded_so_too():
    """The numbers whose last is ok, of all of a grade; of the loans of a grade, it is of rows."""
    said = {"table": LOANS, "time_column": None}
    metrics = [
        MetricKnowledge(id=f"m.{name}", name=name, label=name, target_column=of, **said, **how)
        for name, of, how in (
            ("numbers", "no", {"aggregation": "count_distinct"}),
            ("loans", None, {"aggregation": "count"}),
        )
    ]
    known_loans = KEYED.model_copy(update={"metrics": metrics})
    ok = NUMBERS.model_copy(update={"filters": [OK], "divide_by": "m.numbers"})
    of_each = [("good", 1.0), ("bad", 0.0), (None, 0.0)]
    assert answered(graded(KEPT, ok), known_loans) == of_each
    a_loan = NUMBERS.model_copy(update={"divide_by": "m.loans"})
    of_each = [("good", 1.0), ("bad", 1.0), (None, 3 / 5)]
    assert answered(graded(KEPT, a_loan), known_loans) == of_each


def test_the_things_of_some_of_their_rows_are_of_rows_when_graded():
    """The numbers checked again within a week: of the checks that were, whichever is graded."""
    longest = one(CHECKS, "no", by="nights")
    off = CHECKED.model_copy(update={"value": "off"})
    branches = [
        LabelBranch(when=ConditionTree(all_of=[longest, state]), label=name)
        for name, state in (("good", CHECKED), ("bad", off))
    ]
    grade = Dimension(table=CHECKS, label="grade", labels=Labels(branches=branches))
    numbers = Measure(table=CHECKS, aggregation="count_distinct", column="no", label="numbers")
    asked_of = QuerySpec(answerable=True, measures=[numbers], dimensions=[grade])
    assert answered(asked_of) == [("good", 1), ("bad", 1)]
    week = Window(
        column=ColumnRef(table=CHECKS, column="sent_on"),
        anchor=ColumnRef(table=CHECKS, column="on_day"),
        end_days=7,
    )
    soon = numbers.model_copy(update={"window": week})
    asked_of = asked_of.model_copy(update={"measures": [soon]})
    assert answered(asked_of) == [("good", 0), ("bad", 0), (None, 2)]


def test_rows_listed_by_their_grade_are_all_listed():
    listed = graded(KEPT)
    number = Dimension(table=LOANS, column="no", label="number")
    listed = listed.model_copy(update={"measures": [], "dimensions": [number, *listed.dimensions]})
    # (What a listing is, no table defines: these are the loans' own numbers and grades.)
    rows = differ(KEYED, listed, ROWS).actual
    said = [("a", "bad"), ("a", None), ("b", "good"), ("b", None), ("c", None), (None, None)]
    assert rows is not None and sorted(map(tuple, rows), key=str) == said


def test_what_is_reached_from_the_rows_is_not_graded_by_a_row_of_theirs():
    """The sheds of the tools lent, by what the newest tool of each is: a loan of an older tool is
    a loan from the shed all the same."""
    light = Condition(table=TOOLS, column="weight", op="<", value="6")
    heavy = light.model_copy(update={"op": ">="})
    branches = [
        LabelBranch(when=ConditionTree(all_of=[NEWEST, weight]), label=name)
        for name, weight in (("light", light), ("heavy", heavy))
    ]
    grade = Dimension(table=LENT, label="grade", labels=Labels(branches=branches))
    shed = Expression(column=ColumnRef(table=TOOLS, column="shed"))
    sheds = Measure(table=LENT, aggregation="count_distinct", expression=shed, label="sheds")
    spec = QuerySpec(answerable=True, measures=[sheds], dimensions=[grade])
    assert answered(spec, YARD, YARD_ROWS) == [("light", 1), ("heavy", 1), (None, 1)]


def test_a_grade_told_by_no_row_kept_is_the_rows_own():
    assert answered(graded({"good": [OK]})) == [("good", 3), (None, 3)]
    # Two breakdowns each told by a row of its own: neither is the one the numbers are counted by.
    first = graded({"early": [one(LOANS, "no", by="version", earliest=True), OK]})
    both = graded(KEPT)
    both = both.model_copy(update={"dimensions": [*both.dimensions, *first.dimensions]})
    codes = [n.code for n in compile_plan(KEYED, both, today_is=T).notes]
    assert "one_row.graded" not in codes


def test_the_answer_says_that_each_thing_is_counted_once_and_by_which_row():
    spec = graded({"long": [LAST_OFF, OVER_THREE]})
    plan = compile_plan(LOAN_BOOK, spec, today_is=T)
    [told] = [n for n in plan.notes if n.code == "one_row.graded"]
    row = "loan book.revision = loan book.standing = off인 행의 number마다 가장 늦은"
    assert told.params["each"] == "number"
    assert told.params["condition"].text == f"{row} loan book의 revision"
    assert "filter.tree" not in [n.code for n in plan.notes]
    none = "or any where there is none"
    assert set(re.findall(rf"{none}\w*", plan.explain)) == {none}
    # It is asked of the question's rows by the plan alone: no place of the spec says it.
    [(place, row)] = plan.bound.filters
    assert isinstance(row, BoundOneRow) and row.or_has_none
    assert (place, row.source) == ("", "")
    whole = compile_plan(LOAN_BOOK, asked(LOANS, LAST_OFF), today_is=T)
    assert "or any where there is none" not in json.dumps(whole.explain)
    assert "one_row.graded" not in [n.code for n in whole.notes]


def test_rows_are_told_apart_and_put_in_order_by_values_that_have_one():
    more = [column("tags", "array<string>", "other"), column("won", "boolean", "other")]
    known_loans = snapshot([table(LOANS, [*LOAN_COLUMNS, *more], **KEY)])
    for kept in (one(LOANS, "no", by="tags"), one(LOANS, "tags", by="version")):
        assert _unplanned(asked(LOANS, kept), known_loans) == {"field": "filters.0.one_row"}
    compile_plan(known_loans, asked(LOANS, one(LOANS, "no", by="won")), today_is=T)


def test_a_row_is_told_from_its_like_by_the_key_that_was_counted():
    spec = asked(CHECKS, one(CHECKS, "no", "on_day"))

    def kept(**key):
        return snapshot([table(CHECKS, CHECK_COLUMNS, **key)])

    assert answered(spec, kept(unique_sets=[["id"]])) == [(3, 2 + 3 + 7)]
    # Named a key and never counted to be one, or one the person does not see.
    for key in (
        {"key_columns": ["id"]},
        {"key_columns": ["id"], "unique_sets": [["code"]]},
        {"key_columns": ["code"], "key_verified": True},
    ):
        out = differ(kept(**key), spec, ROWS)
        assert (out.kind, out.refusal.split(":")[0]) == ("refused_both", "condition.one_row_order")
    ordered = asked(CHECKS, one(CHECKS, "no", by="on_day"))
    compile_plan(kept(key_columns=["code"], key_verified=True), ordered, today_is=T)
    # A table of nothing but its key.
    days = "d.days"
    of_days = [column("no", "string", "code"), column("on_day", "date", "time")]
    whole = snapshot([table(days, of_days, key_columns=["no", "on_day"], key_verified=True)])
    last = Measure(table=days, aggregation="max", column="on_day", label="last")
    first_of_each = QuerySpec(answerable=True, measures=[last], filters=[one(days, "no")])
    rows = {days: [("a", D(2026, 1, 9)), ("a", D(2026, 1, 5)), ("b", D(2026, 1, 7))]}
    assert answered(first_of_each, whole, rows) == [(D(2026, 1, 7),)]


def test_a_number_a_case_makes_by_the_row_kept_is_compared():
    nights = {"column": {"table": LOANS, "column": "nights"}}
    of_last = {"case": {"branches": [{"when": LAST.model_dump(exclude_none=True), "then": nights}]}}
    many = {"compared": {"expression": of_last, "op": ">", "value": 4}}
    assert answered(asked(LOANS, ConditionTree.model_validate(many))) == [(2, 5 + 17)]


def test_what_a_row_is_picked_among_is_said_as_any_condition_is():
    timed = [*CHECK_COLUMNS, column("at", "timestamp", "time")]
    pair = {"column": {"table": CHECKS, "column": "at"}, "op": ">"}
    pair |= {"other": {"table": CHECKS, "column": "on_day"}}
    not_ok = Condition(table=CHECKS, column="state", op="!=", value="ok")
    among = [ConditionTree.model_validate({"columns": pair}), not_ok]
    spec = asked(CHECKS, one(CHECKS, "no", "on_day", by="sent_on", among=among))
    plan = compile_plan(snapshot([table(CHECKS, timed, **KEY)]), spec, today_is=T)
    codes = [n.code for n in plan.notes]
    assert codes.count("condition.by_day") == codes.count("filter.null_kept") == 1
    [tree] = [n for n in plan.notes if n.code == "filter.tree"]
    assert "no, on_day마다 가장 늦은" in tree.text


LABELS = {"no": "number", "version": "revision", "state": "standing", "nights": "stay"}
LOAN_BOOK = snapshot(
    [
        table(
            LOANS,
            [c.model_copy(update={"label": LABELS.get(c.name)}) for c in LOAN_COLUMNS],
            label="loan book",
            **KEY,
        )
    ]
)


@pytest.mark.parametrize(
    ("which", "told", "explained"),
    [
        (
            LAST,
            "loan book.revision = number마다 가장 늦은 loan book의 revision",
            "the first row per loan book.number by loan book.revision desc, loan book.id desc",
        ),
        (
            one(LOANS, "no", "state", by="version", earliest=True),
            "loan book.revision = number, standing마다 가장 이른 loan book의 revision",
            "the first row per loan book.number, loan book.standing"
            " by loan book.revision asc, loan book.id asc",
        ),
        (
            one(LOANS, "no", by="version", among=[OK]),
            "loan book.revision = loan book.standing = ok인 행의"
            " number마다 가장 늦은 loan book의 revision",
            "the first row per loan book.number by loan book.revision desc, loan book.id desc"
            " of (d.loans.state = ok)",
        ),
        (
            one(LOANS, "no", by="version", among=[OK, LONG_STAY]),
            "loan book.revision = loan book.standing = ok 그리고 loan book.stay > 2인 행의"
            " number마다 가장 늦은 loan book의 revision",
            "the first row per loan book.number by loan book.revision desc, loan book.id desc"
            " of (d.loans.state = ok and d.loans.nights > 2)",
        ),
    ],
)
def test_the_answer_and_the_plan_say_which_row_of_each_thing_is_the_one(which, told, explained):
    plan = compile_plan(LOAN_BOOK, asked(LOANS, which), today_is=T)
    assert [n.text for n in plan.notes if n.code == "filter.tree"] == [f"{told}인 행만 셌습니다."]
    assert f"RowMarks one_row: {explained}\n" in str(plan.explain)


def test_the_plan_says_which_parent_s_row_is_the_one_and_the_rules_it_is_told_by():
    plan = compile_plan(YARD, asked(LENT, NEWEST), today_is=T)
    said = "one_row: the first row per tools.shed by tools.since desc, tools.tool desc; "
    assert said + "rules: not d.tools.retired_yn = Y\n" in str(plan.explain)
    plain = QuerySpec(
        answerable=True,
        measures=figures(LENT),
        filters=[Condition(table=TOOLS, column="weight", op="<", value="6")],
    )
    assert "one_row" not in str(compile_plan(YARD, plain, today_is=T).explain)


@pytest.mark.parametrize(
    ("which", "of_values"),
    [
        # A row of no thing is no complement's of the row kept of each ...
        (none_of(LAST), False),
        (ConditionTree(any_of=[none_of(LAST), OK]), False),
        (ConditionTree(any_of=[LAST, OK]), False),
        (OK, False),
        # ... and one of no value is a complement's of a condition on it, wherever that is.
        (none_of(OK), True),
        (none_of(LAST, OK), True),
        (none_of(ConditionTree(all_of=[LAST, OK])), True),
        (ConditionTree(any_of=[LAST, none_of(OK)]), True),
        (ConditionTree(all_of=[ConditionTree(any_of=[none_of(OK), LAST]), LAST]), True),
    ],
)
def test_a_row_of_no_value_is_told_of_where_a_complement_is_of_a_value(which, of_values):
    notes = compile_plan(KEYED, asked(LOANS, which), today_is=T).notes
    assert ("filter.tree_null" in {n.code for n in notes}) is of_values


def test_the_table_is_read_once_and_no_word_of_the_condition_reaches_the_model():
    out = differ(KEYED, asked(LOANS, LAST), ROWS)
    assert out.sql.count('"d"."loans"') == 1 and "JOIN" not in out.sql
    assert "one_row" not in json.dumps(QuerySpec.model_json_schema())
    assert "one_row" not in asked(LOANS, none_of(OK)).model_dump_json()
    assert "kept" not in RowsIn(table=LENT).model_dump_json()


def test_rows_alike_in_every_order_are_told_apart_by_what_is_read_of_them():
    """The same row of a thing wherever the query reads one, though no key says which."""

    def order(knowledge, *filters) -> list[str]:
        sql = compile_plan(knowledge, asked(LOANS, *filters), today_is=T).sql
        [place] = parse_one(sql, read="trino").find_all(exp.Window)
        return [x.this.name for x in place.args["order"].expressions]

    assert order(KEYED, LAST) == ["version", "id"]
    assert order(KEYED, one(LOANS, "no", by="id")) == ["id"]
    assert order(UNKEYED, LAST) == ["version", "nights"]
    assert order(UNKEYED, LAST, OK) == ["version", "nights", "state"]
    # Not by a value nothing puts in order.
    tagged = [*LOAN_COLUMNS, column("tags", "array<string>", "other")]
    has = Condition(table=LOANS, column="tags", op="is not null")
    assert order(snapshot([table(LOANS, tagged, **KEY)]), LAST, has) == ["version", "id"]
    assert order(snapshot([table(LOANS, tagged)]), LAST) == ["version", "nights"]
    with pytest.raises(PlanRefusal) as refused:
        order(snapshot([table(LOANS, tagged)]), LAST, has)
    assert (refused.value.code, refused.value.params) == ("plan.unplanned", {"field": "one_row"})


def test_no_column_is_carried_that_nothing_reads():
    def carried(knowledge, spec: QuerySpec) -> list[set[str]]:
        sql = parse_one(compile_plan(knowledge, spec, today_is=T).sql, read="trino")
        return [{x.alias for x in s.this.expressions} for s in sql.find_all(exp.Subquery)]

    assert carried(KEYED, asked(LOANS, LAST)) == [{"nights", "one_row"}]
    rows = QuerySpec(answerable=True, measures=figures(LOANS)[:1], filters=[LAST])
    assert carried(KEYED, rows) == [{"one_row"}]
    # What takes a subquery to tell is told of the row first, beside what its place is read by.
    closed = column("closed_yn", "string", "code", excludes_rows_when="Y")
    heaviest = asked(LENT, one(TOOLS, "since", by="weight"))
    place, first = {"tool", "one_row"}, {"tool", "since", "weight", "can_be"}
    assert carried(yard([*SHED_COLUMNS, closed]), heaviest) == [place, first]


def test_what_a_row_is_of_its_thing_is_named_as_no_column_of_its_table():
    named = [*LOAN_COLUMNS, column("one_row", "bigint", "measure")]
    known_loans = snapshot([table(LOANS, named, **KEY)])
    rows = {LOANS: [(*row, row[0] % 3) for row in LOAN_ROWS]}
    asks = Condition(table=LOANS, column="one_row", op=">", value="1")
    # Each number's last, and each state's: the second, whose own column says two.
    of_state = one(LOANS, "state", by="version")
    assert answered(asked(LOANS, LAST, of_state, asks), known_loans, rows) == [(1, 3)]
    assert answered(asked(LOANS, LAST, of_state), known_loans, rows) == [(1, 3)]
    assert answered(asked(LOANS, LAST, asks), known_loans, rows) == [(1, 3)]


def one_rows_refused() -> list[tuple[QuerySpec, object]]:
    """The refusals of a row kept of each thing, each a spec and its knowledge (test_plan_check)."""
    return [
        (asked(CHECKS, one(CHECKS, "no")), UNKEYED),
        (asked(CHECKS, one(CHECKS, "no", by="sent_on"), period=JANUARY), KEYED),
    ]
