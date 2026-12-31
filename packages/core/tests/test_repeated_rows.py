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
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TermKnowledge
from core.knowledge.rows_alike import RowsAlike, read_alike
from core.query import repeated_rows
from core.query.document_repeats import Repeats
from core.query.held import HeldDefinition, held_in
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.held import placed as definitions_placed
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
    Between,
    ColumnRef,
    Condition,
    ConditionTree,
    DatePoint,
    Derived,
    Dimension,
    During,
    Expression,
    Funnel,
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
    RecordSource,
    RowsHaving,
    RowsIn,
    Sort,
    Step,
    Top,
    TopPerGroup,
    Window,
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
            QUERIES,
            ident("query_id"),
            ident("sheet_id"),
            column("minutes", "bigint", "measure"),
            column("asked_on", "date", "time"),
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
CLEAN_QUERIES = [(n, of, 10 * n, D(2031, 5, 3 + n)) for n, of in ((1, 1), (2, 6), (3, 4), (4, 6))]
DESK_ROWS = [("d1", "north"), ("d2", "south")]


def rows(again: bool) -> dict[str, list[tuple]]:
    """The survey, its sheets with the marks on them read in again or not. A query about a sheet
    is made once, of whichever of them it was made of."""
    sheets, marks, queries = [*CLEAN_SHEETS], [*CLEAN_MARKS], [*CLEAN_QUERIES]
    for new, old in AGAIN.items() if again else ():
        sheets.append((new, *OF[old][1:]))
        marks += [(new * 10 + m, new, q, s) for m, of, q, s in CLEAN_MARKS if of == old]
    if again:
        queries = [(q, 7 if of == 6 else of, *said) for q, of, *said in queries]
    return {DESKS: DESK_ROWS, SHEETS: sheets, MARKS: marks, QUERIES: queries}


ONCE, AGAIN_ROWS = rows(False), rows(True)
SAME = OneRow(table=SHEETS, each=["form_ref"])
DATA = read_alike(SURVEY, SHEETS, ["form_ref"], Asks(AGAIN_ROWS, SURVEY), 10**6)
[OWN] = [h for h in DATA.hung if h.how == "own"]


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
MANY_SHEETS = LabelBranch(when=ConditionTree(figure=OVER_THREE), label="many")
SIZED = Measure(labels=Labels(branches=[MANY_SHEETS]), label="size")
OVER_ONE = MeasureCompare(measure=0, op=">", value=1)


# The newest sheet of each desk: one of each desk, read in again or not.
NEWEST = ConditionTree(one_row=OneRow(table=SHEETS, each=["desk_id"], by="day"))


# The first desk of each area; a mark of five or more; two queries or more.
NEAREST = ConditionTree(one_row=OneRow(table=DESKS, each=["area"], by="desk_id", earliest=True))
HIGH, TOP = (Condition(table=MARKS, column="score", op=">=", value=n) for n in ("5", "7"))
MADE = RowsHaving.model_validate({"aggregation": "count", "op": ">=", "value": 2})


def with_many(having: RowsHaving | None, **more: Any) -> RowsIn:
    return RowsIn(table=SHEETS, having=having, within="ever", **more)


def told(having: RowsHaving | None, **more: Any) -> ConditionTree:
    """A condition on what a thing's sheets are, as a definition has it."""
    return ConditionTree(thing_rows=with_many(having, **more))


OF_MANY = Labels(branches=[LabelBranch(when=told(MANY), label="busy")], otherwise="calm")
# How many numbers there are, how many sheets by the key of each, and those of number a.
NUMBERS = total(SHEETS, "form_ref", "count_distinct")
IDS = total(SHEETS, "sheet_id", "count_distinct")
OF_A = held("form_ref", "a")
NEWEST_OF_EACH = ConditionTree(one_row=OneRow(table=SHEETS, each=["form_ref"], by="day"))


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
        # The figure of the lines before that of the sheets, and a name for its size.
        asked(SCORES, count()),
        asked(SCORES, dimensions=[by(SHEETS, "form_ref")]),
        asked(count(MARKS), dimensions=[by(SHEETS, "form_ref")]),
        asked(count(), SIZED, dimensions=[by(SHEETS, "desk_id")]),
        # The rows themselves, a list of them.
        asked(
            dimensions=[by(MARKS, "mark_id"), by(MARKS, "score")],
            records_from=RecordSource(table=MARKS),
        ),
        asked(
            dimensions=[by(SHEETS, name) for name in ("sheet_id", "form_ref", "pages")],
            records_from=RecordSource(table=SHEETS),
        ),
        asked(dimensions=[by(SHEETS, name) for name in ("sheet_id", "form_ref", "pages")]),
        # Lines of no sheet are no sheet's twice.
        asked(count(), count(MARKS), filters=[held("sheet_id", "", MARKS, "is not null")]),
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
        # The same as a condition: alone, beside another, turned round, of a class, of a figure.
        asked(AREAS, filters=[told(MANY)]),
        asked(AREAS, filters=[ConditionTree(any_of=[told(MANY), held("area", "north", DESKS)])]),
        asked(AREAS, filters=[ConditionTree(none_of=[told(MANY)])]),
        asked(AREAS, dimensions=[Dimension(table=DESKS, label="class", labels=OF_MANY)]),
        asked(count(filters=[told(MANY, subject=DESKS)]), count(QUERIES)),
        # Each of two sheets has the marks of the other: whether it has any, and how many.
        asked(count(), rows_in=[RowsIn(table=MARKS, filters=[HIGH], within="ever")]),
        asked(PAGES, rows_in=[RowsIn(table=MARKS, filters=[TOP], present=False, within="ever")]),
        # One row kept of each thing of another table is none of these rows' to say.
        asked(count(), filters=[NEAREST]),
        # Beside a figure of rows of their own that reads the sheets it leaves out by their key.
        asked(count(), count(QUERIES, filters=[held("sheet_id", "3", op="!=")])),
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
        asked(AREAS, filters=[ConditionTree(any_of=[told(None), held("area", "north", DESKS)])]),
        # The different values the rows hold are the same with each once.
        asked(dimensions=[by(SHEETS, "form_ref")]),
        asked(dimensions=[by(SHEETS, "pages"), by(DESKS, "area")]),
        asked(dimensions=[by(SHEETS, "desk_id")], filters=[held("state", "D")]),
        asked(
            dimensions=[by(QUERIES, "query_id"), by(QUERIES, "minutes")],
            records_from=RecordSource(table=QUERIES),
        ),
        # Rows that no sheet read in again has any of, told by the sheet or not.
        asked(count(QUERIES), filters=[held("sheet_id", ["1", "4"], QUERIES, "in")]),
        # What a row named by its own key holds, read in again or not.
        asked(count(), PAGES, filters=[held("sheet_id", "6")]),
        asked(PAGES, filters=[ConditionTree(all_of=[held("sheet_id", "6")])]),
        asked(count(filters=[held("sheet_id", "6")])),
        asked(SCORES, filters=[held("sheet_id", "6", MARKS)]),
        asked(SCORES, filters=[held("sheet_id", "6")]),
        asked(
            dimensions=[by(SHEETS, "sheet_id"), by(SHEETS, "pages")],
            filters=[held("sheet_id", "6")],
        ),
        # What keeps one row of each thing by itself, as a definition of a document's may.
        asked(count(), filters=[NEWEST]),
        asked(count(), PAGES, filters=[ConditionTree(all_of=[NEWEST, held("state", "D")])]),
        asked(count(filters=[NEWEST])),
        asked(
            AREAS,
            rows_in=[with_many(MANY.model_copy(update={"value": 1}), kept=[NEWEST])],
        ),
    ],
)
def test_what_counts_none_of_those_rows_is_as_it_was(spec: QuerySpec):
    assert with_once(TOLD, spec) == Once(spec)
    assert answered(spec, AGAIN_ROWS) == answered(spec, ONCE)


def with_what_it_names(joined: bool) -> KnowledgeSnapshot:
    """The survey, its sheets with a column of the sheet each was read in again as."""
    tables = [
        t.model_copy(update={"columns": [*t.columns, ident("read_as")]}) if t.id == SHEETS else t
        for t in SURVEY.tables
    ]
    own = [join(SHEETS, SHEETS, ("read_as", "sheet_id"))] if joined else []
    return SURVEY.model_copy(update={"tables": tables, "joins": [*SURVEY.joins, *own]})


@pytest.mark.parametrize(
    "spec",
    [
        asked(count(), PAGES),
        asked(count(), dimensions=[by(DESKS, "area")], filters=[held("state", "D")]),
        asked(count(), filters=[Condition(table=SHEETS, column="read_as", op="is null", value="")]),
        asked(SCORES),
        asked(count(QUERIES)),
        asked(AREAS, rows_in=[with_many(MANY)]),
    ],
)
@pytest.mark.parametrize(
    "said", [rule(), rule(None, row=None, left_out=held("state", "X"))], ids=["alike", "says so"]
)
def test_a_table_joined_with_itself_is_counted_once_as_it_was(said: Upheld, spec: QuerySpec):
    """What is placed, what is told of it and the SQL are the same with the join and without."""
    apart, joined = (known(said, view=with_what_it_names(own)) for own in (False, True))
    once = with_once(joined, spec)
    assert once == with_once(apart, spec)
    assert once_notes(joined, once.spec) == once_notes(apart, once.spec)
    assert compile_plan(joined, once.spec).sql == compile_plan(apart, once.spec).sql


def test_a_rule_touches_a_spec_only_where_it_is_given():
    spec = asked(count())
    assert with_once(SURVEY, spec) == Once(spec)
    refused = QuerySpec(answerable=False, measures=[count()])
    assert with_once(TOLD, refused) == Once(refused)


# ---- what is not certain --------------------------------------------------------------------


def measured(again: dict[str, list[tuple]], view: KnowledgeSnapshot = SURVEY) -> RowsAlike:
    return read_alike(view, SHEETS, ["form_ref"], Asks(again, view), 10**6)


# Queries made of one copy and of the other: whether they are one query again nothing says.
SPREAD = AGAIN_ROWS | {QUERIES: [(q, 8 if q == 4 else of, *r) for q, of, *r in AGAIN_ROWS[QUERIES]]}
OF_SHEETS = During(
    column=ColumnRef(table=SHEETS, column="day"), table=SHEETS, start="day", end="day"
)
OF_ONE = RowsIn(table=QUERIES, within="ever")
ASKED_ON = ColumnRef(table=QUERIES, column="asked_on")
DAY = ColumnRef(table=SHEETS, column="day")
SINCE_ASKED = Window(column=DAY, anchor=ASKED_ON, anchor_pick="earliest", end_days=9)
PASSED = Measure(
    table=SHEETS,
    aggregation="avg",
    between=Between(
        start=DatePoint(table=SHEETS, column="day"),
        end=DatePoint(table=QUERIES, column="asked_on", pick="earliest"),
    ),
    label="days to a query",
)
WHILE_ASKED = During(column=DAY, table=QUERIES, start="asked_on", end="asked_on")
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
        (asked(SHARE, count(QUERIES)), "one side"),
        # Of a thing whose first row they leave out, the others would be lost with it.
        *(
            (asked(figure, filters=[told]), "their own key")
            for figure, told in (
                (count(), held("sheet_id", ["6", "7"], op="in")),
                (count(), held("sheet_id", "6", op="!=")),
                (count(), held("sheet_id", "6", op=">")),
                (count(), ConditionTree(any_of=[held("sheet_id", "7"), held("state", "X")])),
                (count(), ConditionTree(none_of=[held("sheet_id", "6")])),
                (
                    count(),
                    ConditionTree(
                        any_of=[held("sheet_id", "6", op="!="), held("pages", "", op="is null")]
                    ),
                ),
                (SCORES, held("sheet_id", ["6", "7"], MARKS, "in")),
                (SCORES, held("sheet_id", "6", MARKS, "!=")),
            )
        ),
        (asked(count(filters=[held("sheet_id", "6", op=">")]), count(QUERIES)), "their own key"),
        (
            asked(dimensions=[by(SHEETS, "sheet_id")], filters=[held("sheet_id", "6", op=">")]),
            "their own key",
        ),
        (
            asked(AREAS, rows_in=[with_many(MANY, filters=[held("sheet_id", "6", op=">")])]),
            "their own key",
        ),
        (asked(count(), filters=[ConditionTree(none_of=[NEWEST])]), "picked in another way"),
        (asked(dimensions=[by(SHEETS, "sheet_id"), by(DESKS, "area")]), "and of others"),
        (asked(dimensions=[by(SHEETS, "form_ref"), by(MARKS, "mark_id")]), "and of others"),
        # A query is made of one of two sheets, and the one counted here may be the other.
        *(
            (spec, "but one of two")
            for spec in (
                asked(count(), rows_in=[RowsIn(table=QUERIES, within="ever")]),
                asked(count(), rows_in=[RowsIn(table=QUERIES, present=False, within="ever")]),
                asked(count(rows_in=[RowsIn(table=QUERIES, having=MADE, within="ever")])),
                asked(SCORES, rows_in=[RowsIn(table=QUERIES, subject=SHEETS, within="ever")]),
                asked(count(MARKS), rows_in=[RowsIn(table=QUERIES, subject=MARKS, within="ever")]),
                asked(count(), dimensions=[Dimension(table=SHEETS, label="q", rows_in=OF_ONE)]),
                asked(count(window=SINCE_ASKED)),
                asked(PASSED),
                asked(count(), during=WHILE_ASKED),
            )
        ),
    ],
)
def test_what_is_not_certain_to_be_counted_right_is_handed_on(spec: QuerySpec, why: str):
    with pytest.raises(Unheld, match=why) as raised:
        with_once(TOLD, spec)
    assert raised.value.rule.id == rule().id


def test_a_copy_named_by_its_key_is_shown_beside_what_is_counted_once():
    """What sheet 7 holds, the second of its number, and how many sheets there are."""
    spec = asked(count(filters=[held("sheet_id", "7")]), count())
    once = with_once(TOLD, spec).spec
    assert not once.filters and [len(m.filters) for m in once.measures] == [1, 1]
    assert answered(once, AGAIN_ROWS) == [(1, 6)]


def test_where_it_is_placed_every_figure_reads_it():
    """In the question's own conditions where nothing else is counted, a label or a figure of
    another figure being none; with several rules or figures, in each one's."""
    share = Measure(derive=Derived(op="share", of=0), label="share")
    for spec in (asked(count(), SIZED), asked(count(), share), asked(count(MARKS), count())):
        once = with_once(TOLD, spec).spec
        assert len(once.filters) == 1 and not any(m.filters for m in once.measures)
    once = with_once(TOLD, asked(count(), count(QUERIES))).spec
    assert not once.filters and [len(m.filters) for m in once.measures] == [1, 0]


def test_rows_no_sheet_read_in_again_has_any_of_are_counted_as_they_are():
    of_one = AGAIN_ROWS | {QUERIES: [r for r in CLEAN_QUERIES if r[1] == 4]}
    data = measured(of_one)
    assert [h.how for h in data.hung if h.table == QUERIES] == ["none"]
    spec = asked(count(QUERIES))
    assert with_once(known(rule(data)), spec) == Once(spec)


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
        assert differs_in(told, once.placed, sql) == (read and (differing, read))
        # Alike in all they say, no column of them is another's to choose.
        assert differs_in(told, [rule(), COPIES], sql) is None
        assert differs_in(told, [COPIES, differing], sql) == (read and (differing, read))


def test_a_figure_of_a_column_each_row_has_its_own_value_of_is_told_too():
    """The moment each sheet was read in, no two at once: measured, it is said of no copy."""
    view = seen(unique_sets=[["sheet_id"], ["pages"], ["day", "desk_id"]])
    for figure, read in ((count(), None), (PAGES, "pages"), (total(SHEETS, "day", "max"), None)):
        once = with_once(known(view=view), asked(figure))
        sql = compile_plan(view, once.spec, today_is=D(2031, 7, 1)).sql
        assert differs_in(view, once.placed, sql) == (read and (rule(), read))


# ---- another way to the same row --------------------------------------------------------------

PACKS = "svy.packs"
[_SHEETS_] = [t for t in SURVEY.tables if t.id == SHEETS]
# The pack each mark was carried in is another way from it to a sheet, that of the pack's label.
CARRIED = snapshot(
    [
        *(t for t in SURVEY.tables if t.id not in (MARKS, NOTES)),
        keyed(PACKS, ident("pack_id"), ident("sheet_id")),
        keyed(
            MARKS,
            ident("mark_id"),
            ident("sheet_id"),
            ident("pack_id"),
            column("score", "bigint", "measure"),
        ),
    ],
    [
        join(SHEETS, DESKS, ("desk_id", "desk_id")),
        join(MARKS, PACKS, ("pack_id", "pack_id")),
        join(PACKS, SHEETS, ("sheet_id", "sheet_id")),
        join(MARKS, SHEETS, ("sheet_id", "sheet_id")),
        join(QUERIES, SHEETS, ("sheet_id", "sheet_id")),
    ],
    [],
)


def test_rows_entered_two_ways_are_one_where_the_words_name_their_amount_too():
    """A sheet typed in at the desk and read in by the scanner has another number each time and
    another state: of one desk, day and number of pages, as the document says, they are one."""
    typed = [(1, "a", "d1", D(2031, 5, 1), "D", 4), (2, "b", "d1", D(2031, 5, 2), "D", 6)]
    read_in = [(11, "a-s", "d1", D(2031, 5, 1), "X", 4), (12, "b-s", "d1", D(2031, 5, 2), "X", 6)]
    alone = [(20, "c", "d2", D(2031, 5, 1), "X", 4)]
    both = {**ONCE, SHEETS: [*typed, *read_in, *alone], MARKS: [], QUERIES: []}
    once = {**both, SHEETS: [*typed, *alone]}
    each = ["desk_id", "day", "pages"]
    data = read_alike(SURVEY, SHEETS, each, Asks(both, SURVEY), 10**6)
    assert (data.same, data.apart) == (0, {"form_ref": 2, "state": 2})
    of_each = rule(data, row=OneRow(table=SHEETS, each=each))
    assert carried_out(known(of_each)) == [of_each]
    for spec in (asked(count()), asked(PAGES), asked(PAGES, dimensions=[by(SHEETS, "desk_id")])):
        kept = with_once(known(of_each), spec)
        assert kept.placed == (of_each,)
        assert answered(kept.spec, both) == answered(spec, once) != answered(spec, both)
    # A figure by the state, in which the two differ, is not answered so: which holds is not said.
    by_state = with_once(known(of_each), asked(count(), dimensions=[by(SHEETS, "state")]))
    made = compile_plan(SURVEY, by_state.spec)
    assert differs_in(known(of_each), [of_each], made.sql) == (of_each, "state")
    # Said to be alike in no amount, or in one by its reader alone, they are not one.
    unsized = OneRow(table=SHEETS, each=["desk_id", "day"])
    parted = read_alike(SURVEY, SHEETS, unsized.each, Asks(both, SURVEY), 10**6)
    assert carried_out(known(rule(parted, row=unsized))) == []
    assert (
        carried_out(
            known(
                of_each.model_copy(
                    update={"repeats": of_each.repeats.model_copy(update={"told": False})}
                )
            )
        )
        == []
    )


def test_the_condition_goes_by_the_relation_the_rows_were_written_again_by():
    """The packs of the marks of a and of c, each labelled with one of the sheets of theirs."""
    pack = {1: 1, 2: 1, 6: 2, 7: 2, 8: 2}

    def packed(data: dict[str, list[tuple]]) -> dict[str, list[tuple]]:
        marks = [(m, of, pack.get(of), score) for m, of, _, score in data[MARKS]]
        return data | {MARKS: marks, PACKS: [(1, 2), (2, 6)]}

    twice, once_only = packed(AGAIN_ROWS), packed(ONCE)
    data = read_alike(CARRIED, SHEETS, ["form_ref"], Asks(twice, CARRIED), 10**6)
    assert {h.table: h.how for h in data.hung} == {QUERIES: "own", MARKS: "along", PACKS: "own"}
    told = known(rule(data), view=CARRIED)
    for spec in (asked(SCORES), asked(SCORES, count(QUERIES)), asked(count(MARKS), SCORES)):
        once = with_once(told, spec)
        # Of no row or by no relation but that one, whichever of them stands first.
        [tree] = once.spec.filters or once.spec.measures[0].filters
        one, none = tree.any_of
        assert one.one_row.via == none.via == [f"{MARKS}->{SHEETS}"]
        out = differ(CARRIED, once.spec, twice)
        assert out.kind == "match", (out.kind, out.detail, out.refusal, out.undefined)
        want = differ(CARRIED, spec, once_only)
        assert out.actual == want.actual
    # A mark tied to its sheet by a pack that only one of two sheets has may be that one's alone.
    with pytest.raises(Unheld, match="but one of two"):
        with_once(told, asked(count(), rows_in=[RowsIn(table=MARKS, within="ever")]))


def test_rows_whose_tie_to_those_written_twice_is_not_known_are_handed_on():
    """Two relations to the sheet, one of which was found to be of each copy; and one that was
    not measured."""
    other = join(MARKS, SHEETS, ("question", "sheet_id")).model_copy(update={"id": "other"})
    again = SURVEY.model_copy(update={"joins": [*SURVEY.joins, other]})
    both = DATA.model_copy(update={"hung": [*DATA.hung, OWN.model_copy(update={"join": "other"})]})
    assert {h.how for h in both.hung if h.table == MARKS or h.join == "other"} == {"along", "own"}
    unknown = DATA.model_copy(update={"hung": [h for h in DATA.hung if h.table != QUERIES]})
    for view, data, of in ((again, both, MARKS), (SURVEY, unknown, QUERIES)):
        with pytest.raises(Unheld, match="tied"):
            with_once(known(rule(data), view=view), asked(count(of)))


def test_what_a_desk_has_is_told_of_it_by_whichever_of_its_sheets():
    of_desks = RowsIn(table=QUERIES, subject=DESKS, having=MADE, within="ever")
    first = Window(column=DAY, anchor=ASKED_ON, anchor_pick="earliest", per=DESKS, end_days=9)
    for spec in (asked(count(), rows_in=[of_desks]), asked(count(window=first))):
        assert with_once(TOLD, spec).placed == (rule(),)
    # The date of the sheet itself, or of the one it joins to, is no row's among others.
    plain = Window(column=DAY, anchor=ColumnRef(table=DESKS, column="day"), end_days=9)
    assert with_once(TOLD, asked(count(window=plain))).placed == (rule(),)
    # Where no row written twice has any there, there is none to be another's.
    data = measured(AGAIN_ROWS | {QUERIES: [r for r in CLEAN_QUERIES if r[1] == 4]})
    spec = asked(count(), rows_in=[OF_ONE])
    assert with_once(known(rule(data)), spec).placed == (rule(data),)
    # Each row that says itself that it repeats is left out with all that is its.
    assert with_once(MARKED, spec).placed == (COPIES,)
    # Where no sheet is counted, nothing is left out that one of two alone has.
    for kept in (of_desks, OF_ONE):
        spec = asked(AREAS, rows_in=[kept])
        assert with_once(TOLD, spec) == Once(spec)


def test_what_names_a_row_of_another_table_names_none_of_these():
    """A desk told by a column of the name the sheets' key has."""
    named = join(SHEETS, "svy.trays", ("desk_id", "sheet_id"))
    view = SURVEY.model_copy(update={"joins": [*SURVEY.joins, named]})
    spec = asked(count(), filters=[held("desk_id", "d1", op="!=")])
    assert with_once(known(view=view), spec).placed == (rule(),)


def test_the_sheets_and_what_was_written_again_with_them_are_counted_by_one_condition():
    """The sheet's own, whichever of the figures stands first."""
    for figures in ((count(), SCORES), (SCORES, count())):
        [tree] = with_once(TOLD, asked(*figures)).spec.filters
        assert tree.any_of[0].one_row.via == tree.any_of[1].via == []


def test_rows_of_rows_that_name_themselves_are_looked_through_once():
    """A note on a note: whether its mark was read in again is asked of each table once."""
    view = SURVEY.model_copy(
        update={"joins": [*SURVEY.joins, join(QUERIES, QUERIES, ("query_id", "query_id"))]}
    )
    spec = asked(count(QUERIES))
    assert with_once(known(view=view), spec) == Once(spec)


def defined(**parts: Any) -> KnowledgeSnapshot:
    """The survey with a busy desk defined, as a document's words were read."""
    busy = HeldDefinition.model_validate(
        {"id": "doc:aaaaaaaa", "term": "busy", "words": "busy", "whole": True, "kind": "condition"}
        | {"table": DESKS, **parts}
    )
    term = TermKnowledge(
        term="busy",
        meaning="a desk of four sheets or more",
        source="document:other",
        added_by="a",
        added_at=datetime(2031, 6, 1, tzinfo=UTC),
        held=busy.model_dump(mode="json"),
    )
    return SURVEY.model_copy(update={"terms": [term]})


def test_what_a_definition_keeps_things_by_is_of_each_row_once():
    """A desk is busy by four sheets: only the second has as many as that, and with those read in
    again both do."""
    view = defined(rows_in=[with_many(MANY).model_dump(mode="json")])
    told = known(view=view)
    written = asked(AREAS, filters=[ConditionTree(definition="doc:aaaaaaaa")])
    # A reference no code has placed yet holds no place for the rule's condition.
    with pytest.raises(Unheld, match="come to"):
        with_once(told, written)
    placed = definitions_placed(written, held_in(view), snapshot=view).spec
    once = with_once(told, placed)
    assert once.placed == (rule(),) and [len(r.kept) for r in once.spec.rows_in] == [1]
    assert answered(placed, AGAIN_ROWS) == [(2,)]
    assert answered(once.spec, AGAIN_ROWS) == answered(placed, ONCE) == [(0,)]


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
        # The number, wherever it is named; how many there are, by the key each has its own of.
        asked(count(filters=[OF_A])),
        asked(count(), filters=[held("form_ref", ["a"], op="in")]),
        asked(count(), filters=[ConditionTree(all_of=[OF_A])]),
        asked(IDS, filters=[OF_A]),
        asked(IDS, dimensions=[by(SHEETS, "form_ref")]),
        asked(count(), count(QUERIES), dimensions=[by(SHEETS, "form_ref")]),
        # The numbers with two or more, and those without; which they are, and how many of each.
        asked(NUMBERS, rows_in=[with_many(MADE)]),
        asked(NUMBERS, rows_in=[with_many(MADE, subject=SHEETS, present=False)]),
        asked(NUMBERS.model_copy(update={"rows_in": [with_many(MADE)]})),
        asked(dimensions=[by(SHEETS, "form_ref")], rows_in=[with_many(MADE)]),
        asked(count(), dimensions=[by(SHEETS, "form_ref")], rows_in=[with_many(MADE)]),
        asked(
            Measure(table="over", aggregation="max", column="m0", label="most of one desk"),
            over=InnerQuery(
                measures=[NUMBERS],
                dimensions=[by(SHEETS, "desk_id")],
                rows_in=[with_many(MADE, subject=SHEETS)],
            ),
        ),
        # The pages of the newest of each, which the question itself takes.
        asked(
            PAGES,
            filters=[NEWEST_OF_EACH],
            dimensions=[by(SHEETS, "form_ref")],
            rows_in=[with_many(MADE)],
        ),
        # The desks with two of one number, and the sheets of those.
        asked(AREAS, rows_in=[with_many(MADE, filters=[OF_A])]),
        asked(AREAS, filters=[told(MADE, filters=[OF_A])]),
        asked(dimensions=[by(SHEETS, "sheet_id")], rows_in=[with_many(MADE, filters=[OF_A])]),
    ],
)
def test_a_question_about_the_rows_themselves_counts_every_one(spec: QuerySpec):
    once = with_once(TOLD, spec)
    assert once == Once(spec, (), (rule(),))
    assert [n.code for n in aside_notes(TOLD, once.aside)] == ["document.rows_every"]
    assert answered(spec, AGAIN_ROWS)


FORMS, CALLS = "svy.forms", "svy.calls"


def of_forms(*rules: Upheld) -> KnowledgeSnapshot:
    """The survey with a table of the numbers, and one whose column of that name is of no number."""
    forms = keyed(FORMS, column("ref", "string", "identifier"), role="dimension")
    calls = keyed(CALLS, ident("call_id"), column("form_ref", "string", "identifier"))
    named = [join(SHEETS, FORMS, ("form_ref", "ref")), join(CALLS, DESKS, ("form_ref", "desk_id"))]
    more = {"tables": [*SURVEY.tables, forms, calls], "joins": [*SURVEY.joins, *named]}
    return known(*rules, view=SURVEY.model_copy(update=more))


OF_FORMS = AGAIN_ROWS | {
    FORMS: [(name,) for name in "abcd"],
    CALLS: [(1, "d1"), (2, "d1"), (3, "d2")],
}
# As a definition is computed: of figures of the rows.
MADE_OF = {"aggregation": "made", "op": ">=", "value": 2, "figures": [{"aggregation": "count"}]}
AFTER_THE_FIRST = {"op": "-", "left": {"measure": 0}, "right": {"number": 1}}
AGAIN_ONCE = MADE_OF | {"value": 1, "formula": AFTER_THE_FIRST}
IDS_MADE = {"aggregation": "count_distinct", "column": "sheet_id", "op": ">=", "value": 2}


def test_how_many_rows_a_number_has_is_asked_of_every_one():
    """The forms with two sheets or more, where the numbers are of a table of their own."""
    view, form = of_forms(), {"subject": FORMS}
    twice = Dimension(table=FORMS, label="twice", rows_in=with_many(MADE))
    for spec, said in (
        (asked(count(FORMS), rows_in=[with_many(MADE)]), [(2,)]),
        (asked(count(FORMS), rows_in=[with_many(MADE, **form)]), [(2,)]),
        (asked(count(FORMS), rows_in=[with_many(MADE, present=False)]), [(2,)]),
        (asked(count(FORMS), rows_in=[with_many(RowsHaving.model_validate(MADE_OF))]), [(2,)]),
        (asked(count(FORMS), rows_in=[with_many(RowsHaving.model_validate(AGAIN_ONCE))]), [(2,)]),
        (asked(count(FORMS), rows_in=[with_many(RowsHaving.model_validate(IDS_MADE))]), [(2,)]),
        (asked(count(FORMS), filters=[told(MADE)]), [(2,)]),
        (asked(count(FORMS), dimensions=[twice]), [("없음", 2), ("있음", 2)]),
        (asked(count(), rows_in=[with_many(MADE, **form)]), [(5,)]),
    ):
        assert with_once(view, spec) == Once(spec, (), (rule(),))
        assert sorted(differ(view, spec, OF_FORMS).actual or []) == said


def test_what_such_a_question_asks_of_the_rows_is_still_of_each_once():
    view, form = of_forms(), {"subject": FORMS}
    long = {"aggregation": "sum", "column": "pages", "op": ">=", "value": 20}
    of_two = held("form_ref", ["a", "c"], op="in")
    for spec, said, once_said in (
        # What the sheets of a number written twice come to.
        (asked(count(), PAGES, rows_in=[with_many(MADE, **form)]), [(5, 38)], [(2, 14)]),
        # The pages of a number are those of its one sheet: of c's three none has twenty.
        (
            asked(count(FORMS), rows_in=[with_many(RowsHaving.model_validate(long))]),
            [(1,)],
            [(0,)],
        ),
        # A desk has its sheets by the desk, of whatever number each is, or of one of several.
        (asked(count(), rows_in=[with_many(MANY, subject=DESKS)]), [(9,)], [(0,)]),
        (asked(AREAS, rows_in=[with_many(MANY, filters=[of_two])]), [(0,)], [(0,)]),
        # The desks with four or more, of those with two of number a.
        (
            asked(AREAS, rows_in=[with_many(MANY), with_many(MADE, filters=[OF_A])]),
            [(1,)],
            [(0,)],
        ),
        # The sheets of the desks that have one of number a.
        (asked(count(), rows_in=[with_many(None, filters=[OF_A], subject=DESKS)]), [(4,)], [(3,)]),
        # The sheets of the desks with two calls, whatever the column is called there.
        (
            asked(
                count(), rows_in=[RowsIn(table=CALLS, having=MADE, subject=DESKS, within="ever")]
            ),
            [(4,)],
            [(3,)],
        ),
    ):
        once = with_once(view, spec)
        assert once.placed == (rule(),) and not once.aside
        assert differ(view, spec, OF_FORMS).actual == said
        assert differ(view, once.spec, OF_FORMS).actual == once_said
    by_number = {"dimensions": [by(SHEETS, "form_ref")]}
    marks = [("a", 1, 2), ("b", 1, 1), ("c", 1, 1), ("d", 1, 0), (None, 2, 3)]
    for spec, once_said in (
        (asked(PAGES, rows_in=[with_many(MADE)], **by_number), [("a", 4), ("c", 10)]),
        # The marks on a sheet were written again with it.
        (asked(count(), count(MARKS), **by_number), marks),
        # Of every number but a; the sheet of a that is counted.
        (asked(count(), filters=[held("form_ref", ["a"], op="not in")]), [(5,)]),
        (asked(total(SHEETS, "sheet_id", "max"), filters=[OF_A]), [(1,)]),
    ):
        once = with_once(TOLD, spec)
        assert once.placed == (rule(),) and not once.aside
        assert answered(once.spec, AGAIN_ROWS) == once_said


def test_rows_alike_in_two_columns_are_one_number_s_where_both_are_told():
    both = rule(row=OneRow(table=SHEETS, each=["form_ref", "desk_id"]))
    view = of_forms(both)
    # Those of a number are of its one desk where one is named.
    a_desk_s = with_many(MADE, filters=[held("desk_id", "d1")])
    assert with_once(view, asked(count(FORMS), rows_in=[with_many(MADE)])).placed == (both,)
    assert with_once(view, asked(count(FORMS), rows_in=[a_desk_s])).aside == (both,)
    # What is added up by both is of each once.
    pages = rule(row=OneRow(table=SHEETS, each=["form_ref", "pages"]))
    each = asked(PAGES, dimensions=[by(SHEETS, "form_ref"), by(SHEETS, "pages")])
    assert with_once(known(pages), each).placed == (pages,)


def test_what_another_table_calls_so_is_no_number_of_a_sheet():
    desks = keyed(
        DESKS,
        ident("desk_id", "string"),
        column("area", "string", "code"),
        column("form_ref", "string", "code"),
        role="dimension",
    )
    view = known(view=SURVEY.model_copy(update={"tables": [desks, *SURVEY.tables[1:]]}))
    of_a_desk = asked(count(), filters=[held("form_ref", "a", DESKS)])
    assert with_once(view, of_a_desk).placed == (rule(),)


def test_a_plan_that_does_not_say_whose_the_rows_are_is_handed_on(monkeypatch):
    monkeypatch.setattr(repeated_rows, "_read_elsewhere", lambda _: [])
    with pytest.raises(Unheld, match="whose rows"):
        with_once(TOLD, asked(NUMBERS, rows_in=[with_many(MADE)]))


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

BLANK, BLANK_DESK = held("state", "X"), held("area", "blank", DESKS)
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
        asked(AREAS, filters=[told(None)]),
        asked(AREAS, filters=[ConditionTree(none_of=[told(MANY)])]),
        asked(dimensions=[by(SHEETS, "sheet_id"), by(SHEETS, "pages")]),
        # Each figure is of the others by its own condition, whatever the whole question lets in.
        asked(
            count(filters=[held("state", "D")]),
            Measure(derive=Derived(op="share", of=0), label="share"),
            filters=[held("state", ["D", "X"], op="in")],
            dimensions=[by(SHEETS, "desk_id")],
        ),
        asked(
            count(filters=[held("state", "D")]),
            SIZED,
            filters=[held("state", ["D", "X"], op="in")],
            dimensions=[by(SHEETS, "desk_id")],
        ),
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
        asked(count(), count(filters=[BLANK])),
        asked(count(), dimensions=[by(SHEETS, "state")]),
        asked(count(), filters=[held("state", ["D", "X"], op="in")]),
        asked(dimensions=[by(SHEETS, "sheet_id"), by(SHEETS, "pages")], filters=[BLANK]),
        asked(count(), excluded_terms=[COPIES.id]),
        # What has any, and what has none.
        asked(AREAS, rows_in=[with_many(None, filters=[BLANK])]),
        asked(AREAS, rows_in=[with_many(None, filters=[BLANK], present=False)]),
        asked(AREAS, filters=[ConditionTree(any_of=[told(MANY, filters=[BLANK]), BLANK_DESK])]),
        asked(AREAS, rows_in=[with_many(None, kept=[ConditionTree(all_of=[BLANK])])]),
    ],
)
def test_a_question_about_the_rows_that_repeat_counts_them(spec: QuerySpec):
    assert with_once(MARKED, spec) == Once(spec, (), (COPIES,))


def test_rows_told_by_a_list_of_codes_are_of_no_question_that_says_nothing_of_them():
    """What such a list holds is not computed here."""
    of_codes = Condition(table=SHEETS, column="state", op="in", code_set="gone")
    listed = rule(None, row=None, left_out=of_codes, statements=["s7"])
    assert with_once(known(listed), asked(count())).placed == (listed,)


def test_what_a_row_left_out_holds_is_shown_where_it_is_named():
    """Sheet 3 says itself that it is blank: how many pages it has is asked of it all the same."""
    spec = asked(PAGES, filters=[held("sheet_id", "3")])
    assert with_once(MARKED, spec) == Once(spec) and answered(spec, ONCE) == [(6,)]
    # A table no row of which is told by one column has no such name for one.
    for keys in ([], ["sheet_id", "desk_id"]):
        keyless = known(COPIES, view=seen(key_columns=keys, key_verified=False))
        assert with_once(keyless, spec).placed == (COPIES,)
    with pytest.raises(Unheld, match="and of others"):
        with_once(MARKED, asked(dimensions=[by(SHEETS, "pages"), by(DESKS, "area")]))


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
        "no key": known(view=seen(key_columns=[])),
        "a key of two columns": known(view=seen(key_columns=["desk_id", "sheet_id"])),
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
    from core.knowledge.model import DefinitionCondition, DefinitionStructure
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
    "en": ("Two sheets of one number are one answer", "The later one is ignored."),
    "ko": ("번호가 같은 설문지 두 장은 한 번의 응답이다", "나중 것은 무시한다."),
    "ja": ("同じ番号の調査票が二枚あれば一回の回答とみなす", "後のものは無視する。"),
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
        # A part of it, both of it, and it with what it was called by.
        ([quote[: len(quote) // 2]], []),
        ([f"{quote}. {which}"], []),
        ([f"4.2 {quote}. {which}"], []),
        ([f"{quote}.", "", other], [other]),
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
