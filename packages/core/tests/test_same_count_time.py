"""A count that is a metric's own figure (a table's rows, or its one key's distinct values),
over a table of two dates, is read along that metric's date when the question names none
(2026-12-02: the DVD rentals' COUNT(DISTINCT rental_id) by genre was asked back "which of
rental_date, return_date", though 대여 건수 is read by rental_date)."""

import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table

from core.knowledge.model import MetricKnowledge
from core.query.plan import PlanRefusal, compile_plan
from core.query.spec import Measure, Period, QuerySpec

RENTAL = table(
    "dw.rental",
    [
        column("rental_id", "bigint", "identifier"),
        column("rental_date", "timestamp", "time"),
        column("return_date", "timestamp", "time"),
        column("staff_id", "bigint", "identifier"),
    ],
    key_columns=["rental_id"],
    key_verified=True,
)
TODAY = date(2026, 11, 15)
OCTOBER = Period(start=date(2026, 10, 1), end=date(2026, 10, 31))


def metric(time="rental_date", aggregation="count", target=None, **extra):
    return MetricKnowledge(
        id=f"rentals_{time}_{aggregation}", name="rentals", label="대여 건수", table=RENTAL.id,
        aggregation=aggregation, target_column=target, time_column=time, **extra,
    )  # fmt: skip


def counted(aggregation="count_distinct", target="rental_id", **extra):
    fields = {
        "answerable": True,
        "measures": [Measure(table=RENTAL.id, column=target, aggregation=aggregation, label="n")],
        "period": OCTOBER,
    }
    return QuerySpec(**(fields | extra))


def read_by(known, spec) -> str:
    sql = compile_plan(known, spec, today_is=TODAY).sql
    dates = [
        d for d in ("rental_date", "return_date") if f'"{d}" >=' in sql or f'"{d}" BETWEEN' in sql
    ]
    assert len(dates) == 1, sql
    return dates[0]


@pytest.mark.parametrize(
    "metric_kind", [("count", None), ("count_distinct", "rental_id")], ids=["rows", "key"]
)
@pytest.mark.parametrize(
    "asked", [("count_distinct", "rental_id"), ("count", None)], ids=["key", "rows"]
)
def test_a_count_of_a_metrics_own_figure_is_read_along_its_date(metric_kind, asked):
    known = snapshot([RENTAL], metrics=[metric(aggregation=metric_kind[0], target=metric_kind[1])])
    assert read_by(known, counted(*asked)) == "rental_date"


def test_a_date_the_question_names_is_read_before_the_metrics():
    known = snapshot([RENTAL], metrics=[metric()])
    from core.query.spec import ColumnRef

    on = ColumnRef(table=RENTAL.id, column="return_date")
    named = counted(period=OCTOBER.model_copy(update={"column": on}))
    assert read_by(known, named) == "return_date"


@pytest.mark.parametrize(
    "metrics",
    [
        [],
        [metric("rental_date"), metric("return_date")],
        [metric(filters=[{"column": "staff_id", "op": "=", "value": "1"}])],
        [metric(status="invalid")],
    ],
    ids=["no metric", "two dates", "a metric of a part", "not valid"],
)
def test_otherwise_the_two_dates_are_asked_back_as_before(metrics):
    known = snapshot([RENTAL], metrics=metrics)
    with pytest.raises(PlanRefusal) as caught:
        compile_plan(known, counted(), today_is=TODAY)
    assert caught.value.code == "time.ambiguous"


def test_a_count_of_another_column_is_no_metrics_figure():
    known = snapshot([RENTAL], metrics=[metric()])
    with pytest.raises(PlanRefusal) as caught:
        compile_plan(known, counted(target="staff_id"), today_is=TODAY)
    assert caught.value.code == "time.ambiguous"
