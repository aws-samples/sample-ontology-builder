"""A figure the plan compiler computes in DOUBLE from exact numbers (decimals, integers) is
read back as the short decimal it stands for (exact_numbers.shown_in_double,
as_short_decimal), as the direct path shows one: the decimal the data's numbers make, not
the arithmetic's last binary digits. A third is the double the oracle computes, a figure of
a DOUBLE the data stores is shown as computed, a group's key as it is. BIRD-Interact s2
(2026-12-07): 15 of 677 rows of one answer showed 264.47499999999997 where the decimals make
264.475, so a reader rounding to 2 places read 264.47 for 264.48 (four answers so, of
decimals and of JSON's decimal text)."""

import math
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from trino_duckdb import to_duckdb

from core.query.exact_numbers import as_short_decimal, shown_in_double
from core.query.plan import answer_rows, compile_plan
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import TODAY, column, loaded, snapshot, table

READINGS = table(
    "dw.readings",
    [
        column("unit", "string", "identifier"),
        column("base", "decimal(5,2)", "measure"),
        column("extra", "decimal(4,2)", "measure"),
        column("drift", "double", "measure"),
        column("profile", "string", "attribute"),
    ],
)
KNOWN = snapshot([READINGS])
# base + extra / 20, a figure of decimals the compiler divides in DOUBLE.
SCORE = {
    "op": "+",
    "left": {"column": {"table": READINGS.id, "column": "base"}},
    "right": {
        "op": "/",
        "left": {"column": {"table": READINGS.id, "column": "extra"}},
        "right": {"number": 20},
    },
}
UNIT = {"table": READINGS.id, "column": "unit", "label": "unit"}
# 1.13 + 0.5 / 20 is 1.155; in DOUBLE, 1.1549999999999998.
ROW = ("u1", Decimal("1.13"), Decimal("0.5"), 0.0, "{}")


def _spec(**parts) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, **parts})


def _read(spec: QuerySpec, rows: list[tuple]) -> list[list]:
    plan = compile_plan(KNOWN, spec, today_is=TODAY)
    with loaded(KNOWN, {READINGS.id: rows}) as db:
        ran = [list(r) for r in db.sql(to_duckdb(plan.sql)).fetchall()]
    return sorted(answer_rows(plan, ran)[0], key=repr)


def _figure(agg: str, expression=SCORE) -> dict:
    return {"table": READINGS.id, "aggregation": agg, "expression": expression, "label": "s"}


def test_a_figure_computed_in_double_from_decimals_is_read_back_at_its_15_digits():
    assert 1.13 + 0.5 / 20 != 1.155
    assert _read(_spec(dimensions=[UNIT], measures=[_figure("max")]), [ROW]) == [["u1", 1.155]]
    for agg in ("sum", "avg"):
        assert _read(_spec(measures=[_figure(agg)]), [ROW]) == [[1.155]]


def test_how_far_apart_decimals_lie_is_read_back_at_its_15_digits():
    values = [Decimal("1.1"), Decimal("2.2")]
    rows = [(f"u{i}", v, 0, float(v), "{}") for i, v in enumerate(values)]
    figure = {"table": READINGS.id, "aggregation": "var_pop", "column": "base", "label": "v"}
    # 0.55 * 0.55; in DOUBLE the squares of how far each is come to a little more.
    average = (1.1 + 2.2) / 2
    in_double = ((1.1 - average) ** 2 + (2.2 - average) ** 2) / 2
    assert in_double != 0.3025
    assert _read(_spec(measures=[figure]), rows) == [[0.3025]]
    # Of a DOUBLE the data stores, as computed.
    of_doubles = {**figure, "column": "drift"}
    assert _read(_spec(measures=[of_doubles]), rows) == [[pytest.approx(0.3025, rel=1e-12)]]
    for of, exact in ((figure, True), (of_doubles, False)):
        plan = compile_plan(KNOWN, _spec(measures=[of]), today_is=TODAY)
        assert plan.double_digits == (frozenset({0}) if exact else frozenset())


def test_a_figure_of_a_double_the_data_stores_is_shown_as_computed():
    drift = {"table": READINGS.id, "aggregation": "sum", "column": "drift", "label": "d"}
    rows = [("u1", Decimal("1.13"), Decimal("0.5"), 0.1, "{}"), ("u2", 0, 0, 0.2, "{}")]
    assert 0.1 + 0.2 != 0.3
    assert _read(_spec(measures=[drift]), rows) == [[0.1 + 0.2]]
    # Beside a figure of exact numbers, each as its own.
    assert _read(_spec(measures=[drift, _figure("sum")]), rows) == [[0.1 + 0.2, 1.155]]


def test_a_number_json_text_holds_is_an_exact_number():
    # Its decimal text read as a DOUBLE (BIRD-Interact s2 crypto_9 and solar_6: a JSON
    # field's -5.125 shown -5.124999999999999 before).
    sql = (
        "SELECT TRY_CAST(json_extract_scalar(t.\"profile\", '$.a') AS DOUBLE) / 20 AS m0 "
        'FROM "dw"."readings" AS t'
    )
    assert shown_in_double(sql, {"dw.readings": {c.name: c.type for c in READINGS.columns}}) == {0}


def test_a_short_decimal_is_read_back_and_other_values_are_as_they_were():
    assert as_short_decimal("264.47499999999997") == "264.475"
    assert as_short_decimal("-5.124999999999999") == "-5.125"
    assert as_short_decimal(16.444999999999997) == 16.445
    # 13 digits its 15 write, read back; 14, a decimal that need not end there, kept.
    assert as_short_decimal(1.2345678901230004) == 1.234567890123
    for kept in ("264.475", "1.0E10", "NaN", "Infinity", "abc", None, "12"):
        assert as_short_decimal(kept) == kept
    for kept_float in (1 / 3, 2 / 3, 10 / 13, 1.2345678901234049, 1.2345678901234567e16):
        assert as_short_decimal(kept_float) == kept_float
    assert math.isnan(as_short_decimal(math.nan))


def test_a_third_of_decimals_is_the_double_the_oracle_computes():
    third = {
        "op": "/",
        "left": {"column": {"table": READINGS.id, "column": "base"}},
        "right": {"number": 3},
    }
    assert _read(_spec(measures=[_figure("max", third)]), [ROW]) == [[1.13 / 3]]


def test_a_figure_of_the_rows_two_numbers_choose_is_read_back_as_of_any():
    """What a condition compares at the digits a DOUBLE holds is no part of the figure shown."""

    def part(name: str) -> dict:
        column_ = {"column": {"table": READINGS.id, "column": name}}
        return {"op": "/", "left": column_, "right": {"number": 20}}

    chosen = {"compared": {"expression": part("base"), "op": ">", "other": part("extra")}}
    spec = _spec(measures=[{**_figure("max"), "filters": [chosen]}])
    plan = compile_plan(KNOWN, spec, today_is=TODAY)
    assert "FORMAT(" in plan.sql.upper() and plan.double_digits == frozenset({0})
    assert _read(spec, [ROW]) == [[1.155]]


def test_a_set_operation_s_output_is_read_back_so_only_where_each_branch_computes_it():
    columns = {"dw.readings": {c.name: c.type for c in READINGS.columns}}
    computed = 'SELECT t."base" / CAST(3 AS DOUBLE) AS m FROM "dw"."readings" AS t'
    stored = 'SELECT t."drift" AS m FROM "dw"."readings" AS t'
    assert shown_in_double(computed, columns) == {0}
    assert not shown_in_double(f"{computed} UNION ALL {stored}", columns)
    assert not shown_in_double("SELECT", columns)
