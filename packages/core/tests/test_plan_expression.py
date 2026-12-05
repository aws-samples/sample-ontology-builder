"""A number computed on each row (definition table measure.expression): columns of the counted
row and of its N:1 parents, numbers exact as written, a column's values read as numbers
(each one the column was measured to hold), + - * exact and / in DOUBLE (an integer
quotient never cut to its whole part, NULL where the divisor is 0), aggregated, compared,
sorted as any figure. Compiled and run on DuckDB as Trino runs it. Synthetic data."""

import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.knowledge.model import MetricKnowledge
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.expression import exact, held_values
from core.query.plan.resolve_tables import bound_column
from core.query.spec import Expression, Mapped, Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, join, loaded, snapshot, table

T = date(2026, 7, 31)
SESSIONS = table(
    "net.sessions",
    [
        column("session_id", "string", "identifier"),
        column("vpn", "string", "code", values=["Yes", "No", "Suspected"]),
        column("hops", "bigint", "measure"),
        column("cipher", "string", "code", values=["Standard", "Enhanced", "Custom", "None"]),
        column("pattern", "decimal(6,2)", "measure"),
        column("browsers", "integer", "measure"),
        column("note", "string", "attribute"),
        column("device_id", "string", "identifier"),
    ],
    key_columns=["session_id"],
    key_verified=True,
)
DEVICES = table(
    "net.devices",
    [
        column("device_id", "string", "identifier"),
        column("risk", "double", "measure"),
        column("owner_id", "string", "identifier"),
    ],
    role="dimension",
    key_columns=["device_id"],
    key_verified=True,
)
KNOWN = snapshot(
    [SESSIONS, DEVICES], [join("net.sessions", "net.devices", ("device_id", "device_id"))]
)
ROWS = {
    "net.sessions": [
        ("s1", "Yes", 10, "Standard", Decimal("12.50"), 30, "a", "d1"),
        ("s2", "Suspected", 25, "Custom", Decimal("3.25"), 7, "b", "d2"),
        ("s3", None, 40, None, None, 0, "c", None),
        ("s4", "No", 1, "Enhanced", Decimal("0.10"), 3, "d", "d1"),
    ],
    "net.devices": [("d1", 0.5, "u1"), ("d2", 0.25, "u2")],
}


def col(name: str, table_id: str = "net.sessions") -> dict:
    return {"column": {"table": table_id, "column": name}}


def num(value: float) -> dict:
    return {"number": value}


def op(o: str, left: dict, right: dict) -> dict:
    return {"op": o, "left": left, "right": right}


def mapped(name: str, numbers: dict[str, float], otherwise: float | None = 0) -> dict:
    return {
        "mapped": {
            "table": "net.sessions",
            "column": name,
            "numbers": [{"value": v, "number": n} for v, n in numbers.items()],
            "otherwise": otherwise,
        }
    }


# The protection level: VPN (Yes 1, Suspected 0.5, else 0) x 30 + hops x 2 + cipher
# (Standard 1, Enhanced 2, Custom 3, else 0) x 15 + pattern x 0.2 + browsers / 20.
LEVEL = op(
    "+",
    op(
        "+",
        op(
            "+",
            op("*", mapped("vpn", {"Yes": 1, "Suspected": 0.5}), num(30)),
            op("*", col("hops"), num(2)),
        ),
        op("*", mapped("cipher", {"Standard": 1, "Enhanced": 2, "Custom": 3}), num(15)),
    ),
    op("+", op("*", col("pattern"), num(0.2)), op("/", col("browsers"), num(20))),
)  # fmt: skip


def spec(*measures: dict, **extra) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, "measures": list(measures), **extra})


def figure(expression: dict, aggregation: str = "max", label: str = "level", **extra) -> dict:
    return {
        "table": "net.sessions",
        "aggregation": aggregation,
        "label": label,
        "expression": expression,
        **extra,
    }


BY_SESSION = [{"table": "net.sessions", "column": "session_id", "label": "session"}]


def answered(s: QuerySpec, known=KNOWN, rows=ROWS):
    planned = compile_plan(known, s, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(known, rows), planned.sql))
    return planned, [tuple(r) for r in got]


def test_a_formula_of_mapped_values_and_columns_is_each_row_s_number_and_kept_above_a_line():
    planned, got = answered(
        spec(
            figure(LEVEL),
            dimensions=BY_SESSION,
            compare=[{"measure": 0, "op": ">", "value": 50}],
            sort={"measure": 0},
        )
    )
    # s1: 30 + 20 + 15 + 2.5 + 1.5 = 69; s2: 15 + 50 + 45 + 0.65 + 0.35 = 111;
    # s3: no VPN and no cipher (else 0) + 80 + NULL pattern = NULL, never kept; s4: 2 + 30 +
    # 0.02 + 0.15 = 32.17, under the line.
    assert got == [("s2", 111.0), ("s1", 69.0)]
    codes = [n.code for n in planned.notes]
    assert codes.count("expression.mapped") == 2 and "expression.divided" in codes
    said = next(n for n in planned.notes if n.code == "measure.expression")
    assert "sessions.hops * 2" in said.text and "/ 20" in said.text


def test_exact_numbers_stay_exact_and_a_quotient_of_integers_is_never_cut():
    exact_sum = op("+", op("*", col("pattern"), num(0.2)), num(0.1))
    _, got = answered(spec(figure(exact_sum, "sum", "pattern")))
    # 2.5 + 0.65 + 0.02 = 3.17, three rows of a value, each + 0.1: 3.47 exactly.
    assert got == [(Decimal("3.470"),)]
    whole = op("/", col("browsers"), col("hops"))
    _, got = answered(spec(figure(whole, "sum", "ratio"), dimensions=BY_SESSION))
    assert dict(got) == {"s1": 3.0, "s2": 0.28, "s3": 0.0, "s4": 3.0}


def test_a_divisor_of_zero_leaves_the_row_without_a_number():
    over_zero = op("/", col("hops"), col("browsers"))
    _, got = answered(spec(figure(over_zero, "max", "q"), dimensions=BY_SESSION))
    assert dict(got)["s3"] is None


def test_a_mapped_column_with_no_number_for_the_others_leaves_them_out():
    vpn = mapped("vpn", {"Yes": 1, "Suspected": 0.5}, otherwise=None)
    planned, got = answered(spec(figure(vpn, "sum", "vpn")))
    assert got == [(Decimal("1.5"),)]
    assert "expression.mapped_unlisted" in [n.code for n in planned.notes]


def test_a_parent_s_number_is_read_through_its_many_to_one_join():
    risk = op("*", col("risk", "net.devices"), num(100))
    planned, got = answered(spec(figure(risk, "sum", "risk"), dimensions=BY_SESSION))
    assert dict(got) == {"s1": 50.0, "s2": 25.0, "s3": None, "s4": 50.0}
    assert 'JOIN "net"."devices"' in planned.sql


def test_numbers_are_the_decimals_written():
    assert exact(0.2) == Decimal("0.2") and exact(30.0) == Decimal(30) and exact(-0.0) == 0
    assert str(exact(1e-7)) == "1E-7"


def test_the_values_a_column_was_measured_to_hold():
    assert held_values(KNOWN, bound_column(SESSIONS, "vpn")) == ["Yes", "No", "Suspected"]
    assert held_values(KNOWN, bound_column(SESSIONS, "note")) is None


def test_a_node_is_one_thing_and_a_value_is_mapped_once():
    with pytest.raises(ValidationError):
        Expression.model_validate({"column": "net.sessions.hops", "number": 1})
    with pytest.raises(ValidationError):
        Expression.model_validate({"op": "+", "left": num(1)})
    with pytest.raises(ValidationError):
        Expression.model_validate({"number": 1, "left": num(1)})
    with pytest.raises(ValidationError):
        Mapped.model_validate(
            {
                "table": "net.sessions",
                "column": "vpn",
                "numbers": [{"value": "Yes", "number": 1}, {"value": "Yes", "number": 2}],
            }
        )
    deep = num(1)
    for _ in range(40):
        deep = op("+", deep, num(1))
    with pytest.raises(ValidationError):
        Expression.model_validate(deep)


def expression_refused() -> list[tuple[QuerySpec, object]]:
    """(spec, knowledge) each refused as the plan's (test_plan_check's every code)."""
    hops = MetricKnowledge(
        id="net.sessions.hops",
        name="hops",
        label="hops",
        table="net.sessions",
        aggregation="sum",
        target_column="hops",
        time_column=None,
    )
    metric = snapshot(
        [SESSIONS, DEVICES],
        [join("net.sessions", "net.devices", ("device_id", "device_id"))],
        metrics=[hops],
    )
    return [
        (spec(figure(mapped("vpn", {"Maybe": 1}))), KNOWN),  # expression.value_unheld
        (spec(figure(mapped("note", {"a": 1}))), KNOWN),  # expression.values_unmeasured
        (spec(figure(op("*", col("note"), num(2)))), KNOWN),  # expression.not_number
        (spec(figure(col("hops"), "count")), KNOWN),  # expression.aggregation
        (spec(figure(col("hops"), "sum", column="hops")), KNOWN),  # expression.fields
        (spec({"metric": "net.sessions.hops", "label": "x", "expression": col("hops")}), metric),
        (spec(figure(op("*", num(1e-30), num(1e-20)), "sum")), KNOWN),  # expression.too_precise
    ]


def test_each_expression_refusal_is_said_by_its_code():
    codes = []
    for s, known in expression_refused():
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(known, s, today_is=T)
        codes.append(refused.value.code)
    assert codes == [
        "expression.value_unheld",
        "expression.values_unmeasured",
        "expression.not_number",
        "expression.aggregation",
        "expression.fields",
        "expression.metric",
        "expression.too_precise",
    ]


def test_a_derived_figure_takes_no_expression_of_its_own():
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(
            KNOWN,
            spec(
                figure(col("hops"), "sum"),
                {"label": "d", "derive": {"op": "share", "of": 0}, "expression": col("browsers")},
            ),
            today_is=T,
        )
    assert refused.value.code == "derive.fields"
    # Its base's own expression written again is the same words twice, read once.
    again = {"label": "d", "derive": {"op": "share", "of": 0}, "expression": col("hops")}
    assert compile_plan(KNOWN, spec(figure(col("hops"), "sum"), again), today_is=T).sql


def test_measure_holds_its_expression_in_the_spec_s_identity():
    plain = Measure(table="net.sessions", aggregation="sum", column="hops", label="h")
    computed = Measure.model_validate(figure(col("hops"), "sum", "h"))
    assert plain.model_dump() != computed.model_dump()
