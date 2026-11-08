"""A sum, an average or a percentile is of numbers: Trino has none of text, a date or a
boolean (conformance/trino.json, sum.text … percentile.boolean: FUNCTION_NOT_FOUND), so
the compiler refuses one with a code, never writes SQL the engine rejects (or, on
DuckDB, answers). Drawn by the oracle's coverage matrix: an outer figure over an inner
text value was planned, typed as text."""

import sys
from decimal import Decimal, localcontext
from pathlib import Path

import pytest
from trino_duckdb import to_duckdb

from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.check import project_of
from core.query.plan.lower_values import typed
from core.query.spec import Condition, Dimension, InnerQuery, Measure, MeasureCompare, QuerySpec
from core.sqltree import number

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_resolve import SHOP, T
from test_query_semantics import column, compiled, loaded, snapshot, table

ORDERS = "dw.orders"
NOT_NUMBERS = [("status", "text"), ("ordered_on", "date")]


def _spec(agg: str, column: str) -> QuerySpec:
    return QuerySpec(
        answerable=True, measures=[Measure(table=ORDERS, aggregation=agg, column=column, label="x")]
    )


def _over(agg: str) -> QuerySpec:
    """Each user's latest status (text), then a figure over it."""
    inner = InnerQuery(
        measures=[Measure(table=ORDERS, aggregation="max", column="status", label="상태")],
        dimensions=[Dimension(table=ORDERS, column="user_id", label="대상")],
    )
    return QuerySpec(
        answerable=True,
        over=inner,
        measures=[Measure(table="over", aggregation=agg, column="m0", label="x")],
    )


@pytest.mark.parametrize("agg", ["sum", "avg", "median", "p90"])
@pytest.mark.parametrize(("column", "kind"), NOT_NUMBERS)
def test_a_figure_of_numbers_over_another_type_is_refused_by_both(agg, column, kind):
    spec = _spec(agg, column)
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(SHOP, spec, today_is=T)
    assert refused.value.code == "measure.not_number"
    with pytest.raises(PlanRefusal):
        compiled(SHOP, spec)


@pytest.mark.parametrize("agg", ["sum", "avg", "median"])
def test_a_figure_of_numbers_over_an_inner_text_value_is_refused_by_both(agg):
    spec = _over(agg)
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(SHOP, spec, today_is=T)
    assert refused.value.code == "measure.not_number"
    with pytest.raises(PlanRefusal):
        compiled(SHOP, spec)


@pytest.mark.parametrize("agg", ["min", "max", "count", "count_distinct"])
def test_the_figures_of_any_ordered_value_still_compile(agg):
    """A minimum, maximum or count of text is a question (Trino answers them alike)."""
    spec = _spec(agg, "status")
    assert compile_plan(SHOP, spec, today_is=T).sql
    assert compiled(SHOP, spec).sql
    assert compile_plan(SHOP, _over(agg if agg != "count" else "count_distinct"), today_is=T).sql


@pytest.mark.parametrize(("column", "kind"), NOT_NUMBERS)
def test_a_figure_not_a_number_is_compared_with_no_number_by_either(column, kind):
    """Trino compares no date, text or boolean with a number (conformance/trino.json:
    compare.*_number, TYPE_MISMATCH): the groups kept by such a line are refused."""
    spec = _spec("max", column).model_copy(
        update={
            "dimensions": [Dimension(table=ORDERS, column="user_id", label="대상")],
            "compare": [MeasureCompare(measure=0, op=">", value=2.0)],
        }
    )
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(SHOP, spec, today_is=T)
    assert refused.value.code == "compare.unlike"
    with pytest.raises(PlanRefusal):
        compiled(SHOP, spec)


def test_two_figures_of_one_kind_are_compared():
    """The latest order day against the latest shipping day: dates with dates."""
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table=ORDERS, aggregation="max", column="ordered_on", label="주문"),
            Measure(table=ORDERS, aggregation="max", column="shipped_on", label="출고"),
        ],
        dimensions=[Dimension(table=ORDERS, column="user_id", label="대상")],
        compare=[MeasureCompare(measure=0, op=">", other=1)],
    )
    assert compile_plan(SHOP, spec, today_is=T).sql
    assert compiled(SHOP, spec).sql


@pytest.mark.parametrize(
    ("kind", "value", "total", "output_type"),
    [
        ("decimal(5,2)", "600.00", "1200.00", "DECIMAL(38,2)"),
        ("DECIMAL ( 5 , 2 )", "-600.01", "-1200.02", "DECIMAL(38,2)"),
        ("decimal(5,5)", "0.60001", "1.20002", "DECIMAL(38,5)"),
        ("decimal(5)", "60000", "120000", "DECIMAL(38,0)"),
        ("decimal(38,18)", "0.000000000000000001", "0.000000000000000002", "DECIMAL(38,18)"),
        (
            "decimal(38,0)",
            "10000000000000000000000000000000000001",
            "20000000000000000000000000000000000002",
            "DECIMAL(38,0)",
        ),
    ],
)
@pytest.mark.parametrize("grouped", [False, True])
def test_decimal_sums_keep_the_scale_and_allow_totals_wider_than_the_inputs(
    kind, value, total, output_type, grouped
):
    amounts = table(
        "dw.amounts",
        [column("account", "bigint", "identifier"), column("amount", kind, "measure")],
    )
    knowledge = snapshot([amounts])
    measure = Measure(table=amounts.id, aggregation="sum", column="amount", label="total")
    spec = QuerySpec(
        answerable=True,
        measures=[measure],
        dimensions=(
            [Dimension(table=amounts.id, column="account", label="account")] if grouped else []
        ),
    )
    plan = compile_plan(knowledge, spec, today_is=T)
    assert project_of(plan.plan).outputs[-1].sql_type == output_type
    with loaded(knowledge, {amounts.id: [(1, Decimal(value)), (1, Decimal(value))]}) as db:
        result = db.sql(to_duckdb(plan.sql))
        assert str(result.types[-1]) == output_type
        assert result.fetchall() == [((1, Decimal(total)) if grouped else (Decimal(total),))]


@pytest.mark.parametrize(
    ("agg", "output_type"),
    [("min", "DECIMAL(5,2)"), ("max", "DECIMAL(5,2)"), ("avg", "DOUBLE"), ("count", "BIGINT")],
)
def test_decimal_aggregates_that_do_not_add_values_keep_their_own_result_type(agg, output_type):
    amounts = table("dw.amounts", [column("amount", "decimal(5,2)", "measure")])
    knowledge = snapshot([amounts])
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=amounts.id, aggregation=agg, column="amount", label="amount")],
    )
    plan = compile_plan(knowledge, spec, today_is=T)
    assert project_of(plan.plan).outputs[0].sql_type == output_type


def test_a_negative_decimal_filter_keeps_digits_beyond_the_python_decimal_context():
    amounts = table("dw.amounts", [column("amount", "decimal(38,18)", "measure")])
    knowledge = snapshot([amounts])
    threshold = "-9007199254740992.123456789012345672"
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=amounts.id, aggregation="count", label="count")],
        filters=[Condition(table=amounts.id, column="amount", op=">=", value=threshold)],
    )
    values = [
        Decimal("-9007199254740992.123456789012345673"),
        Decimal(threshold),
        Decimal("-9007199254740992.123456789012345671"),
    ]
    plan = compile_plan(knowledge, spec, today_is=T)
    with loaded(knowledge, {amounts.id: [(v,) for v in values]}) as db:
        assert db.sql(to_duckdb(plan.sql)).fetchall() == [(2,)]


@pytest.mark.parametrize(
    "threshold",
    [
        "-9.00719925474099212345678e15",
        "+9.00719925474099212345678E+15",
        "-900719925474099212345678e-8",
        "900719925474099212345678e-8",
    ],
)
@pytest.mark.parametrize("op", [">=", "<="])
def test_decimal_exponent_conditions_compare_the_exact_value(threshold, op):
    amounts = table("dw.amounts", [column("amount", "decimal(38,18)", "measure")])
    knowledge = snapshot([amounts])
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=amounts.id, aggregation="count", label="count")],
        filters=[Condition(table=amounts.id, column="amount", op=op, value=threshold)],
    )
    with localcontext() as context:
        context.prec = 50
        boundary, step = Decimal(threshold), Decimal("0.00000001")
        values = [boundary - step, boundary, boundary + step]
    plan = compile_plan(knowledge, spec, today_is=T)
    with loaded(knowledge, {amounts.id: [(v,) for v in values]}) as db:
        assert db.sql(to_duckdb(plan.sql)).fetchall() == [(2,)]


@pytest.mark.parametrize(
    ("kind", "value", "expected"),
    [
        ("decimal(38,18)", "-9.00719925474099212345678e15", "-9007199254740992.12345678"),
        ("decimal(38,18)", "+9.00719925474099212345678E+15", "9007199254740992.12345678"),
        ("decimal(38,38)", "1e-38", "0." + "0" * 37 + "1"),
        ("decimal(38)", "1e37", "1" + "0" * 37),
        ("decimal(5,2)", "1000e-3", "1"),
        ("decimal(38,18)", "-0e1000000000", "-0"),
        ("decimal(38,18)", "+0e-1000000000", "0"),
    ],
)
def test_decimal_literal_normalization_is_exact_and_independent_of_context(kind, value, expected):
    with localcontext() as context:
        context.prec = 2
        assert typed(kind, value).sql("trino") == expected


@pytest.mark.parametrize(
    "value",
    [
        "1e37",  # The column's 18 fractional places leave only 20 integer places.
        "-1e37",
        "1e1000000000",
        "-1e1000000000",
        "1e-1000000000",
        "-1e-1000000000",
        "1e999999999999999999999999999",
        "NaN",
        "Infinity",
    ],
)
def test_values_outside_the_common_decimal_range_keep_the_existing_bounded_literal(value):
    sql = typed("decimal(38,18)", value).sql("trino")
    assert sql == number(value).sql("trino")
    assert len(sql) < 100  # The exponent is never expanded into an allocation of zeroes.


@pytest.mark.parametrize(("threshold", "expected"), [("1e37", 0), ("-1e37", 3)])
def test_decimal_comparisons_outside_the_common_range_keep_running(threshold, expected):
    amounts = table("dw.amounts", [column("amount", "decimal(38,18)", "measure")])
    knowledge = snapshot([amounts])
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=amounts.id, aggregation="count", label="count")],
        filters=[Condition(table=amounts.id, column="amount", op=">=", value=threshold)],
    )
    plan = compile_plan(knowledge, spec, today_is=T)
    with loaded(knowledge, {amounts.id: [(Decimal(-1),), (Decimal(0),), (Decimal(1),)]}) as db:
        assert db.sql(to_duckdb(plan.sql)).fetchall() == [(expected,)]
