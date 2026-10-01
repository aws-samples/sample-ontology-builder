"""A sum, an average or a percentile is of numbers: Trino has none of text, a date or a
boolean (conformance/trino.json, sum.text … percentile.boolean: FUNCTION_NOT_FOUND), so
both compilers refuse one with a code, never write SQL the engine rejects (or, on
DuckDB, answers). Drawn by the oracle's coverage matrix: an outer figure over an inner
text value was planned, typed as text."""

import sys
from pathlib import Path

import pytest

from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.plan import PlanRefusal, compile_plan
from knoria_core.query.spec import Dimension, InnerQuery, Measure, MeasureCompare, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_resolve import SHOP, T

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
    with pytest.raises(CompileError):
        compile_spec(SHOP, spec)


@pytest.mark.parametrize("agg", ["sum", "avg", "median"])
def test_a_figure_of_numbers_over_an_inner_text_value_is_refused_by_both(agg):
    spec = _over(agg)
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(SHOP, spec, today_is=T)
    assert refused.value.code == "measure.not_number"
    with pytest.raises(CompileError):
        compile_spec(SHOP, spec)


@pytest.mark.parametrize("agg", ["min", "max", "count", "count_distinct"])
def test_the_figures_of_any_ordered_value_still_compile(agg):
    """A minimum, maximum or count of text is a question (Trino answers them alike)."""
    spec = _spec(agg, "status")
    assert compile_plan(SHOP, spec, today_is=T).sql
    assert compile_spec(SHOP, spec).sql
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
    with pytest.raises(CompileError):
        compile_spec(SHOP, spec)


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
    assert compile_spec(SHOP, spec).sql
