"""The rows a document says are one thing written again are counted once wherever a question counts
them (core.query.repeated_rows): what is answered of a survey some of whose sheets were read in
twice is what is answered of the same survey with none that was, by the compiled SQL on DuckDB
and by the interpreter. A made-up survey."""

import json
from datetime import UTC, date, datetime
from typing import Any

import pytest
from oracle.engine import differ
from test_query_semantics import column, join, snapshot, table
from test_rows_alike import Asks

from core.documents.evidence import GivenRule
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.knowledge.rows_alike import RowsAlike, read_alike
from core.query.document_repeats import Repeats
from core.query.plan import PlanRefusal, compile_plan
from core.query.repeated_rows import (
    Once,
    Unheld,
    Upheld,
    aside_notes,
    carried_out,
    differs_in,
    held_by_code,
    once_notes,
    shown_rules,
    with_once,
    without_once,
)
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Derived,
    Dimension,
    During,
    Expression,
    Funnel,
    Gap,
    InnerQuery,
    Measure,
    MeasureCompare,
    OneRow,
    Overall,
    Period,
    QuerySpec,
    RecordSource,
    RowsHaving,
    RowsIn,
    Sort,
    Step,
    Top,
    TopPerGroup,
)

SHEETS, MARKS, NOTES = "svy.sheets", "svy.marks", "svy.notes"
QUERIES, DESKS = "svy.queries", "svy.desks"
D = date


def ident(name: str, kind: str = "bigint") -> Any:
    return column(name, kind, "identifier")


def keyed(name: str, *columns: Any, role: str = "event", key: str = "", **more: Any) -> Any:
    said = {"key_columns": [key or columns[0].name], "key_verified": True, **more}
    return table(name, [*columns], role=role, **said)


SURVEY = snapshot(
    [
        keyed(
            DESKS, ident("desk_id", "string"), column("area", "string", "code"), role="dimension"
        ),
        keyed(
            SHEETS,
            ident("sheet_id"),
            column("form_ref", "string", "identifier", label="Form number"),
            ident("desk_id", "string"),
            column("day", "date", "time"),
            column("state", "string", "code", values=["D", "X"]),
            column("pages", "bigint", "measure"),
            label="Sheets",
        ),
        keyed(
            MARKS,
            ident("mark_id"),
            ident("sheet_id"),
            ident("question"),
            column("score", "bigint", "measure"),
        ),
        keyed(NOTES, ident("note_id"), ident("mark_id")),
        keyed(
            QUERIES, ident("query_id"), ident("sheet_id"), column("minutes", "bigint", "measure")
        ),
    ],
    [
        join(SHEETS, DESKS, ("desk_id", "desk_id")),
        join(MARKS, SHEETS, ("sheet_id", "sheet_id")),
        join(NOTES, MARKS, ("mark_id", "mark_id")),
        join(QUERIES, SHEETS, ("sheet_id", "sheet_id")),
    ],
    [
        MetricKnowledge(
            id=f"svy.{name}",
            name=name,
            label=name,
            table=SHEETS,
            aggregation="count",
            target_column=None,
            time_column="day",
            divide_by=below,
            filters=filters,
        )
        for name, below, filters in (
            ("all", None, []),
            ("blank", "svy.all", [{"column": "state", "op": "=", "value": "X"}]),
        )
    ]
    + [
        MetricKnowledge(
            id=f"svy.{name}",
            name=name,
            label=name,
            table=of,
            aggregation="count",
            target_column=None,
            time_column=None,
            divide_by=below,
            filters=[],
        )
        for name, of, below in (
            ("asks", QUERIES, None),
            ("sheets_per_ask", SHEETS, "svy.asks"),
            ("asks_per_sheet", QUERIES, "svy.all"),
        )
    ],
)

# Two sheets of number a, three of c; two of no number, alike in all they say, and no copies.
CLEAN_SHEETS = [
    (1, "a", "d1", D(2031, 5, 1), "D", 4),
    (3, "b", "d1", D(2031, 5, 2), "X", 6),
    (4, None, "d2", D(2031, 5, 2), "D", 8),
    (5, None, "d2", D(2031, 5, 2), "D", 8),
    (6, "c", "d2", D(2031, 5, 3), "D", 10),
    (9, "d", "d1", D(2031, 6, 1), "D", 1),
]
AGAIN = {2: 1, 7: 6, 8: 6}
OF = {row[0]: row for row in CLEAN_SHEETS}
CLEAN_MARKS = [
    (1, 1, 1, 5),
    (2, 1, 2, 3),
    (3, 3, 1, 2),
    (4, 4, 1, 1),
    (5, 5, 1, 1),
    (6, 6, 1, 7),
    (7, None, 1, 9),
]
CLEAN_QUERIES = [(1, 1, 10), (2, 6, 20), (3, 4, 30), (4, 6, 40)]
DESK_ROWS = [("d1", "north"), ("d2", "south")]


def rows(again: bool) -> dict[str, list[tuple]]:
    """The survey, its sheets with the marks on them read in again or not. A query about a sheet
    is made once, of whichever of them it was made of."""
    sheets, marks, queries = [*CLEAN_SHEETS], [*CLEAN_MARKS], [*CLEAN_QUERIES]
    for new, old in AGAIN.items() if again else ():
        sheets.append((new, *OF[old][1:]))
        marks += [(new * 10 + m, new, q, s) for m, of, q, s in CLEAN_MARKS if of == old]
    if again:
        queries[1], queries[3] = (2, 7, 20), (4, 7, 40)
    return {DESKS: DESK_ROWS, SHEETS: sheets, MARKS: marks, QUERIES: queries}


ONCE, AGAIN_ROWS = rows(False), rows(True)
SAME = OneRow(table=SHEETS, each=["form_ref"])
DATA = read_alike(SURVEY, SHEETS, ["form_ref"], Asks(AGAIN_ROWS, SURVEY), 10**6)


def rule(data: RowsAlike | None = DATA, document: str = "book", **said: Any) -> Upheld:
    said = {"row": SAME, **said}
    said = {"statements": ["s1", "s2"], "quote": "are one answer", **said}
    repeats = Repeats(data=data, **said)
    return Upheld(document_id=document, document=f"{document}.md", repeats=repeats)


def known(*rules: Upheld, view: KnowledgeSnapshot = SURVEY) -> KnowledgeSnapshot:
    """The survey as a question is read on it, with what its documents say."""
    read = view.model_copy()
    given = []
    for x in rules or (rule(),):
        said = {"document": x.document, "kind": "rule", "says": "Two of one number are one answer"}
        given.append(GivenRule(said))
        given[-1].repeats = [x]
    read._document_rules = [GivenRule({"document": "x.md", "kind": "rule", "says": "."}), *given]
    return read


TOLD = known()


def count(of: str = SHEETS, **more: Any) -> Measure:
    return Measure(table=of, aggregation="count", label=f"rows of {of}", **more)


def total(of: str, name: str, how: str = "sum") -> Measure:
    return Measure.model_validate(
        {"table": of, "column": name, "aggregation": how, "label": f"{how} {name}"}
    )


def by(of: str, name: str, **more: Any) -> Dimension:
    return Dimension(table=of, column=name, label=name, **more)


def asked(*measures: Measure, **more: Any) -> QuerySpec:
    return QuerySpec(answerable=True, measures=list(measures), **more)


def held(name: str, value: str, of: str = SHEETS, op: Any = "=") -> Condition:
    return Condition(table=of, column=name, op=op, value=value)


# What the interpreter says nothing of: a list of records, a middle value, two rows of a moment.
# A figure of two tables' rows, one of them kept by its own.
ALONE = {"measures.none", "measure.aggregation", "gap.same_moment", "plan.unplanned"}


def answered(spec: QuerySpec, data: dict[str, list[tuple]]) -> list[tuple]:
    out = differ(SURVEY, spec, data)
    alone = out.undefined in ALONE
    assert alone or out.kind == "match", (out.kind, out.detail, out.refusal, out.undefined)
    assert out.actual is not None
    return sorted(out.actual, key=repr)


MAY = Period(start=D(2031, 5, 1), end=D(2031, 5, 31))
EVERY = Period(start=D(2031, 5, 1), end=D(2031, 6, 30))
PAGES = total(SHEETS, "pages")
SCORES = total(MARKS, "score")
METRIC = Measure(metric="svy.all", label="all")
SHARE = Measure(metric="svy.blank", label="blank")
PER_ASK = Measure(metric="svy.sheets_per_ask", label="sheets of an ask")
AREAS = Measure(table=DESKS, aggregation="count", label="desks")
MANY = RowsHaving.model_validate({"aggregation": "count", "op": ">=", "value": 4})


JUNE = Period(start=D(2031, 6, 1), end=D(2031, 6, 30))
DAYS_BETWEEN = Measure(
    table=SHEETS, aggregation="avg", gap=Gap(by="day", per="desk_id"), label="days between"
)
PAGES_LISTED = Measure(table=SHEETS, aggregation="list", column="pages", label="pages of each")
EVERY_PAGE = total(SHEETS, "pages").model_copy(update={"overall": Overall()})
EVERY_COUNT = count(overall=Overall())
TWICE_PAGES = Measure(
    table=SHEETS,
    aggregation="sum",
    expression=Expression(
        op="*",
        left=Expression(column=ColumnRef(table=SHEETS, column="pages")),
        right=Expression(number=2),
    ),
    label="sides",
)
OVER_THREE = MeasureCompare(measure=0, op=">", value=3)
OVER_ONE = MeasureCompare(measure=0, op=">", value=1)


def with_many(having: RowsHaving | None, **more: Any) -> RowsIn:
    return RowsIn(table=SHEETS, having=having, within="ever", **more)


@pytest.mark.parametrize(
    "spec",
    [
        asked(count()),
        asked(count(), PAGES, total(SHEETS, "pages", "avg"), total(SHEETS, "pages", "max")),
        asked(count(), PAGES, dimensions=[by(SHEETS, "desk_id")]),
        asked(count(), dimensions=[by(DESKS, "area")]),
        asked(count(), dimensions=[by(SHEETS, "day", time_grain="month")], period=EVERY),
        asked(count(), PAGES, period=MAY),
        asked(count(), filters=[held("state", "D")]),
        asked(count(filters=[held("state", "X")]), count(), dimensions=[by(SHEETS, "desk_id")]),
        asked(total(SHEETS, "form_ref", "count_distinct"), count()),
        asked(count(), dimensions=[by(SHEETS, "desk_id")], top=Top(measure=0, n=1)),
        asked(METRIC, period=MAY),
        asked(SHARE),
        asked(SHARE, dimensions=[by(DESKS, "area")]),
        asked(PER_ASK),
        asked(PER_ASK, dimensions=[by(SHEETS, "desk_id")]),
        asked(
            count(),
            Measure(derive=Derived(op="share", of=0), label="share"),
            dimensions=[by(SHEETS, "desk_id")],
        ),
        # The rows written again with them, by the sheet each is of; one of no sheet stays.
        asked(count(MARKS), SCORES),
        asked(SCORES, dimensions=[by(MARKS, "question")]),
        asked(SCORES, dimensions=[by(SHEETS, "desk_id")], filters=[held("state", "D")]),
        asked(count(), count(MARKS)),
        asked(count(), SCORES, dimensions=[by(SHEETS, "desk_id")]),
        # Beside rows of their own, which are each counted.
        asked(count(), count(QUERIES)),
        asked(count(), PAGES, total(QUERIES, "minutes"), dimensions=[by(SHEETS, "desk_id")]),
        asked(SCORES, count(QUERIES)),
        # The rows themselves, a list of them.
        asked(
            dimensions=[by(SHEETS, name) for name in ("sheet_id", "form_ref", "pages")],
            records_from=RecordSource(table=SHEETS),
        ),
        asked(dimensions=[by(SHEETS, name) for name in ("sheet_id", "form_ref", "pages")]),
        # Figures read of a row beside others of its own, and beside those of other groups.
        asked(DAYS_BETWEEN),
        asked(DAYS_BETWEEN, count(), dimensions=[by(SHEETS, "desk_id")]),
        asked(total(SHEETS, "pages", "median"), total(SHEETS, "pages", "p90")),
        asked(PAGES_LISTED, dimensions=[by(SHEETS, "desk_id")]),
        asked(EVERY_PAGE, count(), dimensions=[by(SHEETS, "desk_id")]),
        asked(count(), EVERY_COUNT, dimensions=[by(SHEETS, "desk_id")]),
        asked(count(), count(period_shift="previous"), period=JUNE),
        asked(TWICE_PAGES, dimensions=[by(SHEETS, "desk_id")]),
        asked(count(), dimensions=[by(SHEETS, "pages", bins=[5, 9])]),
        asked(count(), dimensions=[by(SHEETS, "desk_id")], compare=[OVER_THREE]),
        asked(
            count(),
            dimensions=[by(SHEETS, "desk_id"), by(SHEETS, "state")],
            top_per_group=TopPerGroup(dimension=0, n=1),
        ),
        asked(
            count(),
            Measure(derive=Derived(op="running_total", of=0), label="so far"),
            dimensions=[by(SHEETS, "day", time_grain="day")],
            period=EVERY,
        ),
        asked(count(), dimensions=[by(SHEETS, "desk_id")], sort=Sort(measure=0)),
        # A query computed first, and things kept by what their rows come to.
        asked(
            Measure(table="over", aggregation="max", column="m0", label="most"),
            over=InnerQuery(measures=[count()], dimensions=[by(SHEETS, "desk_id")]),
        ),
        asked(AREAS, rows_in=[with_many(MANY)]),
        asked(AREAS, rows_in=[with_many(MANY, present=False)]),
        asked(count(), rows_in=[RowsIn(table=SHEETS, having=MANY, subject=DESKS, within="ever")]),
        asked(count(rows_in=[RowsIn(table=SHEETS, having=MANY, subject=DESKS, within="ever")])),
    ],
)
def test_a_survey_read_in_twice_is_answered_as_the_survey(spec: QuerySpec):
    once = with_once(TOLD, spec)
    assert [x.id for x in once.placed] == once.spec.counted_once == [rule().id]
    assert answered(once.spec, AGAIN_ROWS) == answered(spec, ONCE)
    # And it does change what was counted, or it would be told of nothing.
    assert answered(spec, AGAIN_ROWS) != answered(spec, ONCE) or "distinct" in repr(spec)
    # Nothing is written twice where nothing was: the same answer.
    assert answered(once.spec, ONCE) == answered(spec, ONCE)
    # Placed again it is the same spec, and taken out as it was written.
    assert with_once(TOLD, once.spec).spec == once.spec
    assert without_once(TOLD, once.spec) == spec == without_once(None, once.spec)


@pytest.mark.parametrize(
    "spec",
    [
        asked(count(QUERIES), total(QUERIES, "minutes")),
        asked(count(QUERIES), dimensions=[by(SHEETS, "desk_id")]),
        asked(count(QUERIES), filters=[held("state", "D")]),
        asked(AREAS),
        # Whether a desk has any sheet is the same whichever of them are counted.
        asked(AREAS, rows_in=[with_many(None)]),
        asked(AREAS, rows_in=[with_many(None, filters=[held("state", "X")])]),
        # What a row named by its own key holds, read in again or not.
        asked(count(), PAGES, filters=[held("sheet_id", "6")]),
        asked(PAGES, filters=[ConditionTree(all_of=[held("sheet_id", "6")])]),
        asked(count(filters=[held("sheet_id", "6")])),
        asked(SCORES, filters=[held("sheet_id", "6", MARKS)]),
        asked(SCORES, filters=[held("sheet_id", "6")]),
        asked(dimensions=[by(SHEETS, "pages")], filters=[held("sheet_id", "6")]),
    ],
)
def test_what_counts_none_of_those_rows_is_as_it_was(spec: QuerySpec):
    assert with_once(TOLD, spec) == Once(spec)
    assert answered(spec, AGAIN_ROWS) == answered(spec, ONCE)


def test_a_rule_touches_a_spec_only_where_it_is_given():
    spec = asked(count())
    assert with_once(SURVEY, spec) == Once(spec)
    refused = QuerySpec(answerable=False, measures=[count()])
    assert with_once(TOLD, refused) == Once(refused)


# ---- what is not certain --------------------------------------------------------------------


def measured(again: dict[str, list[tuple]], view: KnowledgeSnapshot = SURVEY) -> RowsAlike:
    return read_alike(view, SHEETS, ["form_ref"], Asks(again, view), 10**6)


# Queries made of one copy and of the other: whether they are one query again nothing says.
SPREAD = AGAIN_ROWS | {QUERIES: [(1, 1, 10), (2, 7, 20), (3, 4, 30), (4, 8, 40)]}
OF_SHEETS = During(
    column=ColumnRef(table=SHEETS, column="day"), table=SHEETS, start="day", end="day"
)
FUNNEL = Funnel(
    table=SHEETS,
    subject="desk_id",
    time="day",
    steps=[Step(label=x, filters=[held("state", x)]) for x in ("D", "X")],
)


@pytest.mark.parametrize(
    ("spec", "why"),
    [
        (asked(count(NOTES)), "rows of rows written again"),
        (asked(count(), count(NOTES)), "rows of rows written again"),
        (asked(Measure(metric="svy.asks_per_sheet", label="asks of a sheet")), "one side"),
        (asked(count(), during=OF_SHEETS), "periods read of the rows"),
        (
            asked(AREAS, rows_in=[RowsIn(table=MARKS, having=MANY, within="ever")]),
            "what rows written again come to",
        ),
        (asked(count(), filters=[held("sheet_id", ["6", "7"], op="in")]), "one by one"),
        (asked(SCORES, filters=[held("sheet_id", ["6", "7"], MARKS, "in")]), "one by one"),
    ],
)
def test_what_is_not_certain_to_be_counted_right_is_handed_on(spec: QuerySpec, why: str):
    with pytest.raises(Unheld, match=why) as raised:
        with_once(TOLD, spec)
    assert raised.value.rule.id == rule().id


def test_rows_tied_to_either_of_two_written_twice_are_handed_on():
    data = measured(SPREAD)
    assert [h.how for h in data.hung if h.table == QUERIES] == ["mixed"]
    told = known(rule(data))
    with pytest.raises(Unheld, match="tied"):
        with_once(told, asked(count(QUERIES)))
    # What counts none of them is counted as ever.
    assert with_once(told, asked(count())).placed


def test_a_figure_of_a_column_the_rows_differ_in_is_told_by_its_sql():
    # A second sheet of b is alike; the last of c says one page more.
    sheets = [*AGAIN_ROWS[SHEETS][:-1], (10, *OF[3][1:]), (8, "c", "d2", D(2031, 5, 3), "D", 11)]
    data = measured(AGAIN_ROWS | {SHEETS: sheets})
    assert data.apart == {"pages": 1}
    told, differing = known(rule(data)), rule(data)
    for figure, read in ((count(), None), (PAGES, "pages")):
        once = with_once(told, asked(figure))
        assert once.placed == (differing,)
        sql = compile_plan(told, once.spec, today_is=D(2031, 7, 1)).sql
        assert differs_in(once.placed, sql) == (read and (differing, read))
        # Alike in all they say, no column of them is another's to choose.
        assert differs_in([rule(), COPIES], sql) is None
        assert differs_in([COPIES, differing], sql) == (read and (differing, read))


# ---- a question about the rows themselves ----------------------------------------------------


@pytest.mark.parametrize(
    "spec",
    [
        asked(count(), excluded_terms=[rule().id]),
        asked(PAGES, excluded_terms=[rule().id]),
        # How many there are of each number, and of how many there are two.
        asked(count(), dimensions=[by(SHEETS, "form_ref")]),
        asked(count(), dimensions=[by(SHEETS, "form_ref")], compare=[OVER_ONE]),
        asked(METRIC, dimensions=[by(SHEETS, "form_ref")]),
        asked(count(), filters=[held("form_ref", "a")]),
        asked(
            Measure(table="over", aggregation="count", label="numbers"),
            over=InnerQuery(measures=[count()], dimensions=[by(SHEETS, "form_ref")]),
        ),
    ],
)
def test_a_question_about_the_rows_themselves_counts_every_one(spec: QuerySpec):
    once = with_once(TOLD, spec)
    assert once == Once(spec, (), (rule(),))
    assert [n.code for n in aside_notes(TOLD, once.aside)] == ["document.rows_every"]
    assert answered(spec, AGAIN_ROWS)


def test_a_sum_by_what_the_rows_are_alike_in_is_still_of_each_once():
    for figures in ([PAGES], [PAGES, count()], [total(SHEETS, "pages", "count_distinct")]):
        for more in (
            {"dimensions": [by(SHEETS, "form_ref")]},
            {"filters": [held("form_ref", "a")]},
        ):
            spec = asked(*figures, **more)
            once = with_once(TOLD, spec)
            assert once.placed and not once.aside
            assert answered(once.spec, AGAIN_ROWS) == answered(spec, ONCE)
    # Of some of the numbers is of the sheets of each.
    some = asked(count(), filters=[held("form_ref", ["a", "c"], op="in")])
    assert answered(with_once(TOLD, some).spec, AGAIN_ROWS) == [(2,)]


# ---- a row that says itself that it repeats another ------------------------------------------

BLANK = held("state", "X")
COPIES = rule(None, row=None, left_out=BLANK, statements=["s7"])
WITHOUT = ONCE | {SHEETS: [r for r in ONCE[SHEETS] if r[4] != "X"]}
MARKED = known(COPIES)


@pytest.mark.parametrize(
    "spec",
    [
        asked(count(), PAGES),
        asked(count(), dimensions=[by(DESKS, "area")]),
        asked(count(), dimensions=[by(SHEETS, "desk_id")], filters=[held("state", "D")]),
        asked(count(), filters=[held("state", "X", op="!=")]),
        asked(count(), filters=[ConditionTree(none_of=[BLANK])]),
        asked(count(), count(QUERIES), dimensions=[by(SHEETS, "desk_id")]),
        asked(AREAS, rows_in=[with_many(None)]),
        asked(AREAS, rows_in=[with_many(MANY)]),
        asked(dimensions=[by(SHEETS, "sheet_id"), by(SHEETS, "pages")]),
    ],
)
def test_rows_that_say_they_repeat_are_left_out(spec: QuerySpec):
    once = with_once(MARKED, spec)
    assert once.spec.counted_once == [COPIES.id] and not once.aside
    assert answered(once.spec, ONCE) == answered(spec, WITHOUT)
    assert with_once(MARKED, once.spec).spec == once.spec
    written = asked(count(), filters=[ConditionTree(none_of=[BLANK])])
    assert without_once(MARKED, once.spec) == spec or spec == written


@pytest.mark.parametrize(
    "spec",
    [
        asked(count(), filters=[BLANK]),
        asked(count(filters=[BLANK]), count()),
        asked(count(), dimensions=[by(SHEETS, "state")]),
        asked(count(), filters=[held("state", ["D", "X"], op="in")]),
        asked(count(), excluded_terms=[COPIES.id]),
    ],
)
def test_a_question_about_the_rows_that_repeat_counts_them(spec: QuerySpec):
    assert with_once(MARKED, spec) == Once(spec, (), (COPIES,))


def test_two_rules_leave_rows_out_of_what_a_question_keeps_things_by():
    late = rule(None, row=None, left_out=held("pages", "8", op=">="), statements=["s8"])
    spec = asked(count(), rows_in=[with_many(None, subject=DESKS)])
    once = with_once(known(COPIES, late), spec)
    assert once.spec.counted_once == [COPIES.id, late.id]
    [desks], [both] = once.spec.rows_in[0].kept[:1], [once.spec.rows_in[0].kept]
    assert desks != both[1] and len(both) == 2 == len(once.spec.filters)
    kept = [r for r in ONCE[SHEETS] if r[4] != "X" and r[5] < 8]
    assert answered(once.spec, ONCE) == answered(spec, ONCE | {SHEETS: kept}) == [(2,)]
    assert without_once(known(COPIES, late), once.spec) == spec


def test_what_hangs_on_a_row_left_out_is_counted():
    for spec in (asked(SCORES), asked(count(QUERIES)), asked(count(NOTES))):
        assert with_once(MARKED, spec) == Once(spec)
    with pytest.raises(Unheld, match="steps"):
        with_once(MARKED, QuerySpec(answerable=True, funnel=FUNNEL))
    # Each step of a funnel counts its subjects once, whichever of two sheets is read.
    funnel = QuerySpec(answerable=True, funnel=FUNNEL)
    assert with_once(TOLD, funnel) == Once(funnel)
    assert answered(funnel, AGAIN_ROWS) == answered(funnel, ONCE)


# ---- which rules code holds ------------------------------------------------------------------


def seen(**columns: Any) -> KnowledgeSnapshot:
    """The survey with its sheets' table as another is shown it."""
    tables = [t.model_copy(update=columns) if t.id == SHEETS else t for t in SURVEY.tables]
    return SURVEY.model_copy(update={"tables": tables})


def test_code_holds_what_was_measured_of_a_table_whose_columns_are_all_there():
    assert carried_out(TOLD) == [rule()] and carried_out(SURVEY) == []
    [sheets] = [t for t in SURVEY.tables if t.id == SHEETS]
    [stated] = {x.id for x in carried_out(TOLD)}
    assert stated.startswith("once_") and not any(c.isdigit() for c in stated)
    # The same rule whichever of its statements a question is given it by.
    twice = known(rule(), rule())
    assert carried_out(twice) == [rule()]
    without = {
        "not measured": known(rule(None)),
        "an order says which": known(
            rule(row=OneRow(table=SHEETS, each=["form_ref"], by="day", earliest=True))
        ),
        "two rules of a table": known(rule(), rule(document="other")),
        "a key not confirmed": known(view=seen(key_verified=False)),
        "a column not shown": known(
            view=seen(columns=[c for c in sheets.columns if c.name != "form_ref"])
        ),
        "the key not shown": known(
            view=seen(columns=[c for c in sheets.columns if c.name != "sheet_id"])
        ),
        "no such table": known(
            view=SURVEY.model_copy(update={"tables": [t for t in SURVEY.tables if t.id != SHEETS]})
        ),
        "of rows a column of tells, not shown": known(
            rule(row=SAME.model_copy(update={"among": [held("gone", "D")]}))
        ),
        "left out by a column not shown": known(rule(None, row=None, left_out=held("gone", "D"))),
    }
    assert {name: carried_out(view) for name, view in without.items()} == {
        name: [] for name in without
    }
    # A row that says itself that it repeats needs no key, and one more rule of the kind is held.
    assert carried_out(known(COPIES, view=seen(key_verified=False))) == [COPIES]
    other = rule(None, "other", row=None, left_out=held("state", "D"), statements=["s9"])
    # Of a table one of whose rows may be left out by another, which one is taken is not certain.
    assert carried_out(known(rule(), COPIES, other)) == [COPIES, other]


def test_the_rows_that_cannot_be_the_one_are_never_it():
    """Of two sheets of one number the one filed by hand is not the answer."""
    among = rule(row=SAME.model_copy(update={"among": [held("state", "D")]}))
    # Of number a the first was filed by hand.
    first = [(*r[:4], "X" if r[0] == 1 else r[4], r[5]) for r in AGAIN_ROWS[SHEETS]]
    spec = asked(count(), PAGES)
    once = with_once(known(among), spec)
    # Of b, whose only sheet was, there is none; each of no number stays.
    assert answered(once.spec, AGAIN_ROWS | {SHEETS: first}) == [(5, 4 + 8 + 8 + 10 + 1)]


# ---- what its writer reads -------------------------------------------------------------------


def test_a_writer_is_told_of_the_rules_code_holds_and_of_nothing_where_there_are_none():
    """The request of a project no such rule is given is the one it was, to the letter."""
    from core.prompts import text
    from core.query.intent import catalog, system_for

    said = {"document": "book", "kind": "rule", "says": "Two of one number are one answer"}
    unmarked = SURVEY.model_copy()
    unmarked._document_rules = [{**x} for x in TOLD._document_rules]
    unmeasured = known(rule(None))
    piece = text("query/intent/kept-rules")
    for view in (unmarked, unmeasured, SURVEY):
        assert shown_rules(view) is view._document_rules
        assert piece not in system_for(view)
    assert system_for(TOLD) == system_for(unmarked) + piece
    assert catalog(unmeasured) == catalog(unmarked)
    first, held_one = shown_rules(TOLD)
    assert first == unmarked._document_rules[0]
    assert list(held_one.items()) == [
        ("document", "book.md"),
        ("kind", "rule"),
        ("kept_by_code", rule().id),
        ("says", said["says"]),
    ]
    assert catalog(TOLD) == catalog(unmarked) | {"document_rules": [first, held_one]}


def test_what_code_places_is_never_its_writer_s_to_write_nor_shown_it_as_its_own():
    from core.query.intent import to_spec, tool_spec

    class Sent(Exception):
        pass

    class Client:
        def converse(self, **request: Any) -> Any:
            raise Sent(json.dumps(request["messages"], ensure_ascii=False))

    assert "counted_once" not in json.dumps(tool_spec(TOLD), ensure_ascii=False)
    spec = asked(count())
    assert "counted_once" not in spec.model_dump_json()
    once = with_once(TOLD, spec).spec
    assert once.counted_once and "one_row" in once.model_dump_json()
    # Sent back for some other reason, it is shown what it wrote.
    sent = []
    for failed in (spec, once):
        with pytest.raises(Sent) as raised:
            to_spec("How many?", TOLD, Client(), "m", D(2031, 7, 1), failed=(failed, "x"))
        sent.append(str(raised.value))
    assert sent[0] == sent[1] and "one_row" not in sent[1]


def test_the_id_of_a_rule_left_out_is_no_word_near_a_defined_one():
    from core.knowledge.model import DefinitionCondition, DefinitionStructure, TermKnowledge
    from core.query.defined_concepts import with_definitions

    late = TermKnowledge(
        term="once",
        meaning="filed once",
        structure=DefinitionStructure(
            table=SHEETS,
            conditions=[DefinitionCondition(table=SHEETS, column="state", op="=", value="D")],
        ),
        source="person",
        added_by="a",
        added_at=datetime(2031, 6, 1, tzinfo=UTC),
    )
    view = known().model_copy(update={"terms": [late]})
    spec = asked(count(), excluded_terms=[rule().id])
    day = D(2031, 7, 1)
    assert with_definitions(view, spec, "How many were read in twice?", day).refused is None
    near = asked(count(), excluded_terms=["read once"])
    refused = with_definitions(view, near, "How many were not?", day).refused
    assert refused is not None and refused.code == "defined.unknown"


CLAUSES = {
    "en": ("Two sheets of one number are one answer; the later one is ignored.", "the later one"),
    "ko": (
        "번호가 같은 설문지 두 장은 한 번의 응답이다. 나중 것은 무시한다.",
        "나중 것은 무시한다",
    ),
    "ja": (
        "同じ番号の調査票が二枚あれば一回の回答とみなす。後のものは無視する。",
        "後のものは無視する",
    ),
}
OTHERS = {
    "en": "Sheets of the closed desks are not counted.",
    "ko": "닫은 창구의 설문지는 세지 않는다.",
    "ja": "閉じた窓口の調査票は数えない。",
}


@pytest.mark.parametrize("language", list(CLAUSES))
def test_what_code_holds_is_no_rule_its_writer_leaves_unheld(language: str):
    quote, which = CLAUSES[language]
    told = rule()
    told.repeats.quote, told.repeats.which = quote, which
    view = known(told)
    other = OTHERS[language]
    for listed, left in (
        ([quote], []),
        ([which], []),
        ([quote[:-1], "", other], [other]),
        ([other], [other]),
        ([f"{quote} {other}"], [f"{quote} {other}"]),
    ):
        spec = asked(count(), rules_unheld=listed)
        assert held_by_code(view, spec).rules_unheld == left, listed
        assert held_by_code(SURVEY, spec) is spec
    spec = asked(count())
    assert held_by_code(view, spec) is spec


def test_an_answer_says_what_was_counted_once_and_by_which_document():
    once = with_once(TOLD, asked(count()))
    [told] = once_notes(TOLD, once.spec)
    assert told.code == "document.rows_once"
    assert told.params == {"table": "Sheets", "document": "book.md", "each": "Form number"}
    [out] = once_notes(MARKED, with_once(MARKED, asked(count())).spec)
    assert out.code == "document.copies_out"
    assert out.params == {"table": "Sheets", "document": "book.md"}
    assert once_notes(TOLD, asked(count())) == once_notes(SURVEY, once.spec) == []
    [every] = aside_notes(TOLD, [rule()])
    assert every.code == "document.rows_every" and every.params == out.params


def test_a_spec_kept_from_before_is_as_it_was_where_its_rule_is_not_given():
    """A document taken out of the project: what was counted by it is not counted anew."""
    once = with_once(TOLD, asked(count())).spec
    assert with_once(SURVEY, once) == Once(once)
    other = known(COPIES)
    assert with_once(other, once) == Once(once)
    assert without_once(other, once) == asked(count())


def test_a_spec_its_own_plan_refuses_is_left_as_it_is():
    gone = asked(Measure(metric="svy.gone", label="gone"))
    assert with_once(TOLD, gone).placed == ()
    with pytest.raises(PlanRefusal):
        compile_plan(TOLD, with_once(TOLD, gone).spec, today_is=D(2031, 7, 1))
