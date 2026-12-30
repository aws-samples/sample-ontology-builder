"""The numbers a document says are kept in one unit and given in another are turned by code wherever
a question's figures are made of them (core.query.kept_units, unit_figures): what is answered of a
shop whose till file is in cents is what is answered of the same shop with its file in dollars, by
the compiled SQL on DuckDB and by the interpreter; and what its writer turned already, or no one
unit fits, is as it was written. A made-up shop."""

from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from oracle.engine import differ
from test_document_units import CENTS, DOLLARS, GRAMS
from test_query_semantics import column, join, run, snapshot
from test_repeated_rows import by, count, ident, keyed, total

from core.documents.evidence import GivenRule
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.query import kept_units
from core.query.asked_words import READER
from core.query.document_units import KeptUnit, Unit
from core.query.kept_units import (
    GivenUnit,
    Units,
    as_written,
    carried,
    given_forms,
    held_by_code,
    notes,
    numbers_given,
    shown_rules,
    with_units,
)
from core.query.plan import PlanRefusal, compile_plan
from core.query.rules_unheld import OUT_ID, UNIT_ID
from core.query.spec import (
    Applied,
    Case,
    CaseBranch,
    ColumnRef,
    Condition,
    ConditionTree,
    Derived,
    Dimension,
    Expression,
    FigureFormula,
    GivenColumn,
    GivenIn,
    InnerQuery,
    LabelBranch,
    Labels,
    Mapped,
    MappedNumber,
    Measure,
    MeasureCompare,
    NumbersCompared,
    QuerySpec,
    Rounded,
    RowsHaving,
    RowsIn,
)

TILL, STORES, STOCK = "shop.till", "shop.stores", "shop.stock"
D = date


def metric(name: str, how: str, of: str | None = None, below: str | None = None, **more: Any):
    return MetricKnowledge(
        id=f"shop.{name}",
        name=name,
        label=name,
        table=TILL,
        aggregation=how,
        target_column=of,
        time_column=None,
        divide_by=f"shop.{below}" if below else None,
        filters=more.pop("filters", []),
    )


def shop(money: str) -> KnowledgeSnapshot:
    """The shop, its till file's amounts of this type."""
    return snapshot(
        [
            keyed(STORES, ident("store_id"), column("area", "string", "code"), role="dimension"),
            keyed(
                TILL,
                ident("sale_id"),
                ident("store_id"),
                column("day", "date", "time"),
                column("taken", money, "measure", label="Taken"),
                column("tip", money, "measure", label="Tip"),
                column("items", "bigint", "measure"),
                column("state", "string", "code", values=["C", "R"]),
            ),
            keyed(
                STOCK,
                ident("item_id"),
                column("weight", "double", "measure", label="Weight"),
                column("packs", "bigint", "measure"),
            ),
        ],
        [join(TILL, STORES, ("store_id", "store_id"))],
        [
            metric("takings", "sum", "taken"),
            metric("sales", "count"),
            metric("items", "sum", "items"),
            metric("per_sale", "sum", "taken", "sales"),
            metric("per_item", "sum", "taken", "items"),
            metric("tip_share", "sum", "tip", "takings"),
        ],
    )


IN_CENTS, IN_DOLLARS = shop("bigint"), shop("decimal(14,2)")
# Each sale: its store, its day, what was taken and tipped in cents, its items and its state.
SALES: list[tuple[Any, ...]] = [
    (1, 1, D(2031, 5, 1), 125050, 500, 3, "C"),
    (2, 1, D(2031, 5, 2), 49999, None, 1, "C"),
    (3, 1, D(2031, 6, 1), 1999, 200, 2, "R"),
    (4, 2, D(2031, 5, 1), 50000, 50, 4, "C"),
    (5, 2, D(2031, 6, 3), None, 1000, 1, "C"),
    (6, 2, D(2031, 6, 4), 700, 0, 7, None),
    (7, 3, D(2031, 5, 9), 0, 150, 1, "R"),
]
OTHERS = {
    STORES: [(1, "north"), (2, "north"), (3, "south")],
    STOCK: [(1, 1500.0, 2), (2, 250.5, None), (3, None, 1)],
}


def dollars(cents: int | None) -> Decimal | None:
    return None if cents is None else Decimal(cents) / 100


CENT_ROWS = {TILL: SALES, **OTHERS}
DOLLAR_ROWS = {TILL: [(*r[:3], dollars(r[3]), dollars(r[4]), *r[5:]) for r in SALES], **OTHERS}


def unit(
    *columns: str,
    table: str = TILL,
    kept: dict[str, str] = CENTS,
    given: dict[str, str] | None = DOLLARS,
    op: Any = "/",
    by: int = 100,
    statement: str = "s1",
    document: str = "book",
) -> GivenUnit:
    said = Unit(statement="s2", quote="Reports are in another.", names=given) if given else None
    turn = {"op": op, "by": by} if given else {}
    return GivenUnit(
        document_id=document,
        document=f"{document}.md",
        unit=KeptUnit(
            table=table,
            columns=[*columns],
            kept=Unit(statement=statement, quote="The file is kept in one.", names=kept),
            given=said,
            **turn,
        ),
    )


MONEY = unit("taken", "tip")
WEIGHTS = unit(
    "weight",
    table=STOCK,
    kept=GRAMS,
    given={"en": "kilograms", "ko": "킬로그램", "ja": "キログラム"},
    by=1000,
    statement="s7",
)
SHEETS = unit(
    "packs",
    table=STOCK,
    kept={"en": "packs", "ko": "묶음", "ja": "束"},
    given={"en": "sheets", "ko": "장", "ja": "枚"},
    op="*",
    by=500,
    statement="s8",
)


def known(*units: GivenUnit, view: KnowledgeSnapshot = IN_CENTS) -> KnowledgeSnapshot:
    """The shop as a question is read on it, with what its documents say of units."""
    read = view.model_copy()
    read._document_rules = [GivenRule({"document": "x.md", "kind": "rule", "says": "."})]
    for one in units:
        rule = GivenRule({"document": one.document, "kind": "fact", "says": one.unit.kept.quote})
        rule.units = [one]
        read._document_rules.append(rule)
    return read


TOLD = known(MONEY)
NONE = "How are the sales?"
OVER_500 = "What of the sales over 500 dollars?"


def asked(*measures: Measure, **more: Any) -> QuerySpec:
    return QuerySpec(answerable=True, measures=list(measures), **more)


def units_of(spec: QuerySpec, *said: str, view: KnowledgeSnapshot = TOLD, **more: Any) -> Units:
    return with_units(view, spec, said or (NONE,), **more)


def answered(
    spec: QuerySpec,
    rows: dict[str, list[tuple[Any, ...]]] = CENT_ROWS,
    view: KnowledgeSnapshot = IN_CENTS,
) -> list[tuple[Any, ...]]:
    """What the plan and the interpreter answer, both the same."""
    out = differ(view, spec, rows)
    assert out.kind == "match", (out.kind, out.detail, out.refusal, out.undefined)
    assert out.actual is not None

    def plain(v: Any) -> Any:
        return round(float(v), 5) if isinstance(v, int | float | Decimal) else v

    return sorted(
        ([plain(v) for v in row] for row in out.actual),
        key=lambda row: [f"{v:030.6f}" if isinstance(v, float) else str(v) for v in row],
    )


def alike(a: list[Any], b: list[Any]) -> bool:
    return len(a) == len(b) and all(
        x == y or (isinstance(x, float) and x == pytest.approx(y, abs=1e-4))
        for one, other in zip(a, b, strict=True)
        for x, y in zip(one, other, strict=True)
    )


def col(name: str, table: str = TILL) -> Expression:
    return Expression(column=ColumnRef(table=table, column=name))


def num(n: float) -> Expression:
    return Expression(number=n)


def op(sign: Any, left: Expression, right: Expression) -> Expression:
    return Expression(op=sign, left=left, right=right)


def made(e: Expression, how: Any = "sum", label: str = "made", **more: Any) -> Measure:
    return Measure(table=TILL, aggregation=how, expression=e, label=label, **more)


def derived(how: Any, of: int, other: int | None = None, **more: Any) -> Measure:
    return Measure(derive=Derived(op=how, of=of, other=other, **more), label=how)


def on(name: str, sign: Any, value: Any, table: str = TILL) -> Condition:
    return Condition(table=table, column=name, op=sign, value=value)


def when(condition: Any, then: Expression, otherwise: Expression | None = None) -> Expression:
    return Expression(
        case=Case(branches=[CaseBranch(when=condition, then=then)], otherwise=otherwise)
    )


TAKEN, TIPS = total(TILL, "taken"), total(TILL, "tip")
BY_STORE = {"dimensions": [by(TILL, "store_id")]}
RETURNED = on("state", "=", "R")
PER_STORE = InnerQuery(measures=[TAKEN], dimensions=[by(TILL, "store_id")])


def outer(how: Any = "avg", column: str = "m0", **more: Any) -> Measure:
    return Measure(table="over", column=column, aggregation=how, label=f"{how} {column}", **more)


# ---- what is turned ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "spec",
    [
        asked(TAKEN),
        asked(count(TILL), TAKEN, *(total(TILL, "taken", x) for x in ("avg", "min", "max"))),
        asked(total(TILL, "taken", "median"), dimensions=[by(TILL, "state")]),
        asked(*(total(TILL, "taken", x) for x in ("stddev_pop", "stddev_samp"))),
        asked(*(total(TILL, "taken", x) for x in ("var_pop", "var_samp"))),
        asked(
            *(total(TILL, "taken", x).model_copy(update={"by": "day"}) for x in ("first", "last"))
        ),
        asked(TAKEN, TIPS, **BY_STORE),
        asked(TAKEN, dimensions=[by(STORES, "area")]),
        asked(TAKEN, dimensions=[by(TILL, "day", time_grain="month")]),
        # By the name of its metric, over how many there were, or over how much else.
        asked(Measure(metric="shop.takings", label="takings")),
        asked(Measure(metric="shop.per_sale", label="a sale"), **BY_STORE),
        asked(Measure(metric="shop.per_item", label="an item")),
        asked(Measure(metric="shop.takings", divide_by="shop.sales", label="a sale")),
        # A number of each row made of them alone, or of how many there were.
        asked(made(op("+", col("taken"), col("tip")))),
        asked(made(op("-", col("taken"), col("tip")), "max")),
        asked(made(op("*", col("taken"), col("items")))),
        asked(made(op("/", col("taken"), col("items")), "avg")),
        asked(made(when(RETURNED, num(0), col("taken")))),
        asked(made(when(RETURNED, op("-", num(0), col("taken")), col("taken")))),
        asked(made(Expression(applied=Applied(name="abs", of=op("-", num(0), col("tip")))))),
        asked(
            made(
                op(
                    "*",
                    col("taken"),
                    Expression(
                        mapped=Mapped(
                            table=TILL,
                            column="state",
                            numbers=[MappedNumber(value="C", number=1)],
                            otherwise=0,
                        )
                    ),
                )
            )
        ),
        # Figures made of figures of theirs.
        asked(TAKEN, count(TILL), derived("ratio", 0, 1), **BY_STORE),
        asked(TAKEN, derived("share", 0), derived("rank", 0, lowest=False), **BY_STORE),
        asked(
            TAKEN,
            derived("running_total", 0),
            derived("change_rate", 0),
            dimensions=[by(TILL, "day", time_grain="month")],
        ),
        # By the numbers themselves, and by ranges of them, whose edges are given so.
        asked(count(TILL), dimensions=[by(TILL, "taken")]),
        asked(count(TILL), TAKEN, dimensions=[by(TILL, "taken", bins=[7, 500, 1000])]),
        # Kept by what a figure comes to: a number of dollars.
        asked(TAKEN, compare=[MeasureCompare(measure=0, op=">=", value=500)], **BY_STORE),
        asked(TAKEN, TIPS, compare=[MeasureCompare(measure=0, op=">", other=1)], **BY_STORE),
        asked(
            TAKEN,
            Measure(
                labels=Labels(
                    branches=[
                        LabelBranch(
                            when=ConditionTree(
                                figure=MeasureCompare(measure=0, op=">=", value=507.01)
                            ),
                            label="large",
                        )
                    ],
                    otherwise="small",
                ),
                label="size",
            ),
            **BY_STORE,
        ),
        # What each store comes to, and then what those do.
        asked(outer(), outer("max"), over=PER_STORE),
        asked(outer("count"), filters=[on("m0", ">=", "600", "over")], over=PER_STORE),
        asked(
            outer(),
            over=PER_STORE.model_copy(
                update={"compare": [MeasureCompare(measure=0, op=">", value=7)]}
            ),
        ),
        asked(
            outer("sum", "m1"),
            over=InnerQuery(
                measures=[count(TILL), total(TILL, "taken", "max")],
                dimensions=[by(TILL, "store_id")],
            ),
        ),
        # Taken of some sales alone, and nothing of the others.
        asked(made(when(on("state", "=", "C"), col("taken")))),
        # A breakdown of the question within it, whose values the one over it reads as numbers.
        asked(
            *(outer(how, "d0") for how in ("max", "sum", "avg")),
            over=InnerQuery(measures=[count(TILL)], dimensions=[by(TILL, "taken")]),
        ),
        asked(TAKEN.model_copy(update={"rows_in": [], "filters": [RETURNED]}), TAKEN),
    ],
)
def test_a_till_in_cents_is_answered_as_one_in_dollars(spec: QuerySpec):
    units = units_of(spec)
    assert units.spec != spec and units.kept == () and units.compared == ()
    turned = {c for unit, columns in units.turned for c in columns if unit == MONEY}
    assert turned and turned <= {(TILL, "taken"), (TILL, "tip")}
    now = answered(units.spec)
    assert alike(now, answered(spec, DOLLAR_ROWS, IN_DOLLARS))
    # A hundred times what it was, or the hundredth part of its square.
    assert not alike(now, answered(spec)) and as_written(units.spec) == spec
    # Told again, it is as it is; and where no document says so, as it was written.
    assert units_of(units.spec).spec == units.spec
    assert units_of(spec, view=IN_CENTS) == Units(spec) == units_of(spec, view=known())


@pytest.mark.parametrize(
    "spec",
    [
        asked(TAKEN, TIPS, derived("difference", 0, 1), derived("sum", 0, 1), **BY_STORE),
        asked(outer("count"), dimensions=[by("over", "m0", bins=[1, 600])], over=PER_STORE),
    ],
)
def test_so_is_what_the_interpreter_does_not_define(spec: QuerySpec):
    """The difference of two sums of decimals, and ranges of what each store comes to."""

    def ran(asked_: QuerySpec, rows: Any, view: KnowledgeSnapshot = IN_CENTS) -> list[str]:
        return sorted(str(row) for row in run(view, asked_, rows))

    now = ran(units_of(spec).spec, CENT_ROWS)
    assert now == ran(spec, DOLLAR_ROWS, IN_DOLLARS) and now != ran(spec, CENT_ROWS)


def test_a_sum_of_cents_keeps_every_cent():
    """The exact hundredth of whole cents, whatever a double would make of them."""
    units = units_of(asked(TAKEN))
    sql = compile_plan(TOLD, units.spec).sql
    assert "CAST('0.01' AS DECIMAL(3, 2))" in sql and "DOUBLE" not in sql
    big = {**CENT_ROWS, TILL: [(1, 1, D(2031, 5, 1), 9_007_199_254_740_993, None, 1, "C")]}
    out = differ(IN_CENTS, units.spec, big)
    assert out.actual == [(Decimal("90071992547409.93"),)]


@pytest.mark.parametrize(("name", "expected"), [("weight", [[1.7505]]), ("packs", [[1500.0]])])
def test_grams_and_packs_are_turned_as_cents_are(name: str, expected: list[Any]):
    units = units_of(asked(total(STOCK, name)), view=known(MONEY, WEIGHTS, SHEETS))
    assert answered(units.spec) == expected
    assert [(u.unit.by, c) for u, c in units.turned] == [
        (1000 if name == "weight" else 500, ((STOCK, name),))
    ]


def test_columns_of_two_units_are_each_turned_by_its_own():
    """Of a product of the two each is, and the figure says both."""
    e = op("*", col("weight", STOCK), col("packs", STOCK))
    spec = asked(Measure(table=STOCK, aggregation="sum", expression=e, label="x"))
    units = units_of(spec, view=known(WEIGHTS, SHEETS))
    assert [g.by for g in units.spec.measures[0].given_in] == [1000, 500]
    assert answered(units.spec) == [[1500.0]] and len(units.turned) == 2


# ---- what is as it was written -------------------------------------------------------------------


@pytest.mark.parametrize(
    "spec",
    [
        asked(count(TILL), total(TILL, "store_id", "count_distinct")),
        asked(total(TILL, "taken", "count")),
        asked(total(TILL, "taken", "count_distinct")),
        asked(total(TILL, "items")),
        asked(count(TILL), dimensions=[by(STORES, "area")]),
        # Of one amount over another it is a share of it, whatever both are in.
        asked(Measure(metric="shop.tip_share", label="share")),
        asked(made(op("/", col("tip"), col("taken")), "avg")),
        # Its writer turned it: over a hundred, a hundredth of it, or that with more in it.
        asked(made(op("/", col("taken"), num(100)))),
        asked(made(op("*", col("taken"), num(0.01)))),
        asked(made(op("*", num(0.01), op("+", col("taken"), col("tip"))))),
        asked(made(op("/", op("*", col("taken"), num(1000)), num(100)))),
        asked(made(op("+", op("/", col("taken"), num(100)), op("/", col("tip"), num(100))))),
        asked(made(op("*", op("/", col("taken"), num(100)), num(1.2)))),
        # Or wrote numbers of its own to it, which it alone knows the unit of.
        asked(made(op("*", col("taken"), num(1.2)))),
        asked(made(op("*", col("taken"), num(10)))),
        asked(made(op("+", col("taken"), num(500)))),
        asked(made(when(RETURNED, num(5), col("taken")))),
        asked(made(Expression(rounded=Rounded(of=col("taken"), way="down", unit=1000)))),
        # And what is in no unit a reader would name.
        asked(made(Expression(sqrt=col("tip")))),
        asked(made(Expression(applied=Applied(name="log10", of=op("+", col("tip"), num(1)))))),
        asked(made(op("+", col("taken"), col("items")))),
        asked(made(op("*", col("taken"), col("tip")))),
    ],
)
def test_what_its_writer_turned_or_no_unit_fits_is_as_it_was_written(spec: QuerySpec):
    units = units_of(spec, OVER_500)
    if spec.measures[0].expression == op("*", col("taken"), col("tip")):
        # One amount times another is so many of both, each turned as it is.
        assert units.spec != spec and units.kept == ()
        return
    assert units.spec is spec and units == Units(spec)


def test_a_question_that_cannot_be_answered_is_as_it_was():
    spec = QuerySpec(answerable=False, reason="It is not known which are meant.")
    assert units_of(spec, OVER_500) == Units(spec)


@pytest.mark.parametrize(
    ("beside", "kept"),
    [
        # A number its writer turned, or made its own, beside one it did not.
        (made(op("*", col("tip"), num(1.5)), label="own"), ["sum taken", "difference"]),
        (made(op("+", col("tip"), col("items")), label="own"), ["sum taken"]),
    ],
)
def test_figures_taken_from_one_another_are_turned_together_or_not_at_all(
    beside: Measure, kept: list[str]
):
    spec = asked(TAKEN, beside, derived("difference", 0, 1), count(TILL))
    units = units_of(spec)
    assert units.spec is spec and units.turned == ()
    assert [(u, [*labels]) for u, labels in units.kept] == [(MONEY, kept[:1])]
    # Alone, or beside one its writer turned, it is turned.
    ours = made(op("/", col("tip"), num(100)), label="own")
    units = units_of(asked(TAKEN, ours, derived("difference", 0, 1)))
    [row] = answered(units.spec)
    assert row == [2277.48, 19.0, 2258.48] and units.kept == ()


def test_a_figure_compared_with_one_that_is_not_turned_is_not():
    own = made(op("*", col("tip"), num(100)), label="own")
    spec = asked(TAKEN, own, compare=[MeasureCompare(measure=0, op=">", other=1)], **BY_STORE)
    units = units_of(spec)
    assert units.spec is spec and [labels for _, labels in units.kept] == [("sum taken",)]


@pytest.mark.parametrize(
    ("e", "turned"),
    [
        # The question over it turns what each comes to: turned below, it would be twice.
        (op("/", col("m0", "over"), num(100)), False),
        (op("*", col("m0", "over"), num(0.01)), False),
        # It makes something else of it: a hundred of them, how they are apart from ten.
        (op("*", col("m0", "over"), num(2)), True),
        (op("+", col("m0", "over"), num(0)), True),
        (op("/", col("m0", "over"), col("m1", "over")), True),
    ],
)
def test_an_inner_figure_is_turned_where_the_question_over_it_does_not(e: Expression, turned: bool):
    inner = InnerQuery(measures=[TAKEN, count(TILL)], dimensions=[by(TILL, "store_id")])
    spec = asked(Measure(table="over", aggregation="max", expression=e, label="x"), over=inner)
    units = units_of(spec)
    assert (units.spec is not spec) is turned and units.kept == ()
    told = answered(units.spec)
    if turned:
        assert alike(told, answered(spec, DOLLAR_ROWS, IN_DOLLARS))
    else:
        assert told == [[1770.48]]


def test_a_figure_that_a_formula_turns_is_not_turned_below_it():
    by_hand = FigureFormula(op="/", left=FigureFormula(measure=0), right=FigureFormula(number=100))
    made_of = Measure(derive=Derived(op="formula", of=0, formula=by_hand), label="in dollars")
    spec = asked(TAKEN, made_of)
    units = units_of(spec)
    assert units.spec is spec and [labels for _, labels in units.kept] == [("sum taken",)]
    twice = FigureFormula(op="*", left=FigureFormula(measure=0), right=FigureFormula(number=2))
    made_of = Measure(derive=Derived(op="formula", of=0, formula=twice), label="twice")
    units = units_of(asked(TAKEN, made_of))
    assert answered(units.spec) == [[2277.48, 4554.96]]


# ---- the numbers a condition compares ------------------------------------------------------------


ROWS_OVER = asked(count(TILL), TAKEN, filters=[on("taken", ">=", "50000")])


def as_given(spec: QuerySpec) -> QuerySpec:
    """The same with 500 where it writes 50000: as the question says it."""
    return QuerySpec.model_validate_json(spec.model_dump_json().replace("50000", "500"))


@pytest.mark.parametrize(
    "spec",
    [
        ROWS_OVER,
        asked(count(TILL), filters=[on("taken", "in", ["50000"])]),
        asked(count(TILL), filters=[ConditionTree(any_of=[on("taken", "<", "50000"), RETURNED])]),
        asked(count(TILL, filters=[on("taken", ">", "50000")]), count(TILL)),
        asked(made(when(on("taken", ">=", "50000"), num(1), num(0)))),
        asked(
            count(TILL),
            filters=[
                ConditionTree(
                    compared=NumbersCompared(
                        expression=op("+", col("taken"), col("tip")), op=">", value=50000
                    )
                )
            ],
        ),
        asked(
            count(STORES),
            rows_in=[
                RowsIn(
                    table=TILL,
                    within="ever",
                    having=RowsHaving(aggregation="sum", column="taken", op=">=", value=50000),
                )
            ],
        ),
        asked(
            count(TILL),
            dimensions=[
                Dimension(
                    table=TILL,
                    label="size",
                    labels=Labels(
                        branches=[LabelBranch(when=on("taken", ">=", "50000"), label="large")],
                        otherwise="small",
                    ),
                )
            ],
        ),
        asked(
            outer("count", "d0"),
            over=InnerQuery(
                measures=[count(TILL)],
                dimensions=[by(TILL, "store_id")],
                filters=[on("taken", ">=", "50000")],
            ),
        ),
    ],
)
def test_a_number_compared_with_the_column_is_in_the_unit_it_is_kept_in(spec: QuerySpec):
    """Written so, it is as it is; written as the question says it, it is turned, and said."""
    right, wrote = units_of(spec, OVER_500), as_given(spec)
    assert right.compared == () and as_written(right.spec) == spec
    units = units_of(wrote, OVER_500)
    assert units.spec == right.spec and units.compared == ((MONEY, (("500", "50000"),)),)
    assert answered(units.spec) == answered(right.spec)
    # What the question does not say in either is as its writer wrote it.
    assert units_of(wrote, NONE).compared == () and as_written(units_of(wrote).spec) == wrote


@pytest.mark.parametrize(
    ("wrote", "question", "kept"),
    [
        # Said of the unit it is kept in, it is so many of those.
        ("500", "How many are over 500 cents?", "500"),
        ("500", "500센트 넘는 건 몇 건이야?", "500"),
        ("500", "500セントを超えるのは何件ですか", "500"),
        ("5", "How many are over 500 cents?", "500"),
        ("500", "500달러 넘는 건 몇 건이야?", "50000"),
        ("500", "500ドルを超えるのは何件ですか", "50000"),
        ("1200.50", "How many are over 1,200.50 dollars?", "120050"),
        ("1200000", "How many are over 1.2 million?", "120000000"),
        ("0", "How many are over 0 dollars?", "0"),
        # Of a year or a day it is none.
        ("2026", "How many were over 2026 dollars?", "202600"),
        ("80000", "How many are over 500 dollars, or over 800?", "80000"),
        ("800", "How many are over 500 dollars, or over 800?", "80000"),
        # The question says both: neither is known to be the other.
        ("500", "How many are over 500 dollars, and over 5?", "500"),
    ],
)
def test_the_questions_own_number_tells_in_which_unit_it_was_written(
    wrote: str, question: str, kept: str
):
    spec = asked(count(TILL), filters=[on("taken", ">", wrote)])
    units = units_of(spec, question)
    [now] = units.spec.filters
    assert isinstance(now, Condition) and now.value == kept
    was = wrote.rstrip("0") if "." in wrote else wrote
    assert [n for _, n in units.compared] == ([((was, kept),)] if wrote != kept else [])


def test_all_the_numbers_of_one_unit_are_in_the_one_that_one_of_them_tells():
    """Of "from 5 to 500 dollars" the 500 alone may be either."""
    between = [on("taken", ">=", "5"), on("taken", "<=", "500")]
    spec = asked(count(TILL), filters=between)
    units = units_of(spec, "How many are from 5 to 500 dollars?")
    assert [c.value for c in units.spec.filters] == ["500", "50000"]
    written = asked(count(TILL), filters=[on("taken", ">=", "500"), on("taken", "<=", "50000")])
    assert units_of(written, "How many are from 5 to 500 dollars?").spec is written
    # One of another unit is told by its own.
    view = known(MONEY, WEIGHTS)
    spec = asked(count(STOCK), filters=[on("weight", ">", "1.5", STOCK)])
    units = units_of(spec, "Which weigh over 1.5 kilograms?", view=view)
    assert [c.value for c in units.spec.filters] == ["1500"] and answered(units.spec) == [[0.0]]


@pytest.mark.parametrize(
    "spec",
    [
        asked(TAKEN, compare=[MeasureCompare(measure=0, op=">=", value=50000)], **BY_STORE),
        asked(outer("count"), filters=[on("m0", ">=", "50000", "over")], over=PER_STORE),
        asked(count(TILL), dimensions=[by(TILL, "taken", bins=[50000])]),
        asked(count(TILL), dimensions=[by(TILL, "taken", bins=[50000, 100000])]),
    ],
)
def test_a_number_compared_with_a_figure_is_in_the_unit_it_is_given_in(spec: QuerySpec):
    """Written as the column keeps it, it is turned the other way: 500 and not 50000."""
    units = units_of(spec, OVER_500)
    assert "50000" not in units.spec.model_dump_json() and units.turned
    in_dollars = QuerySpec.model_validate_json(
        spec.model_dump_json().replace("100000", "1000").replace("50000", "500")
    )
    assert units.spec == units_of(in_dollars, OVER_500).spec
    assert alike(answered(units.spec), answered(in_dollars, DOLLAR_ROWS, IN_DOLLARS))
    # The answer says what was turned, and nothing of a number that is as the question says it.
    assert units.compared == ()


def test_a_number_compared_with_a_figure_its_writer_turned_is_as_it_is():
    own = made(op("/", col("taken"), num(100)))
    spec = asked(own, compare=[MeasureCompare(measure=0, op=">=", value=500)], **BY_STORE)
    assert units_of(spec, OVER_500) == Units(spec)


def test_a_number_that_is_no_amount_of_the_column_is_as_it_is():
    several = asked(
        count(TILL),
        filters=[
            on("items", ">", "500"),
            on("state", "=", "500"),
            on("taken", "is not null", ""),
            ConditionTree(
                compared=NumbersCompared(
                    expression=op("/", col("taken"), num(100)), op=">", value=500
                )
            ),
            ConditionTree(
                compared=NumbersCompared(
                    expression=op("*", col("taken"), num(1.5)), op=">", value=500
                )
            ),
        ],
    )
    assert units_of(several, OVER_500) == Units(several)


# ---- asked for as it is kept ---------------------------------------------------------------------


def test_a_question_of_the_amounts_as_they_are_kept_is_answered_so_and_says_so():
    spec = asked(TAKEN, count(TILL), excluded_terms=[MONEY.id], filters=[on("taken", ">", "500")])
    units = units_of(spec, OVER_500)
    assert units.spec is spec and units.turned == () and units.compared == ()
    assert units.kept == ((MONEY, ("sum taken",)),)
    # Of one figure alone, the other is turned.
    one = asked(TAKEN.model_copy(update={"excluded_terms": [MONEY.id]}), TIPS)
    units = units_of(one)
    assert answered(units.spec) == [[227748.0, 19.0]]
    assert units.kept == ((MONEY, ("sum taken",)),)
    # The id of another rule sets nothing of this one aside.
    assert units_of(asked(TAKEN, excluded_terms=[WEIGHTS.id])).turned
    assert MONEY.id != WEIGHTS.id and MONEY.id.startswith(UNIT_ID)
    assert not MONEY.id.startswith(OUT_ID) and not any(c.isdigit() for c in MONEY.id)


def test_a_list_of_the_values_is_as_they_are_kept_and_says_so():
    spec = asked(Measure(table=TILL, aggregation="list", column="taken", label="each"))
    units = units_of(spec)
    assert units.spec is spec and units.kept == ((MONEY, ("each",)),)


# ---- a spec given again --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "spec",
    [
        # Its writer was told nothing of units: what it wrote may be in the one kept.
        asked(count(TILL), dimensions=[by(TILL, "taken", bins=[7, 500])]),
        asked(TAKEN, compare=[MeasureCompare(measure=0, op=">=", value=507)], **BY_STORE),
        asked(outer("count"), filters=[on("m0", ">=", "507", "over")], over=PER_STORE),
        asked(outer("count"), dimensions=[by("over", "m0", bins=[1, 507])], over=PER_STORE),
        asked(
            outer("count"),
            filters=[
                ConditionTree(
                    compared=NumbersCompared(
                        expression=op("+", col("m0", "over"), num(0)), op=">", value=7
                    )
                )
            ],
            over=PER_STORE,
        ),
        asked(
            Measure(
                table="over",
                aggregation="max",
                expression=op("*", col("m0", "over"), num(2)),
                label="x",
            ),
            over=PER_STORE,
        ),
    ],
)
def test_a_spec_kept_from_before_is_turned_only_where_nothing_of_its_own_is_beside(
    spec: QuerySpec,
):
    again = units_of(spec, NONE, before=True)
    assert again.turned == () and as_written(again.spec) == spec
    # Told of units it is in the one given, and once turned it says so itself.
    now = units_of(spec)
    assert now.turned and units_of(now.spec, NONE, before=True).spec == now.spec


def test_a_plain_figure_kept_from_before_is_turned_and_so_is_a_number_the_question_says():
    assert answered(units_of(asked(TAKEN), before=True).spec) == [[2277.48]]
    spec = asked(TAKEN, compare=[MeasureCompare(measure=0, op=">=", value=50000)], **BY_STORE)
    now, again = units_of(spec, OVER_500), units_of(spec, OVER_500, before=True)
    assert again.spec == now.spec and now.turned


# ---- by whose word -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("units", "turned"),
    [
        ([MONEY], {"taken", "tip"}),
        ([MONEY, unit("taken", document="other")], {"taken", "tip"}),
        # Of two that turn it otherwise, neither is taken.
        ([MONEY, unit("taken", by=10, document="other")], {"tip"}),
        ([MONEY, unit("taken", op="*", document="other")], {"tip"}),
        ([unit("taken", given=None)], set()),
        ([unit("taken", by=1)], set()),
        ([unit("taken", "gone", "state")], {"taken"}),
        ([unit("taken", table="shop.gone")], set()),
        ([], set()),
    ],
)
def test_a_column_is_turned_by_what_its_documents_say_as_one(
    units: Iterable[GivenUnit], turned: set[str]
):
    assert {c for _, c in carried(known(*units))} == turned


def test_a_rule_that_is_not_among_those_given_turns_nothing():
    read = IN_CENTS.model_copy()
    read._document_rules = [{"document": "x.md", "kind": "rule", "says": "."}]  # type: ignore[list-item]
    assert carried(read) == {} and shown_rules(read, [{"says": "."}]) == [{"says": "."}]


@pytest.mark.parametrize("language", ["en", "ko", "ja"])
def test_an_answer_says_what_was_turned_by_which_document_and_what_was_not(language: str):
    wrote = asked(
        TAKEN,
        Measure(table=TILL, aggregation="list", column="tip", label="tips"),
        filters=[on("taken", ">", "500")],
    )
    token = READER.set(language)
    try:
        said = notes(TOLD, units_of(wrote, OVER_500))
    finally:
        READER.reset(token)
    names = {"document": "book.md", "kept": CENTS[language], "given": DOLLARS[language]}
    assert [(n.code, n.params) for n in said] == [
        ("document.unit_given", {"columns": "Taken", "by": "\u00f7 100", **names}),
        ("document.unit_compared", {"said": "500", "number": "50000", **names}),
        ("document.unit_kept", {"figures": "tips", **names}),
    ]
    assert SHEETS.turned_by == "\u00d7 500"


def test_a_writer_is_shown_which_columns_of_a_rule_are_turned():
    view = known(MONEY, WEIGHTS)
    [first, money, weights] = shown_rules(view, [dict(r) for r in view._document_rules])
    assert first == {"document": "x.md", "kind": "rule", "says": "."}
    token = READER.set("ko")
    try:
        [_, korean, _] = shown_rules(view, [dict(r) for r in view._document_rules])
    finally:
        READER.reset(token)
    assert korean["kept_in"] == "센트 / cents" and korean["given_in"] == "달러 / dollars"
    assert money == korean | {"kept_in": money["kept_in"], "given_in": money["given_in"]}
    assert money["given_by_code"] == MONEY.id and money["turned_by"] == "\u00f7 100"
    assert money["columns"] == "shop.till.taken, shop.till.tip"
    # What it says stands last, as in the others.
    assert [*money][-1] == "says" and weights["columns"] == "shop.stock.weight"


def test_what_its_writer_lists_as_not_held_of_a_unit_is_held_by_code():
    quotes = [MONEY.unit.kept.quote, "Reports are in another.", "Closed stores are left out."]
    spec = asked(TAKEN, rules_unheld=quotes)
    assert held_by_code(TOLD, spec).rules_unheld == quotes[2:]
    assert held_by_code(IN_CENTS, spec) is spec and held_by_code(TOLD, asked(TAKEN)).measures


# ---- the numbers of a spec, as the question says them --------------------------------------------


def test_what_looks_for_the_questions_number_finds_it_in_the_unit_it_is_kept_in():
    assert numbers_given(TOLD, ROWS_OVER) == {500.0}
    assert numbers_given(IN_CENTS, ROWS_OVER) == frozenset()
    compared = asked(TAKEN, compare=[MeasureCompare(measure=0, op=">", value=50000)], **BY_STORE)
    assert numbers_given(TOLD, compared) == frozenset()  # a figure's is in the one given
    assert given_forms(TOLD, [(TILL, "items"), (TILL, "taken")], "50000") == ["500"]
    assert given_forms(TOLD, [(TILL, "taken")], Decimal("50050")) == ["500.5"]
    assert given_forms(TOLD, [(TILL, "taken")], 0) == []
    assert given_forms(TOLD, [(TILL, "taken")], "C") == []
    assert given_forms(IN_CENTS, [(TILL, "taken")], "50000") == []


# ---- in a plan -----------------------------------------------------------------------------------


def turn(*names: str, op: Any = "/", by: int = 100) -> GivenIn:
    return GivenIn(columns=[GivenColumn(table=TILL, column=n) for n in names], op=op, by=by)


@pytest.mark.parametrize(
    "kept, op, by, turned",
    [
        ("bigint", "/", 100, "* CAST('0.01' AS DECIMAL(3, 2))"),
        ("decimal(14,2)", "/", 1000, "* CAST('0.001' AS DECIMAL(4, 3))"),
        ("bigint", "/", 60, "/ NULLIF(CAST(60 AS DOUBLE), 0)"),
        ("double", "/", 1000, "/ NULLIF(CAST(1000 AS DOUBLE), 0)"),
        # The last scale a decimal of thirty-eight digits has room for beside a middle value's.
        ("decimal(38,35)", "/", 100, "* CAST('0.01' AS DECIMAL(3, 2))"),
        ("decimal(38,36)", "/", 100, "/ NULLIF(CAST(100 AS DOUBLE), 0)"),
        ("bigint", "*", 1000, "* 1000"),
    ],
)
def test_a_value_is_turned_exactly_where_a_decimal_holds_it_and_else_as_a_double(
    kept: str, op: Any, by: int, turned: str
):
    given = {"given_in": [turn("taken", op=op, by=by)]}
    spec = asked(total(TILL, "taken", "max").model_copy(update=given))
    assert turned in compile_plan(shop(kept), spec).sql


def test_minutes_are_given_in_hours_by_the_sixty_there_are_in_one():
    given = {"given_in": [turn("taken", by=60)]}
    longest = total(TILL, "taken", "max").model_copy(update=given)
    assert answered(asked(longest)) == [[2084.16667]]  # 125050 / 60


def test_an_average_of_values_turned_is_worked_out_in_doubles():
    """Trino's own average of a DECIMAL has the two places its cents have, and no more."""
    given = {"given_in": [turn("taken")]}
    sql = compile_plan(IN_CENTS, asked(total(TILL, "taken", "avg").model_copy(update=given))).sql
    assert """AVG(CAST((t0."taken" * CAST('0.01' AS DECIMAL(3, 2))) AS DOUBLE))""" in sql


def test_a_sum_worked_out_in_doubles_is_compared_by_the_digits_it_has():
    """Six minutes and twelve are 0.1 and 0.2 of an hour: 0.3, and not over it."""
    sales = [(n, 1, D(2031, 5, n), minutes, None, 1, "C") for n, minutes in ((1, 6), (2, 12))]
    hours = total(TILL, "taken").model_copy(update={"given_in": [turn("taken", by=60)]})
    for sign, found in ((">", []), (">=", [[1.0, 0.3]])):
        over = [MeasureCompare(measure=0, op=sign, value=0.3)]
        assert answered(asked(hours, compare=over, **BY_STORE), {TILL: sales, **OTHERS}) == found


@pytest.mark.parametrize(
    "m, given",
    [
        (count(TILL), [turn("taken")]),
        (total(TILL, "taken", "count"), [turn("taken")]),
        (total(TILL, "taken", "count_distinct"), [turn("taken")]),
        (Measure(table=TILL, aggregation="list", column="taken", label="x"), [turn("taken")]),
        (TIPS, [turn("taken")]),
        (TAKEN, [turn("taken"), turn("taken")]),
        (total(TILL, "state", "max"), [turn("state")]),
    ],
)
def test_a_figure_that_makes_no_number_of_the_column_is_given_in_no_unit(m: Measure, given: Any):
    """The code writes none of these: it is refused, never computed as if nothing was said."""
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(IN_CENTS, asked(m.model_copy(update={"given_in": given})))
    assert (refused.value.code, refused.value.params) == (
        "plan.unplanned",
        {"field": "measures[0].given_in"},
    )


@pytest.mark.parametrize(
    "d, code",
    [
        (by(TILL, "tip", given_in=turn("taken")), "plan.unplanned"),
        (by(TILL, "taken", given_in=turn("taken", "tip")), "plan.unplanned"),
        (by(TILL, "taken", fill=True, given_in=turn("taken")), "plan.unplanned"),
        (by(TILL, "day", time_grain="month", given_in=turn("day")), "plan.unplanned"),
        (by(TILL, "state", given_in=turn("state")), "dimension.bins"),
        (by(TILL, "taken", bins=[], given_in=turn("taken")), "dimension.bins"),
    ],
)
def test_a_breakdown_by_no_number_of_its_own_is_given_in_no_unit(d: Dimension, code: str):
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(IN_CENTS, asked(count(TILL), dimensions=[d]))
    assert refused.value.code == code
    if code == "plan.unplanned":
        assert refused.value.params == {"field": "dimensions[0].given_in"}


def test_a_median_past_what_a_decimal_holds_once_it_is_turned_is_refused():
    """Two middle values halved take a digit more than the thirty-eight their product has."""
    fine, product = shop("decimal(20,17)"), op("*", col("taken"), col("tip"))
    of_both = {"given_in": [turn("taken", "tip")]}
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(fine, asked(made(product, "median").model_copy(update=of_both)))
    assert refused.value.code == "expression.too_precise"
    assert refused.value.params == {"measure": "made", "scale": "39"}
    # As it is kept its median is one, and so is their sum in the other unit.
    compile_plan(fine, asked(made(product, "median")))
    compile_plan(fine, asked(made(product).model_copy(update=of_both)))


def test_a_model_writes_none_of_it():
    from pydantic import ValidationError

    turn = {"columns": [{"table": TILL, "column": "taken"}], "op": "/", "by": 100}
    figure = {"table": TILL, "aggregation": "sum", "column": "taken", "label": "x"}
    broken = {"table": TILL, "column": "taken", "label": "x", "given_in": turn}
    for spec in (
        {"answerable": True, "measures": [figure | {"given_in": [turn]}]},
        {"answerable": True, "measures": [figure], "dimensions": [broken]},
    ):
        assert QuerySpec.model_validate(spec).measures
        with pytest.raises(ValidationError, match="given_in is server-issued"):
            QuerySpec.model_validate(spec, context={"model": True})
    assert "given_in" not in str(QuerySpec.model_json_schema())
    assert "given_in" not in asked(TAKEN, **BY_STORE).model_dump_json()


def test_what_is_kept_of_an_answer_without_units_is_as_it_was():
    """No module that reads a spec sees a field it did not, where no document says so."""
    assert as_written(ROWS_OVER) is ROWS_OVER
    inner = units_of(asked(outer(), over=PER_STORE)).spec
    assert inner.over is not None and inner.over.measures[0].given_in
    assert as_written(inner) == asked(outer(), over=PER_STORE)
    assert kept_units.as_written(units_of(ROWS_OVER, OVER_500).spec) == ROWS_OVER
