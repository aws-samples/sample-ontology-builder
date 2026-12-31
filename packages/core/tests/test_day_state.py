"""The state of a day asked of the newest row of each thing (definition table sense.state_row, D83):
which survey says what a ship was on a day. Both the compiled SQL (on DuckDB) and the interpreter
answer, and every number here was counted by hand. Synthetic data."""

from datetime import date

import pytest
from oracle.engine import differ
from test_query_semantics import column, join, snapshot, table

from core.knowledge.model import MetricKnowledge
from core.query.day_state import last_days, of_its_day
from core.query.plan.as_of import as_of_its_end, graded_by_its_state
from core.query.plan.errors import Unsupported
from core.query.settle import by_sense
from core.query.spec import (
    Case,
    CaseBranch,
    ColumnRef,
    Condition,
    ConditionTree,
    Dimension,
    Expression,
    InnerQuery,
    LabelBranch,
    Labels,
    Measure,
    OneRow,
    Period,
    QuerySpec,
    RowOrder,
    Stated,
    Window,
    one_rows,
)

D = date
SURVEYS, SHIPS, VISITS = "d.surveys", "d.ships", "d.visits"
COLUMNS = [
    column("id", "bigint", "identifier"),
    column("ship", "string", "code"),
    column("port", "string", "code"),
    column("done_on", "date", "time"),
    column("planned_on", "date", "time"),
    column("seen_at", "timestamp", "time"),
    column("round", "bigint", "measure"),
    column("score", "bigint", "measure"),
]
# a was good in May and is not since July; b was poor and is good since the last day of June; c is
# first surveyed in July; d's survey is planned and not done; e is poor.
SURVEYED = [
    (1, "a", "x", D(2026, 5, 1), D(2026, 5, 2), None, 1, 9),
    (2, "a", "x", D(2026, 7, 3), D(2026, 7, 1), None, 2, 2),
    (3, "b", "x", D(2026, 6, 30), D(2026, 6, 30), None, 2, 8),
    (4, "b", "y", D(2026, 3, 1), D(2026, 3, 1), None, 1, 1),
    (5, "c", "y", D(2026, 7, 9), D(2026, 7, 9), None, 1, 9),
    (6, "d", "y", None, D(2026, 6, 1), None, 1, None),
    (7, "e", "y", D(2026, 6, 2), D(2026, 6, 2), None, 1, 3),
]
ROWS = {SURVEYS: SURVEYED}
KEY = {"key_columns": ["id"], "key_verified": True}
FLEET = snapshot([table(SURVEYS, COLUMNS, role="event", **KEY)])


def newest(**said) -> ConditionTree:
    return ConditionTree(
        one_row=OneRow.model_validate({"table": SURVEYS, "each": ["ship"], "by": "done_on"} | said)
    )


def where(name: str, op: str, value) -> Condition:
    return Condition(table=SURVEYS, column=name, op=op, value=value)


GOOD, POOR = where("score", ">=", "5"), where("score", "<", "5")
THINGS = Measure(table=SURVEYS, aggregation="count_distinct", column="ship", label="ships")
COUNT = Measure(table=SURVEYS, aggregation="count", label="surveys")
MOST = Measure(table="over", aggregation="max", column="m0", label="most")
SHIP = Dimension(table=SURVEYS, column="ship", label="ship")
LAST_OF_JUNE = Period(start=D(2026, 6, 30), end=D(2026, 6, 30))
JUNE = Period(start=D(2026, 6, 1), end=D(2026, 6, 30))
LISTED = [Stated(kind="period", quote="the end of June")]


def graded(*measures: Measure, by: ConditionTree | None = None, rest=None, **said) -> QuerySpec:
    """The ships by what their newest survey says of them, a day's state asked."""
    one = by or newest()
    branches = [
        LabelBranch(when=ConditionTree(all_of=[GOOD, one]), label="good"),
        LabelBranch(when=ConditionTree(all_of=[one, POOR]), label="poor"),
    ]
    grade = Dimension(
        table=SURVEYS, label="grade", labels=Labels(branches=branches, otherwise=rest)
    )
    asked = {"dimensions": [grade], "time_sense": "day_state"} | said
    return QuerySpec(answerable=True, measures=list(measures) or [THINGS], **asked)


def kept(*filters, measures=(COUNT,), **said) -> QuerySpec:
    """The surveys that are the newest of their ships, a day's state asked."""
    asked = {"filters": [newest(), *filters], "time_sense": "day_state"} | said
    return QuerySpec(answerable=True, measures=list(measures), **asked)


def answered(spec: QuerySpec, knowledge=FLEET, rows=ROWS) -> list[tuple]:
    out = differ(knowledge, spec, rows)
    assert out.kind == "match", (out.kind, out.detail, out.refusal, out.undefined)
    return sorted(out.actual, key=str)


# On the last of June a is still good and b is good, e is poor. c had no survey yet, and that d has
# one planned is no survey done.
THEN = [("good", 2), ("poor", 1)]


@pytest.mark.parametrize(
    "said",
    [
        {"period": LAST_OF_JUNE},
        {"period": JUNE},  # the last day of the period, whatever its first
        {"period": LAST_OF_JUNE.model_copy(update={"column": None}), "stated": LISTED},
        {"filters": [where("done_on", "<=", "2026-06-30")]},
        {"filters": [where("done_on", "<", "2026-07-01")], "stated": LISTED},
        {"filters": [where("done_on", "between", ["2026-01-01", "2026-06-30"])]},
        {"filters": [where("planned_on", "<=", "2026-06-30")]},
        # Two conditions of one last day, one of them of the first day alone.
        {
            "filters": [
                where("done_on", "<=", "2026-06-30"),
                where("planned_on", "<=", "2026-06-30"),
                where("planned_on", ">=", "2026-01-01"),
            ]
        },
        {"filters": [ConditionTree(all_of=[where("done_on", "<=", "2026-06-30")])]},
    ],
)
def test_what_things_are_graded_by_is_read_as_of_the_day_asked(said):
    assert answered(graded(**said)) == THEN
    # Named as the state of a day by the condition itself, it is the same.
    assert answered(graded(by=newest(as_of=True), **said)) == THEN


def test_with_no_day_said_it_is_the_newest_row_of_all():
    # d's one survey is the newest it has, of no day and of no score.
    assert answered(graded()) == [("good", 2), ("poor", 2), (None, 1)]
    since = where("done_on", ">=", "2026-07-01")
    assert answered(graded(filters=[since])) == [("good", 1), ("poor", 1)]  # c, and a


def test_a_thing_of_no_row_up_to_the_day_is_not_counted_with_those_of_no_label():
    # Asked of the surveys of the second round alone, b is the only ship that had one by then: a, e
    # had others and are with the rest; c, surveyed since, is in none; nor is d, of no day.
    second = newest(among=[where("round", ">=", "2")])
    asked = graded(by=second, period=LAST_OF_JUNE)
    assert answered(asked) == [("good", 1), (None, 2)]
    assert answered(graded(by=second, rest="others", period=LAST_OF_JUNE)) == [
        ("good", 1),
        ("others", 2),
    ]


def test_the_rows_a_question_keeps_are_read_as_of_the_day_asked():
    assert answered(kept(period=LAST_OF_JUNE)) == [(3,)]
    assert answered(kept(GOOD, period=LAST_OF_JUNE)) == [(2,)]
    assert answered(kept(where("done_on", "<=", "2026-05-31"))) == [(2,)]  # a good, b poor
    # What else asks for such a row asks it of the same day: which is the newest of its port, the
    # port of each ship it is of, and what the one kept is graded.
    of_port = ConditionTree(none_of=[newest(each=["port"])])
    assert answered(kept(of_port, period=LAST_OF_JUNE)) == [(1,)]
    whole = graded(COUNT, filters=[newest()], period=LAST_OF_JUNE)
    assert answered(whole) == THEN
    score = Expression(column=ColumnRef(table=SURVEYS, column="score"))
    case = Case(branches=[CaseBranch(when=newest(), then=score)])
    scored = Measure(
        table=SURVEYS, aggregation="max", label="score", expression=Expression(case=case)
    )
    listed = kept(POOR, measures=[scored], dimensions=[SHIP], period=LAST_OF_JUNE)
    assert answered(listed) == [("e", 3)]


def test_one_grade_alone_is_read_as_of_the_day_asked():
    [grade] = graded(by=newest()).dimensions
    assert grade.labels is not None
    alone = Labels(branches=grade.labels.branches[:1], otherwise="others")
    asked = graded(period=LAST_OF_JUNE)
    asked = asked.model_copy(update={"dimensions": [grade.model_copy(update={"labels": alone})]})
    assert answered(asked) == [("good", 2), ("others", 1)]


def test_a_metric_of_the_things_is_graded_as_of_the_day_too():
    book = FLEET.model_copy(
        update={
            "metrics": [
                MetricKnowledge(
                    id="m.ships",
                    name="ships",
                    label="ships",
                    table=SURVEYS,
                    aggregation="count_distinct",
                    target_column="ship",
                    time_column="planned_on",
                )
            ]
        }
    )
    ships = Measure(metric="m.ships", label="ships")
    assert answered(graded(ships, period=LAST_OF_JUNE), book) == THEN


def test_a_state_of_an_inner_question_is_of_the_day_the_outer_one_asks():
    inner = InnerQuery(
        measures=[COUNT],
        dimensions=[Dimension(table=SURVEYS, column="port", label="port")],
        filters=[newest()],
    )
    spec = QuerySpec(
        answerable=True, measures=[MOST], over=inner, period=LAST_OF_JUNE, time_sense="day_state"
    )
    assert answered(spec) == [(2,)]  # a and b in x, e in y
    # Every figure of the inner one is read in it, however many the outer one has.
    two = spec.model_copy(
        update={"over": inner.model_copy(update={"measures": [COUNT, THINGS]}), "stated": LISTED}
    )
    assert by_sense(FLEET, two).read == (0, 1)
    assert answered(two) == [(2,)]
    dated = inner.model_copy(update={"filters": [newest(), where("done_on", "<=", "2026-05-31")]})
    spec = spec.model_copy(update={"over": dated, "period": None})
    assert answered(spec) == [(1,)]  # a in x, b in y


def test_the_grades_of_an_inner_question_are_of_the_day_the_outer_one_asks():
    """How many ships the grade of the most has: two are good, one is poor."""
    inner = InnerQuery(measures=[THINGS], dimensions=graded().dimensions)
    spec = QuerySpec(
        answerable=True,
        measures=[MOST],
        over=inner,
        period=LAST_OF_JUNE,
        stated=LISTED,
        time_sense="day_state",
    )
    assert answered(spec) == [(2,)]
    # Days of the inner one's own are asked for as a state too, and left to another path.
    own = inner.model_copy(update={"period": LAST_OF_JUNE})
    spec = spec.model_copy(update={"over": own, "period": None})
    assert all(x.as_of for x in one_rows(of_its_day(FLEET, spec)))
    out = differ(FLEET, spec, ROWS)
    assert (out.kind, out.detail) == ("unplanned", "one_row.as_of")


@pytest.mark.parametrize(
    "spec",
    [
        # Two last days, one inside an alternative, part of a day, another day of one figure's own.
        graded(
            filters=[where("done_on", "<=", "2026-06-30"), where("planned_on", "<", "2026-06-30")]
        ),
        graded(filters=[ConditionTree(any_of=[where("done_on", "<=", "2026-06-30"), GOOD])]),
        graded(filters=[where("seen_at", "<=", "2026-06-30 09:00:00")]),
        graded(THINGS.model_copy(update={"filters": [where("done_on", "<=", "2026-06-30")]})),
        # A period the question states and nothing in it holds.
        graded(stated=LISTED),
        graded(filters=[where("done_on", ">=", "2026-01-01")], stated=LISTED),
        # No newest by a day: the first of each, one by the round, or no order.
        graded(by=newest(earliest=True), period=LAST_OF_JUNE),
        graded(by=newest(by="round"), period=LAST_OF_JUNE),
        graded(by=newest(by=None), period=LAST_OF_JUNE),
        # Of the rows of a period, no state.
        graded(period=JUNE, time_sense="period"),
        graded(period=JUNE, time_sense="unstated"),
        QuerySpec(answerable=True, measures=[COUNT], period=LAST_OF_JUNE, time_sense="day_state"),
        QuerySpec(answerable=True, dimensions=[SHIP], period=LAST_OF_JUNE, time_sense="day_state"),
        # The newest of each beside the first of each.
        kept(newest(earliest=True), period=LAST_OF_JUNE),
    ],
)
def test_a_question_of_no_such_state_is_as_it_was(spec):
    assert of_its_day(FLEET, spec) is spec


def test_which_rows_are_the_state_s_is_told_by_the_table_that_is_counted():
    state = graded(period=LAST_OF_JUNE)
    read = of_its_day(FLEET, state)
    # Its writer is shown it again by the next question: only which row is meant is told.
    assert [x.as_of for x in one_rows(read)] == [True, True]
    assert (read.time_sense, read.period, read.filters) == ("day_state", LAST_OF_JUNE, [])
    reading = by_sense(FLEET, state)
    assert (reading.spec, reading.read, reading.notes) == (read, (0,), ())
    assert by_sense(FLEET, read).spec == read
    # Then by another column of its own, still the newest by a day first.
    then = [RowOrder(column="round", earliest=True)]
    assert all(x.as_of for x in one_rows(of_its_day(FLEET, graded(by=newest(then=then)))))
    # The moment it was seen is of a day too, however fine.
    fine = [
        column("seen_at", "timestamp(3)", "time") if c.name == "seen_at" else c for c in COLUMNS
    ]
    for known in (FLEET, snapshot([table(SURVEYS, fine, role="event", **KEY)])):
        assert all(x.as_of for x in one_rows(of_its_day(known, graded(by=newest(by="seen_at")))))
    # The day a condition says stays its condition.
    asked = graded(filters=[where("planned_on", "<=", "2026-06-30")])
    said = of_its_day(FLEET, asked)
    assert (said.period, said.filters) == (None, asked.filters)
    # Rows listed with no figure have no sense of their own to be read in.
    listed = kept(POOR, measures=[], dimensions=[SHIP], period=LAST_OF_JUNE)
    assert of_its_day(FLEET, listed).time_sense == "unstated"
    assert differ(FLEET, listed, ROWS).actual == [("e",)]  # (what a listing is, no table defines)
    # Rows of another table, or reached by a join, are no rows of the table counted.
    fleet = snapshot(
        [
            table(SURVEYS, COLUMNS, role="event", **KEY),
            table(SHIPS, [column("ship", "string", "code"), column("built_on", "date", "time")]),
        ]
    )
    for by in (newest(table=SHIPS, by="built_on"), newest(via=["j"])):
        spec = graded(by=by, period=LAST_OF_JUNE)
        assert of_its_day(fleet, spec) is spec
    both = graded(THINGS, Measure(table=SHIPS, aggregation="count", label="n"), period=JUNE)
    assert of_its_day(fleet, both) is both
    # A table kept by the day tells a day's state itself.
    daily = table(SURVEYS, COLUMNS, role="snapshot", temporal_partition_keys=["done_on"], **KEY)
    assert of_its_day(snapshot([daily]), state) is state


def test_the_day_is_told_by_a_date_of_the_rows_and_by_what_the_question_says_itself():
    [surveys] = FLEET.tables
    assert last_days(surveys, kept(where("done_on", "<=", "2026-06-30"))) == [D(2026, 6, 30)]
    # A code that reads like a day is none.
    assert last_days(surveys, kept(where("port", "<=", "2026-06-30"))) == []
    # Nor is a day of a definition's own the day of the question, whatever it is asked of.
    season = ConditionTree(all_of=[where("done_on", "<=", "2026-06-30")], held="season@1")
    assert last_days(surveys, kept(season)) == []
    of_season = COUNT.model_copy(update={"filters": [season]})
    assert last_days(surveys, kept(measures=[of_season])) == []


def test_the_days_of_the_rows_counted_are_not_those_of_another_table_s_state():
    """Visits, each at a survey: what was visited by the end of June, says nothing of the day the
    newest survey is asked as of."""
    visits = [
        column("id", "bigint", "identifier"),
        column("survey", "bigint", "identifier"),
        column("done_on", "date", "time"),
    ]
    fleet = snapshot(
        [table(SURVEYS, COLUMNS, role="event", **KEY), table(VISITS, visits, "event", **KEY)],
        [join(VISITS, SURVEYS, ("survey", "id"))],
    )
    made = Measure(table=VISITS, aggregation="count", label="visits")
    asked = kept(measures=[made], period=LAST_OF_JUNE)
    assert of_its_day(fleet, asked) is asked
    by_june = Condition(table=VISITS, column="done_on", op="<=", value="2026-06-30")
    named = QuerySpec(answerable=True, measures=[made], filters=[newest(as_of=True), by_june])
    assert as_of_its_end(fleet, named).filters == [newest(), by_june]
    # Of the figures of two tables no one's days are the question's.
    both = named.model_copy(update={"measures": [made, COUNT], "filters": [newest(as_of=True)]})
    assert as_of_its_end(fleet, both).filters == [newest()]


def test_a_state_beside_what_else_reads_the_period_is_another_path_s():
    month = Dimension(table=SURVEYS, column="done_on", time_grain="month", label="month")
    several = graded(period=JUNE)
    several = several.model_copy(update={"dimensions": [*several.dimensions, month]})
    out = differ(FLEET, several, ROWS)
    assert (out.kind, out.refusal.split(":")[0]) == ("refused_both", "condition.one_row_period")
    score = Expression(column=ColumnRef(table=SURVEYS, column="score"))
    case = Case(branches=[CaseBranch(when=newest(), then=score)])
    scored = Measure(
        table=SURVEYS, aggregation="avg", label="score", expression=Expression(case=case)
    )
    moving = Window(
        column=ColumnRef(table=SURVEYS, column="done_on"),
        anchor=ColumnRef(table=SURVEYS, column="planned_on"),
        end_days=7,
    )
    for spec in (
        graded(COUNT, period=LAST_OF_JUNE),  # the surveys of a grade are rows, not things
        graded(THINGS, COUNT, period=LAST_OF_JUNE),
        graded(scored, period=LAST_OF_JUNE),
        kept(measures=[scored], filters=[], period=LAST_OF_JUNE),
        graded(period=LAST_OF_JUNE, windows=[moving]),
    ):
        out = differ(FLEET, spec, ROWS)
        assert (out.kind, out.detail) == ("unplanned", "one_row.as_of"), (spec, out)


def test_the_rows_after_the_day_are_left_out_only_of_what_things_are_graded_by():
    up_to = where("done_on", "<", "2026-07-01")
    asked = graded(
        filters=[GOOD], period=LAST_OF_JUNE, time_sense="unstated", by=newest(as_of=True)
    )
    read = as_of_its_end(FLEET, asked)
    assert read.period is None and read.filters == [GOOD, up_to]
    assert [(x.as_of, x.among) for x in one_rows(read)] == [(False, [up_to])] * 2
    planned = where("planned_on", "<=", "2026-06-30")
    said = as_of_its_end(FLEET, asked.model_copy(update={"period": None, "filters": [planned]}))
    assert said.filters == [planned, up_to] and next(one_rows(said)).among == [up_to]
    now = as_of_its_end(FLEET, asked.model_copy(update={"period": None}))
    assert now.filters == [GOOD] and [x.among for x in one_rows(now)] == [[]] * 2
    # In an inner question it is the inner one's rows.
    inner = InnerQuery(measures=[THINGS], dimensions=asked.dimensions, filters=[GOOD])
    over = QuerySpec(answerable=True, measures=[MOST], over=inner, period=LAST_OF_JUNE)
    read = as_of_its_end(FLEET, over)
    assert read.filters == [] and read.over is not None and read.over.filters == [GOOD, up_to]
    assert graded_by_its_state(asked) and graded_by_its_state(over)
    # Of the rows kept there is nothing more to leave out.
    whole = asked.model_copy(update={"filters": [newest(as_of=True), GOOD]})
    assert not graded_by_its_state(whole)
    assert as_of_its_end(FLEET, whole).filters == [newest(among=[up_to]), GOOD]
    # Two such rows in the labels are what no thing is graded by.
    [grade] = asked.dimensions
    for told in (
        [planned, where("done_on", "<", "2026-05-01")],
        [where("done_on", "!=", "2026-06-30")],
    ):
        with pytest.raises(Unsupported) as refused:
            as_of_its_end(FLEET, asked.model_copy(update={"period": None, "filters": told}))
        assert refused.value.params == {"field": "one_row.as_of"}
    other = graded(by=newest(each=["port"], as_of=True)).dimensions
    two = asked.model_copy(update={"dimensions": [grade, *other]})
    assert not graded_by_its_state(two)
    with pytest.raises(Unsupported):  # no less where nothing is counted
        as_of_its_end(FLEET, two.model_copy(update={"measures": []}))
    assert not graded_by_its_state(graded())


def test_a_row_of_no_day_beside_the_state_leaves_it_what_things_are_graded_by():
    """The state is named by hand here, and the other row is the newest of all time."""
    beside = graded(COUNT, by=newest(as_of=True), filters=[newest()], period=LAST_OF_JUNE)
    beside = beside.model_copy(update={"time_sense": "unstated"})
    assert graded_by_its_state(beside)
    # The surveys of a grade are rows, whichever of them are kept.
    out = differ(FLEET, beside, ROWS)
    assert (out.kind, out.detail) == ("unplanned", "one_row.as_of")
    [grade] = beside.dimensions
    assert grade.labels is not None
    first = LabelBranch(
        when=ConditionTree(all_of=[GOOD, newest(as_of=True), newest(earliest=True)]), label="good"
    )
    labels = grade.labels.model_copy(update={"branches": [first]})
    beside = beside.model_copy(
        update={"dimensions": [grade.model_copy(update={"labels": labels})], "filters": []}
    )
    assert graded_by_its_state(beside)
