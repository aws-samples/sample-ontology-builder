"""The rows a document says are in no figure are left out by code wherever a question counts them
(core.query.uncounted_rows): what is answered of a survey some of whose sheets are blank or were
tried is what is answered of the same survey without them, by the compiled SQL on DuckDB and by the
interpreter; and a question of those sheets themselves is answered as its writer wrote it. A
made-up survey."""

import json
from datetime import UTC, date, datetime
from typing import Any

import pytest
from oracle.engine import _ran, differ
from test_query_semantics import column, join, snapshot
from test_repeated_rows import ALONE, by, count, ident, keyed, total
from test_repeated_rows import rule as repeated
from test_rows_alike import Asks

from core.documents.evidence import GivenRule
from core.knowledge.json_columns import JsonField, with_field_columns
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TermKnowledge,
)
from core.knowledge.rows_alike import read_alike
from core.query.document_uncounted import Counted, RowsOut, Uncounted
from core.query.engines import Authored
from core.query.held import HeldDefinition, held_in
from core.query.intent import IntentError
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.held import placed as definitions_placed
from core.query.repeated_rows import with_once, without_once
from core.query.spec import (
    Between,
    Case,
    CaseBranch,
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
    Mapped,
    MappedNumber,
    Measure,
    NumbersCompared,
    OneRow,
    Period,
    QuerySpec,
    RowsFigure,
    RowsHaving,
    RowsIn,
    Step,
    Window,
)
from core.query.uncounted_rows import (
    Behind,
    Kept,
    LeftOut,
    Unheld,
    _Read,
    as_written,
    aside_notes,
    asked_back,
    asking,
    behind,
    heard,
    held_by_code,
    left_out_notes,
    settled,
    shown,
    with_left_out,
    without_left_out,
)

DESKS, SHEETS, MARKS = "svy.desks", "svy.sheets", "svy.marks"
QUERIES, PAIRS = "svy.queries", "svy.pairs"
D = date


def metric(name: str, of: str, below: str | None = None, day: str | None = None, **more: Any):
    return MetricKnowledge(
        id=f"svy.{name}",
        name=name,
        label=name,
        table=of,
        aggregation=more.pop("aggregation", "count"),
        target_column=more.pop("target_column", None),
        time_column=day,
        divide_by=below,
        filters=more.pop("filters", []),
    )


SHEET_COLUMNS = [
    ident("sheet_id"),
    column("form_ref", "string", "identifier", label="Form number"),
    ident("desk_id", "string"),
    column("day", "date", "time"),
    column("state", "string", "code", values=["D", "P", "X", "T"], label="State"),
    column("voided_on", "date", "time"),
    column("kind", "string", "code", values=["A", "B"]),
    column("remark", "string", "attribute"),
    column("pages", "bigint", "measure"),
]
DESK_COLUMNS = [ident("desk_id", "string"), column("area", "string", "code")]
FIRST = join(PAIRS, SHEETS, ("first_id", "sheet_id"))
SECOND = join(PAIRS, SHEETS, ("second_id", "sheet_id"))
FIRST.id, SECOND.id = "first", "second"


def survey(*sheet_columns: Any, joins: Any = (), **more: Any) -> KnowledgeSnapshot:
    return snapshot(
        [
            keyed(DESKS, *DESK_COLUMNS, role="dimension"),
            keyed(SHEETS, *(sheet_columns or SHEET_COLUMNS), label="Sheets", **more),
            keyed(
                MARKS,
                ident("mark_id"),
                ident("sheet_id"),
                ident("question"),
                column("score", "bigint", "measure"),
            ),
            keyed(
                QUERIES,
                ident("query_id"),
                ident("sheet_id"),
                column("minutes", "bigint", "measure"),
                column("asked_on", "date", "time"),
            ),
            keyed(PAIRS, ident("pair_id"), ident("first_id"), ident("second_id")),
        ],
        [
            join(SHEETS, DESKS, ("desk_id", "desk_id")),
            join(MARKS, SHEETS, ("sheet_id", "sheet_id")),
            join(QUERIES, SHEETS, ("sheet_id", "sheet_id")),
            FIRST,
            SECOND,
            *joins,
        ],
        [
            metric("all", SHEETS, day="day"),
            metric("pages", SHEETS, day="day", aggregation="sum", target_column="pages"),
            metric(
                "done",
                SHEETS,
                below="svy.all",
                day="day",
                filters=[{"column": "state", "op": "=", "value": "D"}],
            ),
            metric("voided", SHEETS, day="voided_on"),
            metric("asks", QUERIES),
            metric("sheets_per_ask", SHEETS, below="svy.asks"),
            metric("asks_per_sheet", QUERIES, below="svy.all"),
        ],
    )


SURVEY = survey()
# Sheets 4, 5 and 6 are blank or tried; desk d3 has none but such a one.
SHEET_ROWS = [
    (1, "a", "d1", D(2031, 5, 1), "D", None, "A", None, 4),
    (2, "b", "d1", D(2031, 5, 2), "D", None, "B", "late", 6),
    (3, "c", "d2", D(2031, 5, 3), "P", None, "A", None, 2),
    (4, "d", "d1", D(2031, 5, 4), "X", D(2031, 5, 20), "A", None, 9),
    (5, "e", "d2", D(2031, 5, 5), "T", D(2031, 5, 21), "B", "tried", 3),
    (6, "f", "d3", D(2031, 6, 1), "X", D(2031, 6, 3), "A", None, 7),
    (7, "g", "d2", D(2031, 6, 2), "D", None, "B", None, 1),
]
MARK_ROWS = [
    (1, 1, 1, 5),
    (2, 1, 2, 3),
    (3, 3, 1, 2),
    (4, 4, 1, 9),
    (5, 4, 2, 8),
    (6, 7, 1, 1),
    (7, None, 1, 4),
    (8, 6, 1, 7),
]
QUERY_ROWS = [(1, 1, 10, D(2031, 5, 2)), (2, 4, 20, D(2031, 5, 5)), (3, 3, 30, D(2031, 5, 6))]
PAIR_ROWS = [(1, 1, 2), (2, 1, 4), (3, 4, 3), (4, 2, 7)]
DESK_ROWS = [("d1", "north"), ("d2", "south"), ("d3", "east")]
GONE = {4, 5, 6}


def rows(clean: bool, sheets: list[tuple] = SHEET_ROWS) -> dict[str, list[tuple]]:
    """The survey, its blank and tried sheets there or not, with the marks and the pairs of them."""

    def left(of: int | None) -> bool:
        return clean and of in GONE

    return {
        DESKS: DESK_ROWS,
        SHEETS: [r for r in sheets if not left(r[0])],
        MARKS: [r for r in MARK_ROWS if not left(r[1])],
        QUERIES: QUERY_ROWS,
        PAIRS: [r for r in PAIR_ROWS if not left(r[1])],
    }


ALL, CLEAN = rows(False), rows(True)


def said(name: str, op: Any = "=", value: Any = "", via: tuple[str, ...] = ()) -> Condition:
    return Condition(table=SHEETS, column=name, op=op, value=value, via=list(via))


OUT = said("state", "in", ["X", "T"])
QUOTE = "Blank and trial sheets are in none of our figures."


def left_out(
    out: Any = OUT,
    tables: dict[str, list[str]] | None = None,
    only: tuple[str, ...] = ("voided_on",),
    statement: str = "s1",
    data: dict[str, int] | None = None,
    **more: Any,
) -> LeftOut:
    counted = {SHEETS: [], MARKS: [], PAIRS: ["first"]} if tables is None else tables
    rule = Uncounted(
        statement=statement,
        quote=more.pop("quote", QUOTE),
        out=out,
        by=more.pop("by", ["Answers", "Pages"]),
        tables=[Counted(table=t, via=via) for t, via in counted.items()],
        data=RowsOut.model_validate({"rows": 7, "out": 3, "only": [*only], **(data or {})}),
    )
    return LeftOut(document_id="book", document="book.md", rule=rule)


RULE = left_out()


def known(
    *rules: LeftOut, view: KnowledgeSnapshot = SURVEY, repeats: Any = ()
) -> KnowledgeSnapshot:
    """The survey as a question is read on it, with what its documents say."""
    read = view.model_copy()
    given = GivenRule({"document": "book.md", "kind": "rule", "says": QUOTE})
    given.uncounted, given.repeats = list(rules or (RULE,)), list(repeats)
    read._document_rules = [GivenRule({"document": "x.md", "kind": "rule", "says": "."}), given]
    return read


TOLD = known()
NOTHING = Behind()


def asked(*measures: Measure, **more: Any) -> QuerySpec:
    return QuerySpec(answerable=True, measures=list(measures), **more)


def answered(
    spec: QuerySpec, data: dict[str, list[tuple]], view: KnowledgeSnapshot = SURVEY
) -> list[tuple]:
    out = differ(view, spec, data)
    alone = out.undefined in ALONE
    assert alone or out.kind == "match", (out.kind, out.detail, out.refusal, out.undefined)
    assert out.actual is not None
    return sorted(out.actual, key=repr)


ON = ColumnRef(table=SHEETS, column="day")
NO_ANSWER = QuerySpec(answerable=False, reason="no such figure")
MAY = Period(start=D(2031, 5, 1), end=D(2031, 5, 31), column=ON)
EVERY = Period(start=D(2031, 5, 1), end=D(2031, 6, 30), column=ON)
PAGES, SCORES = total(SHEETS, "pages"), total(MARKS, "score")
ALL_SHEETS = Measure(metric="svy.all", label="all")
DONE_SHARE = Measure(metric="svy.done", label="done")
PER_ASK = Measure(metric="svy.sheets_per_ask", label="sheets of an ask")
DESKS_COUNT = Measure(table=DESKS, aggregation="count", label="desks")
HAS_ANY = RowsIn(table=SHEETS, within="ever")
MARKED = RowsIn(table=MARKS, within="ever")
AT_LEAST_EIGHT = RowsHaving.model_validate(
    {"aggregation": "sum", "column": "score", "op": ">=", "value": 8}
)
[TO_SHEET] = [j.id for j in SURVEY.joins if (j.child_table, j.parent_table) == (MARKS, SHEETS)]
BY_ITS_SHEET = RowsHaving(
    aggregation="made",
    figures=[RowsFigure(aggregation="count")],
    op=">=",
    value=1,
    by=ColumnRef(table=SHEETS, column="sheet_id", via=[TO_SHEET]),
)
MARKED_SHARE = Measure(derive=Derived(op="ratio", of=0, other=1), label="share")
MANY = RowsHaving.model_validate({"aggregation": "count", "op": ">=", "value": 3})
NOT_X = ConditionTree(none_of=[OUT])
AN_AREAS_FIRST = ConditionTree(one_row=OneRow(table=DESKS, each=["area"], by="desk_id"))
[TO_DESK] = [j.id for j in SURVEY.joins if (j.child_table, j.parent_table) == (SHEETS, DESKS)]
NORTH = Condition(table=DESKS, column="area", op="=", value="north", via=[TO_DESK])


@pytest.mark.parametrize(
    "spec",
    [
        asked(count()),
        asked(count(), PAGES, total(SHEETS, "pages", "avg"), total(SHEETS, "pages", "max")),
        asked(count(), dimensions=[by(SHEETS, "desk_id")]),
        asked(count(), PAGES, dimensions=[by(DESKS, "area")]),
        asked(count(), dimensions=[by(SHEETS, "day", time_grain="month")], period=EVERY),
        asked(count(), period=MAY),
        asked(ALL_SHEETS, period=EVERY),
        asked(Measure(metric="svy.pages", label="pages"), dimensions=[by(SHEETS, "kind")]),
        asked(DONE_SHARE),
        asked(DONE_SHARE, dimensions=[by(DESKS, "area")]),
        asked(PER_ASK),
        asked(count(filters=[said("kind", "=", "A")])),
        asked(count(), filters=[said("kind", "=", "A")]),
        asked(count(filters=[said("kind", "=", "A")]), count(), dimensions=[by(SHEETS, "desk_id")]),
        asked(count(filters=[said("state", "=", "D")]), count(), dimensions=[by(DESKS, "area")]),
        asked(count(), filters=[AN_AREAS_FIRST]),
        asked(count(), filters=[ConditionTree(any_of=[said("state", "=", "D"), NORTH])]),
        # The rows of another table that its calculations count without those of a blank sheet.
        asked(SCORES),
        asked(count(MARKS), dimensions=[by(MARKS, "question")]),
        asked(SCORES, dimensions=[by(SHEETS, "desk_id")]),
        asked(count(), SCORES),
        asked(count(), SCORES, dimensions=[by(SHEETS, "desk_id")]),
        # What each desk's come to, and then the average of those.
        asked(
            Measure(table="over", column="m0", aggregation="avg", label="average"),
            over=InnerQuery(measures=[count()], dimensions=[by(SHEETS, "desk_id")]),
        ),
        # The desks with any, and those with none.
        asked(DESKS_COUNT, rows_in=[HAS_ANY]),
        asked(DESKS_COUNT, rows_in=[HAS_ANY.model_copy(update={"present": False})]),
        asked(DESKS_COUNT, rows_in=[HAS_ANY.model_copy(update={"having": MANY})]),
        asked(DESKS_COUNT, dimensions=[Dimension(table=DESKS, label="any", rows_in=HAS_ANY)]),
        # The sheets with marks and those with none, of all or beside all: their own marks.
        asked(count(), rows_in=[MARKED]),
        asked(count(), rows_in=[MARKED.model_copy(update={"present": False})]),
        asked(count(), rows_in=[MARKED.model_copy(update={"subject": SHEETS})]),
        asked(count(), rows_in=[MARKED.model_copy(update={"having": AT_LEAST_EIGHT})]),
        asked(count(rows_in=[MARKED]), count(), MARKED_SHARE),
        asked(count(rows_in=[MARKED]), SCORES),
        asked(count(rows_in=[MARKED]), count(), dimensions=[by(DESKS, "area")]),
        asked(count(), dimensions=[Dimension(table=SHEETS, label="marked", rows_in=MARKED)]),
        asked(
            Measure(table="over", column="m0", aggregation="sum", label="marked"),
            over=InnerQuery(
                measures=[count()], dimensions=[by(SHEETS, "desk_id")], rows_in=[MARKED]
            ),
        ),
        # Not told of the state, though it is read by another column of the row.
        asked(
            count(),
            dimensions=[
                Dimension(
                    table=SHEETS,
                    label="long",
                    labels=Labels(
                        branches=[LabelBranch(when=said("pages", ">", "5"), label="long")]
                    ),
                )
            ],
        ),
        asked(count(), filters=[said("pages", "<", "5")]),
        asked(
            count(),
            Measure(derive=Derived(op="share", of=0), label="share"),
            dimensions=[by(SHEETS, "desk_id")],
        ),
    ],
)
def test_what_counts_the_sheets_counts_none_that_are_blank_or_tried(spec: QuerySpec):
    kept = with_left_out(TOLD, spec)
    assert (kept.placed, kept.now, kept.aside) == ((RULE,), (RULE,), ())
    assert kept.spec.counted_once == [RULE.id]
    assert RULE.id.startswith("once_out_") and not RULE.id[9:].isdigit()
    assert answered(kept.spec, ALL) == answered(spec, CLEAN)
    assert answered(spec, ALL) != answered(spec, CLEAN)
    # Written and read again, it is what it was.
    assert QuerySpec.model_validate_json(kept.spec.model_dump_json()) == kept.spec


def verdict(
    spec: QuerySpec,
    rule: LeftOut = RULE,
    view: KnowledgeSnapshot = SURVEY,
    before: Behind = NOTHING,
) -> str:
    return _Read(known(rule, view=view), spec).verdict(rule, before)


X, P = said("state", "=", "X"), said("state", "=", "P")
DONE = said("state", "=", "D")
OF_PAGES = Expression(column=ColumnRef(table=SHEETS, column="pages"))
LONG = ConditionTree(compared=NumbersCompared(expression=OF_PAGES, op=">", value=5))


def either(*of: Condition | ConditionTree) -> ConditionTree:
    return ConditionTree(any_of=list(of))


def having(aggregation: str, column: str | None = None, **more: Any) -> RowsIn:
    """The desks by what their sheets come to."""
    limit = {"aggregation": aggregation, "column": column, "op": ">=", "value": 1, **more}
    return HAS_ANY.model_copy(update={"having": RowsHaving.model_validate(limit)})


def read(aggregation: str = "avg", **more: Any) -> QuerySpec:
    return asked(Measure(table=SHEETS, aggregation=aggregation, label="read", **more))


def funnel(*steps: Step, time: str = "day") -> QuerySpec:
    of = Funnel(table=SHEETS, subject="desk_id", time=time, steps=list(steps))
    return QuerySpec(answerable=True, funnel=of)


READ_ON = DatePoint(table=SHEETS, column="day")
VOIDED_ON = DatePoint(table=SHEETS, column="voided_on")


@pytest.mark.parametrize(
    "spec",
    [
        # Conditions of those rows alone, or that name what only they hold.
        asked(count(), filters=[X]),
        asked(count(filters=[X]), count()),
        asked(count(), filters=[said("state", "in", ["D", "X"])]),
        asked(count(), filters=[said("state", "not in", ["D", "P"])]),
        asked(count(), filters=[ConditionTree(none_of=[said("state", "in", ["D", "P"])])]),
        asked(count(), filters=[either(X, LONG)]),
        asked(count(), filters=[said("state", "like", "%X%")]),
        asked(count(), filters=[either(said("state", "like", "%X%"), DONE)]),
        asked(count(), filters=[ConditionTree(none_of=[said("state", "not in", ["D", "X"])])]),
        asked(count(MARKS), filters=[X]),
        asked(DESKS_COUNT, rows_in=[HAS_ANY.model_copy(update={"filters": [X]})]),
        # A list of them by what each has elsewhere, or of what has them.
        QuerySpec(
            answerable=True,
            dimensions=[by(SHEETS, "form_ref")],
            filters=[X],
            rows_in=[RowsIn(table=MARKS, within="ever", having=MANY)],
        ),
        QuerySpec(
            answerable=True,
            dimensions=[by(DESKS, "desk_id")],
            rows_in=[HAS_ANY.model_copy(update={"filters": [X]}), having("count")],
        ),
        # Broken down by what tells them, or read by its different values.
        asked(count(), dimensions=[by(SHEETS, "state")]),
        asked(total(SHEETS, "state", "count_distinct")),
        asked(DESKS_COUNT, rows_in=[having("count_distinct", "state")]),
        asked(Measure(table=SHEETS, aggregation="list", column="state", label="states")),
        asked(
            count(),
            dimensions=[
                Dimension(
                    table=SHEETS,
                    label="blank",
                    labels=Labels(
                        branches=[
                            LabelBranch(when=X, label="blank"),
                            LabelBranch(when=P, label="pending"),
                        ]
                    ),
                )
            ],
        ),
        asked(
            Measure(
                table=SHEETS,
                aggregation="avg",
                label="share",
                expression=Expression(
                    case=Case(
                        branches=[CaseBranch(when=X, then=Expression(number=1))],
                        otherwise=Expression(number=0),
                    )
                ),
            )
        ),
        asked(
            Measure(
                table=SHEETS,
                aggregation="sum",
                label="points",
                expression=Expression(
                    mapped=Mapped(
                        table=SHEETS, column="state", numbers=[MappedNumber(value="D", number=1)]
                    )
                ),
            )
        ),
        # Of the day they were voided, which no other has.
        asked(count(), filters=[said("voided_on", ">=", "2031-05-01")]),
        asked(count(), dimensions=[by(SHEETS, "voided_on", time_grain="month")]),
        asked(
            count(),
            period=Period(
                start=D(2031, 5, 1),
                end=D(2031, 5, 31),
                column=ColumnRef(table=SHEETS, column="voided_on"),
            ),
        ),
        asked(
            Measure(metric="svy.voided", label="voided"),
            period=EVERY.model_copy(update={"column": None}),
        ),
        asked(
            count(),
            windows=[
                Window(
                    column=ColumnRef(table=SHEETS, column="day"),
                    anchor=ColumnRef(table=SHEETS, column="voided_on"),
                    start_days=0,
                    end_days=9,
                )
            ],
        ),
        read(between=Between(start=READ_ON, end=VOIDED_ON)),
        read(gap=Gap(by="voided_on", per="desk_id")),
        read("last", column="form_ref", by="voided_on"),
        asked(
            count(QUERIES),
            during=During(
                column=ColumnRef(table=QUERIES, column="asked_on"),
                table=SHEETS,
                start="day",
                end="voided_on",
            ),
        ),
        funnel(
            Step(label="a"), Step(label="b", filters=[said("kind", "=", "B")]), time="voided_on"
        ),
        funnel(Step(label="read"), Step(label="voided", table=SHEETS, time="voided_on")),
        QuerySpec(
            answerable=True,
            funnel=Funnel(
                table=QUERIES,
                subject="sheet_id",
                time="asked_on",
                steps=[Step(label="asked"), Step(label="voided", table=SHEETS, time="voided_on")],
            ),
        ),
        asked(DESKS_COUNT, rows_in=[RowsIn(table=SHEETS, date="voided_on", of=ON)]),
        # Of what each desk has of them, told by a figure's own conditions with those of its rows.
        asked(
            DESKS_COUNT,
            rows_in=[having("made", figures=[RowsFigure(aggregation="count", filters=[X])])],
        ),
        *(
            asked(
                DESKS_COUNT,
                rows_in=[
                    having(
                        "made",
                        figures=[
                            RowsFigure(aggregation="count", filters=[said("state", "!=", "P")])
                        ],
                    ).model_copy(update=of_those)
                ],
            )
            for of_those in (
                {"filters": [said("state", "!=", "D")]},
                {"kept": [ConditionTree(none_of=[said("state", "=", "D")])]},
            )
        ),
    ],
)
def test_a_question_of_those_rows_themselves_is_as_its_writer_wrote_it(spec: QuerySpec):
    assert verdict(spec) == "asked"
    assert with_left_out(TOLD, spec) == (spec, (), (), ())


def by_a_condition(its: RowsIn) -> list[QuerySpec]:
    """The desks told by what their sheets are, as a definition has it: a condition of the question,
    beside another, turned round, of one figure and of a class."""
    one = ConditionTree(thing_rows=its)
    in_north = NORTH.model_copy(update={"via": []})
    of_a_class = Labels(branches=[LabelBranch(when=one, label="told")], otherwise="rest")
    return [
        asked(DESKS_COUNT, filters=[one]),
        asked(DESKS_COUNT, filters=[either(one, in_north)]),
        asked(DESKS_COUNT, filters=[ConditionTree(none_of=[one])]),
        asked(DESKS_COUNT.model_copy(update={"filters": [one]})),
        asked(DESKS_COUNT, dimensions=[Dimension(table=DESKS, label="class", labels=of_a_class)]),
    ]


@pytest.mark.parametrize("place", range(5))
@pytest.mark.parametrize("its", [HAS_ANY, HAS_ANY.model_copy(update={"having": MANY})])
def test_a_condition_on_what_a_thing_has_counts_none_of_them(its: RowsIn, place: int):
    spec = by_a_condition(its)[place]
    kept = with_left_out(TOLD, spec)
    assert (kept.placed, kept.now, kept.aside) == ((RULE,), (RULE,), ())
    assert answered(kept.spec, ALL) == answered(spec, CLEAN) != answered(spec, ALL)
    assert without_left_out(TOLD, kept.spec) == spec


@pytest.mark.parametrize("place", range(5))
@pytest.mark.parametrize(
    "its",
    [
        HAS_ANY.model_copy(update={"filters": [X]}),
        # Told by a figure's own condition, with those of its rows or without.
        having("made", figures=[RowsFigure(aggregation="count", filters=[X])]),
        having(
            "made", figures=[RowsFigure(aggregation="count", filters=[said("state", "!=", "P")])]
        ).model_copy(update={"filters": [said("state", "!=", "D")]}),
        # By the different values that tell them, or by the day they were voided.
        having("count_distinct", "state"),
        RowsIn(table=SHEETS, date="voided_on", of=ON),
    ],
)
def test_a_condition_on_what_a_thing_has_of_them_is_as_its_writer_wrote_it(its: RowsIn, place: int):
    spec = by_a_condition(its)[place]
    assert verdict(spec) == "asked"
    assert with_left_out(TOLD, spec) == (spec, (), (), ())


def test_a_metric_of_the_different_values_that_tell_them_is_of_those_rows():
    variety = metric("variety", SHEETS, aggregation="count_distinct", target_column="state")
    view = SURVEY.model_copy(update={"metrics": [*SURVEY.metrics, variety]})
    of_a_state = Measure(metric="svy.pages", divide_by="svy.variety", label="pages of a state")
    for m in (Measure(metric="svy.variety", label="variety"), of_a_state):
        assert verdict(asked(m), view=view) == "asked"


def test_what_is_not_computed_of_a_condition_is_as_its_writer_wrote_it():
    """Which codes a set holds is its own table's to say, day by day; and what is said of two sheets
    at once is said of neither alone."""

    def of_a_set(name: str) -> Condition:
        return Condition(table=SHEETS, column=name, op="in", code_set="finished")

    assert verdict(asked(count(), filters=[of_a_set("state")])) == "asked"
    neither = said("state", "not in", ["D", "P"])
    assert verdict(asked(count(), filters=[either(neither, of_a_set("kind"))])) == "asked"
    done = [said("state", "=", "D", (way,)) for way in ("first", "second")]
    assert verdict(asked(count(PAIRS), filters=[either(*done)])) == "asked"
    assert verdict(asked(count(PAIRS, filters=[either(*done)]))) == "asked"
    assert verdict(asked(count(PAIRS), filters=done)) == "out"
    of_them = Labels(branches=[LabelBranch(when=either(*done), label="done")])
    named = Dimension(table=PAIRS, label="done", labels=of_them)
    assert verdict(asked(count(PAIRS), dimensions=[named])) == "asked"


KINDS = survey(
    *SHEET_COLUMNS[:4], column("state", "string", "code", values=["done", "late", "voided"])
)
SOME_EMPTY = survey(
    *SHEET_COLUMNS[:4],
    column("state", "string", "code", values=["D", "P", "X", "T"], empty_share=0.1),
)
TRIED = left_out(said("remark", "=", "tried"), only=())
# Told by a value the state is not known to hold, by one of two columns, by no value at all.
NEW = left_out(said("state", "in", ["X", "R"]))
NO_PAGE = said("pages", "=", "0")
OR_EMPTY = left_out(either(X, ConditionTree(all_of=[P, NO_PAGE])), only=())
STATELESS = left_out(said("state", "is null"), only=())
VOIDED = left_out(said("state", "like", "%void%"), only=())


@pytest.mark.parametrize(
    ("filters", "rule", "view", "is_of_them"),
    [
        # What leaves others out names none, nor does what lets those in by another column.
        ([ConditionTree(none_of=[P])], RULE, SURVEY, False),
        ([either(DONE, LONG)], RULE, SURVEY, False),
        (
            [either(said("state", "in", ["D", "P"]), LONG), said("state", "!=", "P")],
            RULE,
            SURVEY,
            False,
        ),
        (
            [
                either(
                    ConditionTree(
                        all_of=[said("kind", "=", "A"), said("state", "not in", ["D", "P"])]
                    ),
                    said("kind", "=", "B"),
                )
            ],
            RULE,
            SURVEY,
            False,
        ),
        # A value that others hold too, of a column with no list of its values, one not known.
        ([P], OR_EMPTY, SURVEY, False),
        ([X], OR_EMPTY, SURVEY, True),
        ([said("remark", "in", ["tried", "late"])], TRIED, SURVEY, True),
        ([said("state", "=", "R")], NEW, SURVEY, True),
        ([either(said("state", "like", "%ed"), said("state", "=", "done"))], VOIDED, KINDS, True),
        # Of no value where some hold none, which "not done" lets in.
        ([said("state", "!=", "D")], STATELESS, SOME_EMPTY, False),
        ([said("state", "is null")], STATELESS, SOME_EMPTY, True),
    ],
)
def test_a_condition_is_of_those_rows_by_what_it_lets_in(
    filters: list[Any], rule: LeftOut, view: KnowledgeSnapshot, is_of_them: bool
):
    expected = "asked" if is_of_them else "open"
    assert verdict(asked(count(), filters=filters), rule, view) == expected


def test_what_is_said_of_two_rows_is_said_of_neither_together():
    """A pair whose first is not done and whose second is not pending is of no sheet that is
    neither."""
    apart = [said("state", "!=", "D", ("first",)), said("state", "!=", "P", ("second",))]
    assert verdict(asked(count(PAIRS), filters=apart)) == "open"
    of_one = [said("state", "!=", v, ("first",)) for v in "DP"]
    assert verdict(asked(count(PAIRS), filters=of_one)) == "asked"


PAGELESS = left_out(NO_PAGE, only=())
NO_OTHER_HAS_PAGES = left_out(only=("pages",))


@pytest.mark.parametrize(
    "spec",
    [
        asked(PAGES),
        asked(Measure(metric="svy.pages", label="pages")),
        read("sum", expression=OF_PAGES),
        asked(DESKS_COUNT, rows_in=[having("sum", "pages")]),
        asked(count(), dimensions=[Dimension(table=SHEETS, column="pages", bins=[3], label="n")]),
    ],
)
def test_a_number_made_of_the_column_that_tells_them_is_of_every_row(spec: QuerySpec):
    """Pages added up are not asked of the sheets of no page, but where no other has any."""
    assert verdict(spec, PAGELESS) == "open"
    assert verdict(spec, NO_OTHER_HAS_PAGES) == "asked"


def test_by_each_value_of_the_column_that_tells_them_it_is_of_those_rows():
    assert verdict(asked(count(), dimensions=[by(SHEETS, "pages")]), PAGELESS) == "asked"
    # A name given by other columns is read for no value of this one.
    long = Labels(branches=[LabelBranch(when=LONG, label="long")])
    named = Dimension(table=SHEETS, column="state", label="long", labels=long)
    assert verdict(asked(count(), dimensions=[named])) == "open"


@pytest.mark.parametrize(
    ("out", "is_of_them"),
    [
        (said("day", "is null"), False),
        (said("day", "=", ""), False),
        (ConditionTree(none_of=[said("day", "is not null")]), False),
        (ConditionTree(none_of=[said("day", "!=", "")]), False),
        (either(said("day", "is null"), said("day", "<", "2031-01-01")), True),
        (ConditionTree(none_of=[said("day", "is null")]), True),
    ],
)
def test_by_a_day_those_told_by_none_do_not_have_it_is_of_the_rest(out: Any, is_of_them: bool):
    by_month = asked(count(), dimensions=[by(SHEETS, "day", time_grain="month")])
    expected = "asked" if is_of_them else "open"
    assert verdict(by_month, left_out(out, only=())) == expected


def test_the_day_a_metric_is_told_by_is_read_only_by_a_period_of_its_own():
    voided = Measure(metric="svy.voided", label="voided")
    assert verdict(asked(voided)) == "open"
    assert verdict(asked(voided, period=EVERY)) == "open"


@pytest.mark.parametrize(
    "spec",
    [
        asked(count(), filters=[said("state", "=", "D")]),
        asked(count(filters=[said("state", "in", ["D", "P"])])),
        asked(count(), filters=[said("state", "not in", ["X", "T"])]),
        asked(count(), filters=[ConditionTree(none_of=[X, said("state", "=", "T")])]),
        asked(count(MARKS), filters=[said("state", "=", "D")]),
        asked(count(), dimensions=[by(SHEETS, "desk_id")], filters=[said("state", "=", "D")]),
        # The marks of the sheets counted are of none it leaves out.
        asked(count(), filters=[said("state", "=", "D")], rows_in=[MARKED]),
        asked(count(rows_in=[MARKED]), count(), MARKED_SHARE, filters=[said("state", "=", "D")]),
        asked(count(filters=[said("state", "=", "D")], rows_in=[MARKED])),
        asked(
            DESKS_COUNT, rows_in=[HAS_ANY.model_copy(update={"filters": [said("state", "=", "D")]})]
        ),
    ],
)
def test_what_leaves_them_out_itself_is_left_as_it_is(spec: QuerySpec):
    assert verdict(spec) == "out"
    assert with_left_out(TOLD, spec) == (spec, (), (), ())
    assert answered(spec, ALL) == answered(spec, CLEAN)


def every_sheet(name: str, value: str) -> Condition:
    return Condition(table=MARKS, column=name, op="=", value=value)


@pytest.mark.parametrize(
    "spec",
    [
        # What its calculations do not count without them, and lists of rows, each shown as it is.
        asked(count(QUERIES)),
        QuerySpec(answerable=True, dimensions=[by(SHEETS, "form_ref"), by(SHEETS, "day")]),
        QuerySpec(answerable=True, dimensions=[by(DESKS, "area")], rows_in=[HAS_ANY]),
        # A row named by its number, one by one, or by the number of the row it reaches.
        asked(PAGES, filters=[said("sheet_id", "=", "4")]),
        asked(PAGES, filters=[said("sheet_id", "in", ["4", "1"])]),
        asked(count(rows_in=[MARKED]), PAGES, filters=[said("sheet_id", "=", "4")]),
        asked(SCORES, filters=[every_sheet("sheet_id", "4")]),
        asked(SCORES, filters=[said("sheet_id", "=", "4")]),
        asked(count(MARKS), filters=[every_sheet("mark_id", "4")]),
    ],
)
def test_what_counts_none_of_them_or_names_each_by_its_number_is_left_as_it_is(spec: QuerySpec):
    assert verdict(spec) == "untouched"
    assert with_left_out(TOLD, spec) == (spec, (), (), ())


def test_a_sheet_named_by_the_number_of_another_thing_is_counted_without_them():
    # The sheets of desk d3 are its blank one alone: of them there are none.
    spec = asked(count(), filters=[said("desk_id", "=", "d3")])
    assert verdict(spec) == "open"
    kept = with_left_out(TOLD, spec).spec
    assert answered(kept, ALL) == answered(spec, CLEAN) == [(0,)]


def test_a_number_that_no_other_sheet_has_names_one():
    unique = survey(unique_sets=[["form_ref"]])
    spec = asked(PAGES, filters=[said("form_ref", "=", "d")])
    assert verdict(spec, view=unique) == "untouched"
    assert verdict(spec) == "open"
    # Not one that is of one sheet a day, nor a key nobody has seen to be one.
    assert verdict(spec, view=survey(unique_sets=[["form_ref", "day"]])) == "open"
    unseen = SURVEY.model_copy(
        update={
            "tables": [
                t.model_copy(update={"key_verified": False}) if t.id == SHEETS else t
                for t in SURVEY.tables
            ]
        }
    )
    assert verdict(asked(PAGES, filters=[said("sheet_id", "=", "4")]), view=unseen) == "open"


TO_SHEET = next(j.id for j in SURVEY.joins if (j.child_table, j.parent_table) == (MARKS, SHEETS))
LOOSE = join(MARKS, SHEETS, ("question", "pages"))
LOOSE.id = "loose"
# Of all a desk of an area has, and of the marks that reach their sheet by no number of it.
OF_EAST = left_out(
    Condition(table=DESKS, column="area", op="=", value="east"),
    tables={DESKS: [], SHEETS: [], MARKS: []},
    only=(),
)
BY_PAGES = left_out(tables={SHEETS: [], MARKS: ["loose"]})


def of_pairs(name: str, value: str) -> Condition:
    return Condition(table=PAIRS, column=name, op="=", value=value)


def first_of_desk(via: str) -> ConditionTree:
    """The earliest sheet of each desk, of the sheets of one number."""
    among = [said("sheet_id", "=", "4")]
    row = OneRow(table=SHEETS, each=["desk_id"], by="day", via=[via], among=among)
    return ConditionTree(one_row=row)


@pytest.mark.parametrize(
    ("spec", "rule", "is_named"),
    [
        (asked(PAGES, filters=[said("sheet_id", ">", "3")]), RULE, False),
        (asked(PAGES, filters=[said("sheet_id", "!=", "3")]), RULE, False),
        # A pair has two sheets, and is of the rule by its first.
        (asked(count(PAIRS), filters=[said("sheet_id", "=", "4", ("first",))]), RULE, True),
        (asked(count(PAIRS), filters=[said("sheet_id", "=", "4", ("second",))]), RULE, False),
        (asked(count(PAIRS), filters=[of_pairs("first_id", "4")]), RULE, True),
        (asked(count(PAIRS), filters=[of_pairs("second_id", "4")]), RULE, False),
        (asked(count(PAIRS), filters=[first_of_desk("first")]), RULE, True),
        (asked(count(PAIRS), filters=[first_of_desk("second")]), RULE, False),
        # A number of another thing's row names it, whichever row holds that number.
        (asked(SCORES, filters=[said("desk_id", "=", "d1", (TO_SHEET,))]), OF_EAST, True),
        (asked(SCORES, filters=[said("form_ref", "=", "d", (TO_SHEET,))]), OF_EAST, False),
        (asked(SCORES, filters=[every_sheet("question", "1")]), RULE, False),
        # One that several of its rows hold names none.
        (asked(SCORES, filters=[every_sheet("question", "4")]), BY_PAGES, False),
    ],
)
def test_a_row_is_named_by_its_own_number_and_by_no_other(
    spec: QuerySpec, rule: LeftOut, is_named: bool
):
    view = survey(joins=[LOOSE]) if rule is BY_PAGES else SURVEY
    assert verdict(spec, rule, view) == ("untouched" if is_named else "open")


def test_each_figure_is_kept_by_itself_where_others_count_other_rows():
    spec = asked(count(), count(QUERIES))
    kept = with_left_out(TOLD, spec).spec
    assert [len(m.filters) for m in kept.measures] == [1, 0]
    assert not kept.filters
    assert answered(kept, ALL) == answered(spec, CLEAN) != answered(spec, ALL)
    # Broken down, what has none but those rows is there with none of them, for the questions
    # asked of it are its own.
    each = with_left_out(TOLD, asked(count(), count(QUERIES), dimensions=[by(DESKS, "area")]))
    assert answered(each.spec, ALL) == [("east", 0, 0), ("north", 2, 2), ("south", 2, 1)]


def test_a_figure_of_a_row_named_by_its_number_keeps_it_beside_one_of_them_all():
    spec = asked(count(filters=[said("sheet_id", "=", "4")]), count())
    kept = with_left_out(TOLD, spec).spec
    assert not kept.filters and [len(m.filters) for m in kept.measures] == [1, 1]
    assert answered(kept, ALL) == [(1, 4)]


def test_a_list_by_what_each_comes_to_counts_them():
    spec = QuerySpec(
        answerable=True,
        dimensions=[by(DESKS, "desk_id")],
        rows_in=[HAS_ANY.model_copy(update={"having": MANY})],
    )
    kept = with_left_out(TOLD, spec).spec
    assert kept.rows_in[0].kept == [NOT_X] and not kept.filters
    assert answered(kept, ALL) == answered(spec, CLEAN) != answered(spec, ALL)


LATEST = ConditionTree(one_row=OneRow(table=SHEETS, each=["desk_id"], by="day"))
OF_SHEETS = Dimension(table=SHEETS, column="desk_id", label="desk")


def listed(*of: Dimension) -> QuerySpec:
    """How many different rows of these there are."""
    how_many = Measure(table="over", aggregation="count", label="n")
    return asked(how_many, over=InnerQuery(measures=[], dimensions=list(of)))


@pytest.mark.parametrize(
    ("spec", "why"),
    [
        # What a ratio is divided by, counted without what it is a part of.
        (asked(Measure(metric="svy.asks_per_sheet", label="asks of a sheet")), "one side"),
        # What a desk has elsewhere, of marks the sheets are read for.
        (asked(DESKS_COUNT, rows_in=[MARKED]), "elsewhere"),
        # What a sheet has of pairs, which are of two sheets each: of which is not told.
        (asked(count(), rows_in=[RowsIn(table=PAIRS, within="ever")]), "elsewhere"),
        # The sheets' own marks, asked of the questions put about the sheets too.
        (asked(count(), count(QUERIES), rows_in=[MARKED]), "elsewhere"),
        # Marks told whose they are by the sheet they are read with.
        (asked(count(), rows_in=[MARKED.model_copy(update={"having": BY_ITS_SHEET})]), "elsewhere"),
        # The desks those marks are asked of, of the sheets' own.
        (asked(count(), rows_in=[MARKED.model_copy(update={"subject": DESKS})]), "elsewhere"),
        # A date picked among the sheets, the steps they are, the periods they give.
        (
            asked(
                count(QUERIES),
                windows=[
                    Window(
                        column=ColumnRef(table=QUERIES, column="asked_on"),
                        anchor=ColumnRef(table=SHEETS, column="day"),
                        anchor_pick="latest",
                        per="svy.sheets",
                        start_days=0,
                        end_days=3,
                    )
                ],
            ),
            "a date or a period",
        ),
        (
            asked(
                count(QUERIES),
                during=During(
                    column=ColumnRef(table=QUERIES, column="asked_on"),
                    table=SHEETS,
                    start="day",
                    end="day",
                ),
            ),
            "a date or a period",
        ),
        (
            funnel(Step(label="read"), Step(label="late", filters=[said("remark", "=", "late")])),
            "a date or a period",
        ),
        # The one sheet taken of each desk, which may be blank.
        (asked(count(), filters=[LATEST]), "one row taken"),
        # The desks its sheets are of beside the questions asked of them, or the pairs they are in.
        (listed(OF_SHEETS, by(QUERIES, "minutes")), "and of others"),
        (listed(OF_SHEETS, by(PAIRS, "pair_id")), "and of others"),
    ],
)
def test_what_no_condition_can_be_put_at_is_not_answered(spec: QuerySpec, why: str):
    assert verdict(spec) == "open"
    with pytest.raises(Unheld, match=why) as raised:
        with_left_out(TOLD, spec)
    assert (raised.value.rule, raised.value.said) == (RULE, QUOTE)


# The desks of the east are tried ones: they, their sheets and the marks of those are in no figure.
EAST = Condition(table=DESKS, column="area", op="=", value="east")
OF_DESKS = left_out(
    EAST,
    tables={DESKS: [], SHEETS: [TO_DESK], MARKS: [TO_SHEET, TO_DESK]},
    only=(),
    statement="s5",
)


@pytest.mark.parametrize(
    "spec",
    [
        asked(count(), rows_in=[MARKED]),
        asked(count(rows_in=[MARKED]), count(), MARKED_SHARE),
        asked(count(), dimensions=[Dimension(table=SHEETS, label="marked", rows_in=MARKED)]),
    ],
)
def test_the_marks_of_the_sheets_counted_are_of_the_desks_those_are(spec: QuerySpec):
    kept = with_left_out(known(OF_DESKS), spec)
    assert (kept.placed, kept.now) == ((OF_DESKS,), (OF_DESKS,))
    of_the_rest = {**ALL, SHEETS: [r for r in SHEET_ROWS if r[2] != "d3"]}
    assert answered(kept.spec, ALL) == answered(spec, of_the_rest) != answered(spec, ALL)
    # Those its writer left out are left out of their marks too.
    west = NORTH.model_copy(update={"op": "!=", "value": "east"})
    itself = spec.model_copy(update={"filters": [west]})
    assert verdict(itself, OF_DESKS) == "out"
    assert with_left_out(known(OF_DESKS), itself).spec == itself


def test_what_two_tables_hold_of_one_sheet_is_of_that_sheet():
    # The marks of the sheets that a question was put about: a sheet is what both are of.
    of_queries = left_out(tables={SHEETS: [], MARKS: [], QUERIES: []})
    spec = asked(count(MARKS), rows_in=[RowsIn(table=QUERIES, subject=SHEETS, within="ever")])
    kept = with_left_out(known(of_queries), spec)
    assert kept.now == (of_queries,)
    assert answered(kept.spec, ALL) == answered(spec, CLEAN) != answered(spec, ALL)
    # Where the calculations count the marks with those of a blank sheet, they are not left out.
    unread = left_out(tables={SHEETS: [], QUERIES: []})
    with pytest.raises(Unheld, match="elsewhere"):
        with_left_out(known(unread), spec)


def states(spec: QuerySpec, rule: LeftOut, view: KnowledgeSnapshot = SURVEY) -> list[tuple]:
    """What each place of a spec that the rule touches is to it, by where it stands."""
    return [(p.at, state) for p, _, state in _Read(known(rule, view=view), spec).touched(rule)]


def test_rows_elsewhere_are_to_a_rule_what_those_they_are_asked_of_are():
    done, fourth = [said("state", "=", "D")], [said("sheet_id", "=", "4")]
    share = [count(rows_in=[MARKED]), count(), MARKED_SHARE]
    first, second, its = ("measures", 0), ("measures", 1), ("measures", 0, "rows_in", 0)
    for filters, state in ((done, "out"), (fourth, "named"), ([], "open")):
        spec = asked(*share, filters=filters)
        assert states(spec, RULE) == [(first, state), (second, state), (its, state)]
    # Of the figure they are asked of alone: the other here leaves out no blank sheet.
    apart = asked(count(filters=done, rows_in=[MARKED]), count())
    assert states(apart, RULE) == [(first, "out"), (second, "open"), (its, "out")]
    # Each of two of them by itself.
    both = left_out(tables={SHEETS: [], MARKS: [], QUERIES: []})
    queried = RowsIn(table=QUERIES, within="ever")
    spec = asked(count(), filters=done, rows_in=[MARKED, queried])
    assert [state for _, state in states(spec, both)] == ["out"] * 3
    # Of what a ratio is divided by too: its asks are of no table told of here.
    ratio = asked(Measure(metric="svy.sheets_per_ask", label="r"), filters=done, rows_in=[MARKED])
    assert states(ratio, RULE) == [(first, "out"), (("rows_in", 0), "open")]


def test_of_sheets_no_calculation_counts_the_marks_are_told_by_what_is_said_of_them():
    # Both calculations read with the rule count marks: of the sheets it says nothing itself.
    of_marks = left_out(tables={MARKS: []})
    spec = asked(count(), filters=[said("state", "=", "D")], rows_in=[MARKED])
    assert states(spec, of_marks) == [(("rows_in", 0), "out")]
    assert with_left_out(known(of_marks), spec).spec == spec
    assert states(asked(count(), rows_in=[MARKED]), of_marks) == [(("rows_in", 0), "open")]


READ_AT = join(MARKS, DESKS, ("read_at", "desk_id"))


def test_the_marks_of_a_sheet_that_are_told_of_by_another_row_are_not_left_out_with_it():
    """The marks read at a desk of the east are in no figure, whatever desk their sheet is of: a
    question that leaves out the sheets of those desks counts them still."""
    view = SURVEY.model_copy(deep=True)
    view.table(MARKS).columns.append(ident("read_at", "string"))
    view.joins.append(READ_AT)
    read_there = left_out(
        EAST,
        tables={DESKS: [], SHEETS: [TO_DESK], MARKS: [READ_AT.id]},
        only=(),
        statement="s6",
    )
    west = NORTH.model_copy(update={"op": "!=", "value": "east"})
    spec = asked(count(), rows_in=[MARKED], filters=[west])
    assert states(spec, read_there, view) == [
        (("measures", 0), "out"),
        (("rows_in", 0), "open"),
    ]


NOTES = "svy.notes"


def test_the_notes_of_a_pair_are_of_the_sheet_the_pair_is_told_by():
    """A pair is of two sheets, and the calculations tell it by its first: so are its notes."""
    view = SURVEY.model_copy(deep=True)
    view.tables.append(keyed(NOTES, ident("note_id"), ident("pair_id")))
    view.joins.append(to_pair := join(NOTES, PAIRS, ("pair_id", "pair_id")))
    of_pairs = left_out(tables={SHEETS: [], PAIRS: ["first"], NOTES: [to_pair.id, "first"]})
    done = Condition(table=SHEETS, column="state", op="=", value="D", via=["first"])
    spec = asked(count(PAIRS), rows_in=[RowsIn(table=NOTES, within="ever")], filters=[done])
    assert states(spec, of_pairs, view) == [(("measures", 0), "out"), (("rows_in", 0), "out")]
    # Told by the second, its first may be a blank one.
    other = done.model_copy(update={"via": ["second"]})
    spec = spec.model_copy(update={"filters": [other]})
    assert states(spec, of_pairs, view) == [(("measures", 0), "open"), (("rows_in", 0), "open")]


# A rule told by a column that is not among those a question is given.
UNSEEN = left_out(Condition(table=SHEETS, column="void", op="=", value="Y"), statement="s9")


def test_a_relation_or_a_column_the_knowledge_no_longer_has_is_not_answered():
    # Two relations lead from a pair of sheets to each: which of them the rule is of.
    either = left_out(tables={PAIRS: []})
    assert verdict(asked(count(PAIRS)), either) == "open"
    with pytest.raises(Unheld, match="no one relation"):
        with_left_out(known(either), asked(count(PAIRS)))
    with pytest.raises(Unheld, match="is not there"):
        with_left_out(known(UNSEEN), asked(count()))
    # No writer is asked of what it is not given, and of the others it is. Nor is it named in what
    # is said of a question that goes on from one of those rows.
    assert asked_back(known(UNSEEN, RULE), asked(count())) == [RULE]
    of_them = asked(count(), excluded_terms=[UNSEEN.id])
    assert with_left_out(known(UNSEEN), of_them).aside == (UNSEEN,)
    assert aside_notes(known(UNSEEN), [UNSEEN]) == []
    assert left_out_notes(known(UNSEEN), asked(count(), counted_once=[UNSEEN.id])) == []
    # Nothing counted of that table, nothing is asked of it.
    assert with_left_out(known(UNSEEN), asked(count(QUERIES))).placed == ()
    family = asked(count(), combined=["svy.sheets_old"])
    with pytest.raises(Unheld, match="family"):
        with_left_out(TOLD, family)
    other = asked(count(QUERIES), combined=["svy.queries_old"])
    assert with_left_out(TOLD, other).spec == other


def test_a_rule_whose_rows_are_not_told_where_it_was_put_is_not_answered():
    """The codes of a set are not computed: whether its rows are out is not known."""
    of_a_set = left_out(Condition(table=SHEETS, column="state", op="in", code_set="void"), only=())
    late = left_out(said("remark", "=", "late"), only=(), statement="s2")
    assert with_left_out(known(late), asked(count())).placed == (late,)
    for rules in ([of_a_set], [late, of_a_set], [of_a_set, late]):
        with pytest.raises(Unheld, match="counted where it was put") as unheld:
            with_left_out(known(*rules), asked(count()))
        assert unheld.value.rule == of_a_set


def holding(d: HeldDefinition) -> KnowledgeSnapshot:
    """The survey, whose documents define a word so."""
    term = TermKnowledge(
        term=d.term,
        meaning=d.words,
        source="document:other",
        added_by="a",
        added_at=datetime(2031, 6, 1, tzinfo=UTC),
        held=d.model_dump(mode="json"),
    )
    return SURVEY.model_copy(update={"terms": [term]})


BUSY = HeldDefinition(
    id="doc:aaaaaaaa",
    term="busy",
    words="a desk of three sheets or more",
    whole=True,
    kind="condition",
    table=DESKS,
    rows_in=[HAS_ANY.model_copy(update={"having": MANY})],
)
LOAD = HeldDefinition(
    id="doc:bbbbbbbb",
    term="load",
    words="the average of how many sheets each desk has",
    whole=True,
    kind="measures",
    table="over",
    over=InnerQuery(measures=[count()], dimensions=[by(SHEETS, "desk_id")]),
    measures=[Measure(table="over", column="m0", aggregation="avg", label="load")],
)


@pytest.mark.parametrize(
    ("d", "spec", "why", "counted"),
    [
        (
            BUSY,
            asked(DESKS_COUNT, filters=[ConditionTree(definition=BUSY.id)]),
            "no place",
            [(0,)],
        ),
        (LOAD, asked(Measure(definition=LOAD.id, label="load")), "no plan", [(2.0,)]),
    ],
)
def test_what_a_definition_counts_is_counted_by_the_question_that_names_it(
    d: HeldDefinition, spec: QuerySpec, why: str, counted: list[tuple]
):
    """What a question writes names no sheet, and its definition counts them. There is a place for
    the condition once the definition is written out in it (plan.held.placed), not before."""
    view = holding(d)
    told = known(view=view)
    assert verdict(spec, view=view) == "open"
    with pytest.raises(Unheld, match=why):
        with_left_out(told, spec)
    placed = definitions_placed(spec, held_in(view), snapshot=view).spec
    kept = with_left_out(told, placed)
    assert kept.placed == (RULE,)
    assert answered(kept.spec, ALL, view) == counted == answered(placed, CLEAN, view)
    assert answered(placed, ALL, view) != counted


def test_rows_are_reached_by_the_relation_its_calculations_counted_them_by():
    spec = asked(count(PAIRS))
    kept = with_left_out(TOLD, spec).spec
    assert [x.via for x in kept.filters[0].none_of] == [["first"]]
    assert answered(kept, ALL) == answered(spec, CLEAN) != answered(spec, ALL)
    both = asked(count(PAIRS), count())
    kept = with_left_out(TOLD, both).spec
    assert not kept.filters
    assert [m.filters[0].none_of[0].via for m in kept.measures] == [["first"], []]
    assert answered(kept, ALL) == answered(both, CLEAN)


def test_a_question_whose_writer_says_it_is_of_them_counts_every_one():
    spec = asked(count(), excluded_terms=[RULE.id])
    kept = with_left_out(TOLD, spec)
    assert (kept.spec, kept.placed, kept.aside) == (spec, (), (RULE,))
    of_one = count().model_copy(update={"excluded_terms": [RULE.id]})
    each = InnerQuery(measures=[of_one], dimensions=[by(SHEETS, "desk_id")])
    average = Measure(table="over", column="m0", aggregation="avg", label="average")
    for own in (asked(of_one), asked(average, over=each)):
        assert verdict(own) == "aside"
        assert with_left_out(TOLD, own) == (own, (), (RULE,), ())
    assert [n.code for n in aside_notes(TOLD, kept.aside)] == ["document.rows_left_in"]


def test_a_follow_up_of_a_question_of_those_rows_is_of_them_too():
    of_them = asked(count(), excluded_terms=[RULE.id])
    before = behind(of_them)
    assert before == Behind(frozenset(), frozenset([RULE.id]))
    # What it is of is written in it, for the question after it.
    by_desk = asked(count(), dimensions=[by(SHEETS, "desk_id")])
    kept = with_left_out(TOLD, by_desk, before)
    assert (kept.placed, kept.aside) == ((), (RULE,))
    assert kept.spec == by_desk.model_copy(update={"excluded_terms": [RULE.id]})
    assert asked_back(TOLD, by_desk, before) == [] != asked_back(TOLD, by_desk)
    # Not where it leaves them out itself, nor where its writer says that it changed that.
    assert verdict(asked(count(), filters=[said("state", "=", "D")]), before=before) == "out"
    assert behind(of_them, ["the period", f"excluded_terms {RULE.id}"]) == NOTHING
    of_one = asked(count().model_copy(update={"excluded_terms": [RULE.id, "another word"]}))
    assert behind(of_one) == before
    # And what its writer said when it was asked, of this question alone.
    assert behind(None, said=[RULE.id]) == before
    assert behind(asked(count()), said=[RULE.id]) == before


def test_a_follow_up_that_keeps_what_the_code_put_there_is_told_of_it():
    answered_so = with_left_out(TOLD, asked(count())).spec
    before = behind(answered_so)
    as_told = shown(answered_so)
    assert as_told.counted_once == [] and as_told.filters == answered_so.filters
    june = as_told.model_copy(update={"dimensions": [by(DESKS, "area")]})
    kept = with_left_out(TOLD, june, before)
    assert (kept.placed, kept.now, kept.spec.counted_once) == ((RULE,), (), [RULE.id])
    # Its own, in a question that goes on from no answer, is said by nothing.
    assert with_left_out(TOLD, june) == (june, (), (), ())
    assert with_left_out(TOLD, asked(count(), filters=[NOT_X]), before).placed == (RULE,)
    # Nor is what leaves them out by a condition of its writer's.
    done = asked(count(), filters=[DONE])
    assert with_left_out(TOLD, done, before) == (done, (), (), ())


@pytest.mark.parametrize(
    "spec",
    [
        asked(count()),
        asked(count(), SCORES),
        asked(count(PAIRS)),
        asked(DESKS_COUNT, rows_in=[HAS_ANY]),
    ],
)
def test_what_the_code_put_there_is_taken_out_again_as_it_was_written(spec: QuerySpec):
    kept = with_left_out(TOLD, spec).spec
    assert without_left_out(TOLD, kept) == spec
    assert without_left_out(TOLD, spec) == spec
    # Of a rule no longer given, what was put there is a condition as any other.
    gone = TOLD.model_copy()
    gone._document_rules = []
    left = without_left_out(gone, kept)
    assert (left.counted_once, left != spec) == ([], True)


def test_what_its_writer_wrote_as_a_rule_would_have_it_is_its_own():
    late = left_out(said("remark", "=", "late"), statement="s2", only=())
    view = known(RULE, late)
    spec = asked(count(), filters=[ConditionTree(none_of=[said("remark", "=", "late")])])
    kept = with_left_out(view, spec)
    assert (kept.placed, kept.spec.counted_once) == ((RULE,), [RULE.id])
    assert without_left_out(view, kept.spec) == spec


TWICE = [*SHEET_ROWS, (8, "a", "d1", D(2031, 5, 1), "D", None, "A", None, 4)]
AGAIN = read_alike(SURVEY, SHEETS, ["form_ref"], Asks({**ALL, SHEETS: TWICE}, SURVEY), 10**6)


def test_the_rows_left_out_and_those_written_again_are_each_counted_as_their_rule_says():
    once = repeated(AGAIN, row=OneRow(table=SHEETS, each=["form_ref"]), statements=["s2"])
    view = known(RULE, repeats=[once])
    spec = asked(count(), PAGES, dimensions=[by(SHEETS, "desk_id")])
    kept = with_once(view, with_left_out(view, spec).spec)
    assert kept.spec.counted_once == [RULE.id, once.id]
    clean = {**CLEAN, SHEETS: [r for r in TWICE if r[0] not in {4, 5, 6, 8}]}
    assert answered(kept.spec, {**ALL, SHEETS: TWICE}) == answered(spec, clean)
    assert without_once(view, kept.spec).counted_once == [RULE.id]
    assert shown(kept.spec).counted_once == [once.id]
    assert as_written(view, kept.spec) == spec == as_written(view, spec)
    # As it was answered before, it is so again, each rule said again: by both rules, or by the
    # one of the rows written again alone, before the other was read.
    for before in (kept.spec, with_once(view, spec).spec):
        assert once.id in before.counted_once
        assert with_once(view, with_left_out(view, before).spec).spec == kept.spec


PENDING = said("state", "=", "P")
COPIES = repeated(None, row=None, left_out=PENDING, statements=["s7"])


@pytest.mark.parametrize(
    ("spec", "of_copies"),
    [
        (asked(count(), PAGES), False),
        (asked(count(), filters=[said("state", "!=", "T")]), False),
        (asked(count(), filters=[ConditionTree(none_of=[said("state", "in", ["X", "T"])])]), False),
        (asked(count(filters=[said("state", "!=", "X")]), count(MARKS)), False),
        # Of the rows that say they repeat another, once those of no figure are out.
        (asked(count(), filters=[said("state", "!=", "D")]), True),
        (asked(count(), filters=[said("state", "!=", v) for v in "DXT"]), True),
        (asked(count(), filters=[said("state", "in", ["P", "D"])]), True),
    ],
)
def test_two_rules_told_by_one_column_each_leave_their_rows_out(spec: QuerySpec, of_copies: bool):
    """What leaves one rule's rows out lets the other's in, and says nothing of them."""
    view = known(RULE, repeats=[COPIES])
    kept = with_once(view, with_left_out(view, spec).spec)
    assert kept.aside == ((COPIES,) if of_copies else ())
    gone = {"X", "T"} if of_copies else {"X", "T", "P"}
    clean = {**CLEAN, SHEETS: [r for r in SHEET_ROWS if r[4] not in gone]}
    assert answered(kept.spec, ALL) == answered(spec, clean)
    assert without_left_out(view, without_once(view, kept.spec)) == spec


def test_a_condition_that_leaves_other_rows_out_is_not_of_those_that_repeat():
    """ "Not voided" says nothing of the sheets that say they repeat another, whoever wrote it."""
    view = known(left_out(data={"counted": 1}), repeats=[COPIES])  # borne out by no calculation
    for c in (said("state", "!=", "X"), said("state", "not in", ["X", "T"])):
        spec = asked(count(), filters=[c])
        once = with_once(view, spec)
        assert (once.placed, once.aside) == ((COPIES,), ())
        clean = {**ALL, SHEETS: [r for r in SHEET_ROWS if r[4] != "P"]}
        assert answered(once.spec, ALL) == answered(spec, clean)


def test_the_first_is_answered_where_its_second_says_nothing_of_them():
    first = asked(count(), dimensions=[by(DESKS, "area")])
    rules = asked_back(TOLD, first)
    assert rules == [RULE]
    assert settled(TOLD, first, None, rules) == first
    of_none = asked(count(), filters=[X]).model_copy(
        update={"answerable": False, "reason": "no such figure"}
    )
    for unanswered in (NO_ANSWER, of_none):
        assert settled(TOLD, first, unanswered, rules) == first
    own = first.model_copy(update={"filters": [said("state", "=", "D")]})
    assert settled(TOLD, first, own, rules) == first
    aside = settled(TOLD, first, asked(count(), excluded_terms=[RULE.id]), rules)
    assert aside is not None and aside.excluded_terms == [RULE.id]
    assert aside.model_copy(update={"excluded_terms": []}) == first
    # Of those rows by itself, or holding what the first cannot be held to: read in its place.
    assert settled(TOLD, first, asked(count(), filters=[X]), rules) is None
    latest = asked(count(), filters=[LATEST])
    held = latest.model_copy(update={"filters": [*latest.filters, NOT_X]})
    assert settled(TOLD, latest, held, [RULE]) is None
    assert settled(TOLD, latest, latest, [RULE]) == latest


def test_the_first_goes_on_where_its_writer_is_not_heard():
    first = asked(count())

    def says(spec: QuerySpec) -> Authored:
        return Authored(spec, {"inputTokens": 7})

    def fails() -> Authored:
        raise IntentError("not in shape")

    assert heard(TOLD, first, fails, [RULE]) == (first, None, {})
    plain = heard(TOLD, first, lambda: says(asked(PAGES)), [RULE])
    assert plain == (first, None, {"inputTokens": 7})
    aside = heard(TOLD, first, lambda: says(asked(PAGES, excluded_terms=[RULE.id])), [RULE])
    assert aside.spec == asked(count(), excluded_terms=[RULE.id]) and aside.instead is None
    # One of those rows by itself is read in its place, but by no other relationships than those
    # the first is held to.
    of_them = says(asked(count(), filters=[X]))
    assert heard(TOLD, first, lambda: of_them, [RULE]) == (first, of_them, {"inputTokens": 7})
    kept = heard(TOLD, first, lambda: of_them, [RULE], keeps=lambda _: False)
    assert kept == (first, None, {"inputTokens": 7})
    # What cannot be read of its second is no reason to lose the first.
    unknown = asked(Measure(metric="svy.all", divide_by="svy.gone", label="x"))
    assert heard(TOLD, first, lambda: says(unknown), [RULE]).spec == first


def test_what_was_settled_before_is_so_where_its_writer_is_heard():
    """A rule set aside before is no reason to read the second in the first one's place."""
    gone = left_out(Condition(table=SHEETS, column="void", op="=", value="Y"), statement="s2")
    view, before = known(RULE, gone), Behind(aside=frozenset([gone.id]))
    first, again = asked(count()), Authored(asked(count(), filters=[DONE]), {})
    assert asked_back(view, first, before) == [RULE]
    assert heard(view, first, lambda: again, [RULE], before) == (first, None, {})
    assert heard(view, first, lambda: again, [RULE]).instead == again


OTHERWISE_NAMED = SURVEY.model_copy(update={"table_aliases": {"old.sheets": SHEETS}})


def test_a_table_named_as_it_was_called_before_is_the_same():
    view = known(view=OTHERWISE_NAMED)
    old = Condition(table="old.sheets", column="state", op="=", value="X")
    again = Authored(asked(count("old.sheets"), filters=[old]), {})
    assert heard(view, asked(count()), lambda: again, [RULE]).instead == again
    unheld = asked(count("old.sheets"), rules_unheld=[QUOTE])
    assert held_by_code(view, unheld).rules_unheld == []


def test_a_rule_whose_rows_are_told_by_a_list_of_codes_is_of_no_question_that_says_nothing():
    """What such a list holds is not computed here: a condition beside it is as it was written."""
    of_codes = left_out(Condition(table=SHEETS, column="state", op="in", code_set="gone"), only=())
    assert verdict(asked(count()), of_codes) == "open"
    assert verdict(asked(count(), filters=[DONE]), of_codes) == "asked"
    # So is one that lets in rows of which it is not computed whether they are those.
    both = ConditionTree(all_of=[X, Condition(table=SHEETS, column="kind", op="in", code_set="k")])
    some = asked(count(), filters=[said("state", "in", ["D", "X"])])
    assert verdict(some, left_out(both, only=())) == "asked"
    # Nor what one lets in of a column that none but those rows have a value in.
    of_days = Condition(table=SHEETS, column="voided_on", op="in", code_set="gone")
    assert verdict(asked(count(), filters=[of_days])) == "asked"


def test_a_spec_no_plan_reads_is_as_it_was():
    """An average of what each desk has, beside a count of sheets: the plan holds no two such."""
    told = known(view=holding(LOAD))
    load = Measure(definition=LOAD.id, label="load")
    unread = asked(load, count(), rules_unheld=[QUOTE])
    with pytest.raises(PlanRefusal):
        compile_plan(told, unread)
    assert with_left_out(told, unread) == Kept(unread)
    assert held_by_code(told, unread) == unread
    assert asked_back(told, unread) == []
    assert settled(told, asked(count()), unread, [RULE]) == asked(count())


def test_a_rule_is_asked_of_where_it_is_open_and_nothing_says_the_question_is_of_it():
    assert asked_back(TOLD, asked(count(), filters=[X])) == []
    assert asked_back(TOLD, asked(count(), excluded_terms=[RULE.id])) == []
    assert asked_back(TOLD, NO_ANSWER) == []
    assert asked_back(TOLD, asked(count(QUERIES))) == []
    given = asking([RULE])
    told = json.loads(given.rsplit("\n", 1)[1])
    assert [(x["id"], x["document"], x["says"]) for x in told] == [(RULE.id, "book.md", QUOTE)]
    assert told[0]["rows"] == {"table": SHEETS, "column": "state", "op": "in", "value": ["X", "T"]}


def test_what_its_writer_says_it_does_not_hold_is_the_codes_where_it_leaves_them_out():
    other = "Pages are counted by the day they were read."
    # By the code, by its writer's own condition, or counted for the question is of them.
    of_it: list[dict[str, Any]] = [{"filters": [DONE]}, {"filters": [NOT_X]}]
    for more in ({}, *of_it, {"excluded_terms": [RULE.id]}):
        spec = asked(count(), rules_unheld=[QUOTE, other], **more)
        assert held_by_code(TOLD, spec).rules_unheld == [other]
    of_them = asked(count(), filters=[X], rules_unheld=[QUOTE])
    assert held_by_code(TOLD, of_them) == of_them
    elsewhere = asked(count(QUERIES), rules_unheld=[QUOTE])
    assert held_by_code(TOLD, elsewhere) == elsewhere


def test_an_answer_says_what_was_left_out_and_by_which_document():
    kept = with_left_out(TOLD, asked(count())).spec
    [said_of] = left_out_notes(TOLD, kept)
    assert said_of.code == "document.rows_left_out"
    assert said_of.params["document"] == "book.md"
    assert "Sheets" in str(said_of.params["table"])
    assert "State" in str(said_of.params["condition"])
    assert left_out_notes(TOLD, asked(count())) == []


def test_only_what_the_calculations_and_the_data_bear_out_is_carried_out():
    one = left_out(by=["Answers"])
    apart = left_out(data={"counted": 1})
    none = left_out(data={"out": 0})
    for x in (one, apart, none):
        assert with_left_out(known(x), asked(count())).placed == ()
    # And no rule one that code counts rows once by is of the same statement.
    once = repeated(AGAIN, row=OneRow(table=SHEETS, each=["form_ref"]), statements=["s1"])
    assert with_left_out(known(RULE, repeats=[once]), asked(count())).placed == ()


BLANK, TRIAL = (left_out(said("state", "=", v), only=(), statement=v) for v in "XT")
SUMMARY = left_out(quote="Blank and trial sheets are not counted.", statement="s8")


@pytest.mark.parametrize("document", ["book", "guide"])
@pytest.mark.parametrize("summary_first", [False, True])
def test_statements_that_leave_out_the_same_rows_are_one_rule(summary_first: bool, document: str):
    """What a document's text says, its summary says again, or another document: those rows are
    left out once, and told of once, of all that is counted without them by the one or by the
    other."""
    of_sheets = left_out(tables={SHEETS: []})
    of_marks = left_out(statement="s8", quote=SUMMARY.rule.quote)
    of_marks = of_marks.model_copy(update={"document_id": document, "document": f"{document}.md"})
    each = (of_marks, of_sheets) if summary_first else (of_sheets, of_marks)
    view, spec = known(*each), asked(count(), SCORES)
    [rule] = asked_back(view, spec)
    assert rule.rule.quote == each[0].rule.quote and rule.id == of_sheets.id == of_marks.id
    assert {t.table for t in rule.rule.tables} == {SHEETS, MARKS, PAIRS}
    kept = with_left_out(view, spec)
    assert kept.placed == (rule,) and kept.spec.counted_once == [rule.id]
    assert answered(kept.spec, ALL) == answered(spec, CLEAN)
    assert len(left_out_notes(view, kept.spec)) == 1
    assert without_left_out(view, kept.spec) == spec
    # Whichever of them its writer says it does not hold, the code holds it.
    for clause in (QUOTE, SUMMARY.rule.quote):
        assert held_by_code(view, asked(count(), rules_unheld=[clause])).rules_unheld == []


FEWER = {SHEETS: list[str]()}


@pytest.mark.parametrize(
    ("each", "held"),
    [
        ([BLANK, TRIAL], [BLANK, TRIAL]),
        ([BLANK, TRIAL, SUMMARY], [BLANK, TRIAL]),
        ([SUMMARY, BLANK, TRIAL], [SUMMARY]),
        ([BLANK, SUMMARY], [SUMMARY]),
        # Of more is counted without the rows of the one than without those of the others.
        ([left_out(BLANK.rule.out, FEWER), TRIAL, SUMMARY], [SUMMARY]),
        ([BLANK, left_out(tables=FEWER)], [BLANK, left_out(tables=FEWER)]),
    ],
)
def test_a_rule_whose_rows_the_others_leave_out_is_none_beside_them(
    each: list[LeftOut], held: list[LeftOut]
):
    view, spec = known(*each), asked(count(), SCORES)
    kept = with_left_out(view, spec)
    assert asked_back(view, spec) == [*kept.placed] == held
    assert answered(kept.spec, ALL) == answered(spec, CLEAN)
    # One placed by itself, before the others were said, is what the code put there all the same.
    alone = with_left_out(known(each[-1]), spec).spec
    assert without_left_out(view, alone) == spec and len(left_out_notes(view, alone)) == 1


def test_a_rule_is_beside_one_whose_rows_are_not_computed_here():
    of_codes = left_out(Condition(table=SHEETS, column="state", op="in", code_set="gone"))
    for each in ([of_codes, SUMMARY], [SUMMARY, of_codes]):
        assert asked_back(known(*each), asked(count())) == each


OBJECTS = ColumnKnowledge(
    name="extra",
    type="string",
    role="other",
    json_fields=[JsonField(path=["blank"], kind="boolean", seen=7)],
)
WITH_OBJECTS = survey(*SHEET_COLUMNS[:4], OBJECTS, column("pages", "bigint", "measure"))


def test_a_rule_of_a_field_of_the_objects_a_column_holds():
    view = with_field_columns(WITH_OBJECTS)
    out = Condition(table=SHEETS, column="extra.blank", op="=", value="true")
    rule = left_out(out, only=())
    told = known(rule, view=view)
    kept = with_left_out(told, asked(PAGES))
    assert kept.placed == (rule,)
    data = [(i, str(i), "d1", D(2031, 5, i), json.dumps({"blank": i == 2}), i) for i in range(1, 4)]
    ran = _ran(WITH_OBJECTS, {SHEETS: data}, compile_plan(view, kept.spec).sql)
    assert ran == [[4]]
    assert verdict(asked(count(), filters=[out]), rule, view) == "asked"
    assert [n.params["condition"] for n in left_out_notes(told, kept.spec)] == [
        "Sheets.extra: blank = true"
    ]
