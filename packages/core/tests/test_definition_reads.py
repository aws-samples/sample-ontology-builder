"""The columns a question's numbers are made of (definition_choice): where a definition's formula is
looked for. A figure compared, or read by the outer question over an inner one, is read down to the
columns its value is of; one that is only shown is no formula of its column."""

from core.knowledge.model import MetricKnowledge
from core.query.definition_choice import _figure_reads, _inner_read, _query_reads
from core.query.spec import (
    ColumnRef,
    Derived,
    Dimension,
    Expression,
    InnerQuery,
    Measure,
    MeasureCompare,
    QuerySpec,
)
from packages.core.tests.test_query_semantics import column, snapshot, table

T = "d.sales"
KNOWN = snapshot(
    [
        table(
            T,
            [
                column("day", "date", "time"),
                column("shop", "string", "code"),
                column("amount", "double", "measure"),
                column("price", "double", "measure"),
                column("units", "bigint", "measure"),
            ],
        )
    ],
    metrics=[
        MetricKnowledge(
            id="d.sales.revenue",
            name="revenue",
            label="revenue",
            table=T,
            aggregation="sum",
            target_column="amount",
            time_column=None,
        ),
        MetricKnowledge(
            id="d.sales.rows",
            name="rows",
            label="rows",
            table=T,
            aggregation="count",
            target_column=None,
            time_column=None,
        ),
    ],
)
AMOUNT = Measure(table=T, aggregation="sum", column="amount", label="amount")
ROWS = Measure(table=T, aggregation="count", label="rows")
LAST = Measure(table=T, aggregation="last", column="units", by="day", label="last")
MADE = Measure(
    table=T,
    aggregation="sum",
    label="made",
    expression=Expression(
        op="*",
        left=Expression(column=ColumnRef(table=T, column="price")),
        right=Expression(column=ColumnRef(table=T, column="units")),
    ),
)


def derived(op: str, of: int, other: int | None = None) -> Measure:
    return Measure(label=op, derive=Derived(op=op, of=of, other=other))


def of(*names: str) -> set[tuple[str, str]]:
    return {(T, name) for name in names}


def test_a_figure_is_read_down_to_the_columns_its_value_is_of():
    assert _figure_reads(KNOWN, [AMOUNT], 0) == of("amount")
    assert _figure_reads(KNOWN, [ROWS], 0) == set()
    assert _figure_reads(KNOWN, [MADE], 0) == of("price", "units")
    # A row picked by an order: its value, and what puts the rows in order.
    assert _figure_reads(KNOWN, [LAST], 0) == of("units", "day")
    # Only the figure asked of.
    assert _figure_reads(KNOWN, [AMOUNT, MADE, LAST], 1) == of("price", "units")


def test_a_published_metric_is_read_as_the_column_it_is_of():
    revenue = Measure(metric="d.sales.revenue", label="revenue")
    assert _figure_reads(KNOWN, [revenue], 0) == of("amount")
    assert _figure_reads(KNOWN, [Measure(metric="d.sales.rows", label="rows")], 0) == set()
    # One no longer published reads nothing.
    assert _figure_reads(KNOWN, [Measure(metric="d.sales.gone", label="gone")], 0) == set()


def test_a_figure_made_of_others_is_of_all_they_are_of():
    measures = [AMOUNT, LAST, derived("ratio", 0, 1), MADE, derived("difference", 2, 3)]
    assert _figure_reads(KNOWN, measures, 2) == of("amount", "units", "day")
    assert _figure_reads(KNOWN, measures, 4) == of("amount", "units", "day", "price")


def test_a_figure_compared_is_read_and_one_only_shown_is_not():
    shown = QuerySpec(answerable=True, measures=[AMOUNT, ROWS])
    assert _query_reads(KNOWN, shown) == set()
    over = shown.model_copy(update={"compare": [MeasureCompare(measure=0, op=">", value=1)]})
    assert _query_reads(KNOWN, over) == of("amount")
    # The one on the other side of the sign too.
    beside = [MeasureCompare(measure=1, op=">", other=0)]
    assert _query_reads(KNOWN, shown.model_copy(update={"compare": beside})) == of("amount")


def test_an_inner_position_is_read_as_what_the_inner_query_makes_there():
    inner = InnerQuery(
        measures=[AMOUNT, ROWS, derived("ratio", 0, 1)],
        dimensions=[Dimension(table=T, column="shop", label="shop")],
    )
    assert _inner_read(KNOWN, inner, ("over", "m0")) == of("amount")
    assert _inner_read(KNOWN, inner, ("over", "m1")) == set()
    assert _inner_read(KNOWN, inner, ("over", "m2")) == of("amount")
    assert _inner_read(KNOWN, inner, ("over", "d0")) == of("shop")
    assert _inner_read(KNOWN, inner, ("over", "d1")) == set()
    assert _inner_read(KNOWN, inner, (T, "shop")) == of("shop")
