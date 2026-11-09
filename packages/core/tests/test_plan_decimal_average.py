"""DECIMAL averages convert inputs without changing other aggregates or window bounds."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal

import pytest
import sqlglot
from sqlglot import exp
from test_query_semantics import MARKET, column, join, loaded, snapshot, table
from trino_duckdb import to_duckdb

from core.query.plan import compile_plan
from core.query.plan.errors import PlanBug
from core.query.plan.lower import lower
from core.query.plan.nodes import Combine, Meet, TimeSpine, walk
from core.query.spec import (
    Condition,
    Derived,
    Dimension,
    InnerQuery,
    Measure,
    Period,
    QuerySpec,
    RowsHaving,
    RowsIn,
)

TODAY = date(2026, 9, 27)
AMOUNTS = "d.amounts"


def amounts(kind="decimal(5,0)"):
    return table(
        AMOUNTS,
        [
            column("day", "date", "time"),
            column("member_id", "bigint", "identifier"),
            column("amount", kind, "measure"),
            column("kept", "string", "code", values=["Y", "N"]),
        ],
        earliest_date="2026-06-01",
        newest_date="2026-08-31",
    )


def measure(agg="avg", **fields):
    return Measure(table=AMOUNTS, aggregation=agg, column="amount", label=agg, **fields)


def written(knowledge, spec, rows, *, rewrite=True):
    result = compile_plan(knowledge, spec, today_is=TODAY, rewrite=rewrite)
    with loaded(knowledge, rows) as db:
        actual = db.execute(to_duckdb(result.sql)).fetchall()
    return result, actual


def averages(sql):
    return list(sqlglot.parse_one(sql, read="trino").find_all(exp.Avg))


def cast_input(average):
    return isinstance(average.this, exp.Cast) and average.this.to.this == exp.DataType.Type.DOUBLE


@pytest.mark.parametrize(
    ("kind", "values", "expected"),
    [
        ("decimal(5,0)", [Decimal(0), Decimal(1)], 0.5),
        ("DECIMAL ( 5 , 2 )", [Decimal("0.00"), Decimal("0.01")], 0.005),
        ("decimal(5,0)", [Decimal(-1), Decimal(0)], -0.5),
        ("decimal(5,0)", [Decimal(0), None, Decimal(1)], 0.5),
        ("decimal(5,0)", [None, None], None),
        ("decimal(5,0)", [Decimal(1), Decimal(0), Decimal(0)], 1 / 3),
        (
            "decimal(38,0)",
            [
                Decimal("10000000000000000000000000000000000001"),
                Decimal("-10000000000000000000000000000000000000"),
            ],
            0.0,
        ),
    ],
)
def test_decimal_average_converts_before_aggregating(kind, values, expected):
    known = snapshot([amounts(kind)])
    spec = QuerySpec(answerable=True, measures=[measure()])
    rows = {AMOUNTS: [(date(2026, 7, 1), 1, v, "Y") for v in values]}
    plan, result = written(known, spec, rows)
    assert result == [(expected,)]
    found = averages(plan.sql)
    assert len(found) == 1 and cast_input(found[0])


def test_grouped_and_conditional_averages_keep_nulls_and_other_measures():
    known = snapshot([amounts()])
    kept = Condition(table=AMOUNTS, column="kept", op="=", value="Y")
    spec = QuerySpec(
        answerable=True,
        measures=[measure("sum"), measure(filters=[kept])],
        dimensions=[Dimension(table=AMOUNTS, column="member_id", label="member")],
    )
    rows = {
        AMOUNTS: [
            (date(2026, 7, 1), 1, Decimal(0), "Y"),
            (date(2026, 7, 2), 1, Decimal(1), "Y"),
            (date(2026, 7, 3), 1, Decimal(9), "N"),
            (date(2026, 7, 1), 2, None, "Y"),
        ]
    }
    plan, result = written(known, spec, rows)
    assert sorted(result, key=lambda r: r[0]) == [(1, Decimal(10), 0.5), (2, None, None)]
    [average] = averages(plan.sql)
    assert cast_input(average) and isinstance(average.this.this, exp.Case)


def test_first_and_last_keep_the_value_on_the_chosen_row_even_when_null():
    """Sharing aggregate construction with AVG must not turn last into first or skip NULL."""
    known = snapshot([amounts()])
    spec = QuerySpec(
        answerable=True,
        measures=[measure("first", by="day"), measure("last", by="day")],
        dimensions=[Dimension(table=AMOUNTS, column="member_id", label="member")],
    )
    rows = {
        AMOUNTS: [
            (date(2026, 7, 3), 1, Decimal(7), "Y"),
            (date(2026, 7, 1), 1, None, "Y"),
            (date(2026, 7, 2), 1, Decimal(1), "Y"),
            (date(2026, 7, 1), 2, Decimal(2), "Y"),
            (date(2026, 7, 2), 2, None, "Y"),
            (None, 3, Decimal(99), "Y"),
            (date(2026, 7, 1), 3, Decimal(3), "Y"),
        ]
    }
    _, result = written(known, spec, rows)
    assert sorted(result, key=lambda row: row[0]) == [
        (1, None, Decimal(7)),
        (2, Decimal(2), None),
        (3, Decimal(3), Decimal(3)),
    ]


def test_population_having_uses_the_fraction_before_comparison():
    members = table(
        "d.members",
        [column("member_id", "bigint", "identifier")],
        role="dimension",
        key_columns=["member_id"],
        key_verified=True,
    )
    known = snapshot(
        [members, amounts()],
        [join(AMOUNTS, members.id, ("member_id", "member_id"))],
    )
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=members.id, aggregation="count", label="members")],
        rows_in=[
            RowsIn(
                table=AMOUNTS,
                within="ever",
                having=RowsHaving(aggregation="avg", column="amount", op=">", value=0.75),
            )
        ],
    )
    rows = {
        members.id: [(1,), (2,), (3,)],
        AMOUNTS: [
            (date(2026, 7, 1), 1, Decimal(0), "Y"),
            (date(2026, 7, 2), 1, Decimal(1), "Y"),
            (date(2026, 7, 1), 2, Decimal(1), "Y"),
            (date(2026, 7, 1), 3, None, "Y"),
        ],
    }
    plan, result = written(known, spec, rows)
    assert result == [(1,)]
    assert all(cast_input(a) for a in averages(plan.sql))


def test_average_over_inner_decimal_totals_converts_the_inner_output():
    known = snapshot([amounts()])
    spec = QuerySpec(
        answerable=True,
        over=InnerQuery(
            measures=[measure("sum")],
            dimensions=[Dimension(table=AMOUNTS, column="member_id", label="member")],
        ),
        measures=[Measure(table="over", aggregation="avg", column="m0", label="average")],
    )
    rows = {AMOUNTS: [(date(2026, 7, 1), i, Decimal(i), "Y") for i in (0, 1)]}
    plan, result = written(known, spec, rows)
    assert result == [(0.5,)]
    assert all(cast_input(a) for a in averages(plan.sql))


def test_conditional_average_over_inner_decimal_totals_converts_the_case():
    known = snapshot([amounts()])
    spec = QuerySpec(
        answerable=True,
        over=InnerQuery(
            measures=[measure("sum")],
            dimensions=[Dimension(table=AMOUNTS, column="member_id", label="member")],
        ),
        measures=[
            Measure(table="over", aggregation="avg", column="m0", label="all"),
            Measure(
                table="over",
                aggregation="avg",
                column="m0",
                label="small",
                filters=[Condition(table="over", column="m0", op="<", value="2")],
            ),
        ],
    )
    rows = {AMOUNTS: [(date(2026, 7, 1), i, Decimal(i), "Y") for i in (0, 1, 9)]}
    plan, result = written(known, spec, rows)
    assert result == [(10 / 3, 0.5)]
    found = averages(plan.sql)
    assert len(found) == 2 and all(cast_input(a) for a in found)
    assert any(isinstance(a.this.this, exp.Case) for a in found)


@pytest.mark.parametrize("rewrite", [False, True])
def test_moving_average_reads_decimal_outputs_of_combined_or_shared_scans(rewrite):
    known = snapshot([amounts()])
    spec = QuerySpec(
        answerable=True,
        measures=[
            measure("sum"),
            Measure(label="moving", derive=Derived(op="moving_average", of=0, periods=2)),
        ],
        dimensions=[Dimension(table=AMOUNTS, column="day", label="day", time_grain="day")],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 2)),
    )
    rows = {AMOUNTS: [(date(2026, 7, i + 1), 1, Decimal(i), "Y") for i in (0, 1)]}
    plan, result = written(known, spec, rows, rewrite=rewrite)
    assert result[-1] == (date(2026, 7, 2), Decimal(1), 0.5)
    assert all(cast_input(a) for a in averages(plan.sql))
    [spine] = [n for n in walk(plan.plan) if isinstance(n, TimeSpine)]
    assert isinstance(spine.input, Combine) is (not rewrite)


@pytest.mark.parametrize("fault", ["missing", "conflicting"])
def test_lowering_rejects_a_window_whose_input_has_no_unique_declared_type(fault):
    """A broken IR is a compiler bug, not an uncast average guessed from its values."""
    known = snapshot([amounts()])
    spec = QuerySpec(
        answerable=True,
        measures=[
            measure("sum"),
            Measure(label="moving", derive=Derived(op="moving_average", of=0, periods=2)),
        ],
        dimensions=[Dimension(table=AMOUNTS, column="day", label="day", time_grain="day")],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 2)),
    )
    plan = compile_plan(known, spec, today_is=TODAY).plan
    [spine] = [node for node in walk(plan) if isinstance(node, TimeSpine)]
    source = spine.input
    [figure] = [output for output in source.outputs if output.name == "m0"]
    outputs = (
        tuple(output for output in source.outputs if output is not figure)
        if fault == "missing"
        else (*source.outputs, replace(figure, sql_type="DOUBLE"))
    )
    broken = replace(spine, input=replace(source, outputs=outputs))

    def changed(node):
        return broken if node is spine else replace(node, input=changed(node.input))

    with pytest.raises(PlanBug) as caught:
        lower(changed(plan))
    assert caught.value.code == "bug.node"
    assert caught.value.params["node"] == "Window"


@pytest.mark.parametrize("ratio", [False, True])
def test_moving_average_follows_the_declared_meet_output(ratio):
    tables = [
        t.model_copy(
            update={
                "columns": [
                    c.model_copy(update={"type": "decimal(5,0)"}) if c.role == "measure" else c
                    for c in t.columns
                ],
                "earliest_date": "2026-06-01",
                "newest_date": "2026-08-31",
            }
        )
        for t in MARKET.tables
    ]
    known = MARKET.model_copy(update={"tables": tables})
    base = Measure(
        metric="g.purchases.revenue",
        label="total",
        divide_by="g.campaigns.spend" if ratio else None,
    )
    measures = [base]
    if not ratio:
        measures.append(Measure(metric="g.campaigns.spend", label="other"))
    measures.append(Measure(label="moving", derive=Derived(op="moving_average", of=0, periods=2)))
    spec = QuerySpec(
        answerable=True,
        measures=measures,
        dimensions=[
            Dimension(table="g.purchases", column="paid_on", label="month", time_grain="month")
        ],
        period=Period(start=date(2026, 7, 1), end=date(2026, 8, 31)),
    )
    rows = {
        "g.purchases": [("ads", date(2026, m, 1), Decimal(v)) for m, v in ((7, 0), (8, 1))],
        "g.campaigns": [("ads", datetime(2026, m, 1), Decimal(1)) for m in (7, 8)],
    }
    plan, result = written(known, spec, rows)
    assert any(isinstance(n, Meet) for n in walk(plan.plan))
    assert result[-1][-1] == 0.5
    assert all(cast_input(a) is (not ratio) for a in averages(plan.sql))


@pytest.mark.parametrize("kind", ["bigint", "double", "real"])
@pytest.mark.parametrize("shape", ["direct", "window", "over"])
def test_nondecimal_averages_keep_the_existing_uncast_input(kind, shape):
    known = snapshot([amounts(kind)])
    window = shape == "window"
    measures = [measure("sum" if window else "avg")]
    if window:
        measures.append(
            Measure(label="moving", derive=Derived(op="moving_average", of=0, periods=2))
        )
    spec = QuerySpec(
        answerable=True,
        measures=measures,
        dimensions=(
            [Dimension(table=AMOUNTS, column="day", label="day", time_grain="day")]
            if window
            else []
        ),
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 2)),
    )
    if shape == "over":
        spec = QuerySpec(
            answerable=True,
            over=InnerQuery(
                measures=[measure("sum")],
                dimensions=[Dimension(table=AMOUNTS, column="member_id", label="member")],
            ),
            measures=[Measure(table="over", aggregation="avg", column="m0", label="average")],
        )
    rows = {AMOUNTS: [(date(2026, 7, i + 1), i, i, "Y") for i in (0, 1)]}
    plan, result = written(known, spec, rows)
    assert result[-1][-1] == 0.5
    found = averages(plan.sql)
    assert found and all(not cast_input(a) for a in found)
