"""A number of the row brought to a multiple of a unit before anything is made of it
(definition table expression.rounded): each load's tax cut to the whole won and then added up,
each minute begun charged as a whole one. What is left over is dropped (down, toward zero),
counted as one more (up, away from zero), or whichever is nearer (half of one away from zero),
of the decimal the number stands for: a DOUBLE of 57.99999999999999 is 58, not 57. It is a
number of the row as any other: summed, averaged, compared, chosen by, of a parent's column,
within another. Compiled and run on DuckDB as Trino runs it. Synthetic data."""

import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import sqlglot
from pydantic import ValidationError
from sqlglot import exp

from core.query.document_calculation import _sides
from core.query.firewall import DataScope, Refused, guard_sql, source_columns, visible
from core.query.held import HeldDefinition
from core.query.intent import tool_spec
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.binding import misbound
from core.query.plan.bound import BoundRounded
from core.query.plan.expression import (
    as_written,
    bound_expression,
    brought_to,
    columns_of,
    kind_of,
)
from core.query.plan.held import canonical, minted, placed
from core.query.plan.render import formula_text
from core.query.plan.resolve import _trees
from core.query.row_scope import RowScope, restricted_sql, restrictions
from core.query.spec import (
    ROUND_UNIT_DIGITS,
    ROUND_UNIT_PLACES,
    ROUNDINGS_NESTED,
    ConditionTree,
    Expression,
    QuerySpec,
)
from core.query.value_mappings import spec_mappings

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, join, loaded, snapshot, table

T = date(2026, 7, 31)
LOADS = table(
    "wash.loads",
    [
        column("load_id", "string", "identifier"),
        column("shop_id", "string", "identifier"),
        column("kind", "string", "code", values=["quilt", "shirt"]),
        column("weight", "double", "measure"),
        column("price", "decimal(12,3)", "measure"),
        column("minutes", "bigint", "measure"),
    ],
    key_columns=["load_id"],
    key_verified=True,
)
SHOPS = table(
    "wash.shops",
    [
        column("shop_id", "string", "identifier"),
        column("rate", "decimal(4,3)", "measure"),
        column("town", "string", "attribute"),
    ],
    role="dimension",
    key_columns=["shop_id"],
    key_verified=True,
)
KNOWN = snapshot([LOADS, SHOPS], [join("wash.loads", "wash.shops", ("shop_id", "shop_id"))])
ROWS = {
    "wash.loads": [
        ("w1", "s1", "quilt", 1234.5, Decimal("1234.500"), 46),
        ("w2", "s1", "shirt", -1234.5, Decimal("-1234.500"), 45),
        ("w3", "s2", "quilt", 1200.0, Decimal("1200.000"), 1),
        ("w4", "s2", "shirt", 0.005, Decimal("0.005"), 0),
        ("w5", None, "shirt", None, None, None),
    ],
    "wash.shops": [("s1", Decimal("0.033"), "north"), ("s2", Decimal("0.125"), "south")],
}


def col(name: str, table_id: str = "wash.loads") -> dict:
    return {"column": {"table": table_id, "column": name}}


def num(value: float) -> dict:
    return {"number": value}


def op(o: str, left: dict, right: dict) -> dict:
    return {"op": o, "left": left, "right": right}


def rounded(e: dict, way: str = "down", unit: float | None = None) -> dict:
    return {"rounded": {"of": e, "way": way} | ({} if unit is None else {"unit": unit})}


def spec(*measures: dict, **extra) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, "measures": list(measures), **extra})


def figure(expression: dict, aggregation: str = "max", label: str = "charge", **extra) -> dict:
    return {
        "table": "wash.loads",
        "aggregation": aggregation,
        "label": label,
        "expression": expression,
        **extra,
    }


def compared(e: dict, o: str, value: float) -> dict:
    return {"compared": {"expression": e, "op": o, "value": value}}


COUNTED = {"table": "wash.loads", "aggregation": "count", "label": "loads"}
BY_LOAD = [{"table": "wash.loads", "column": "load_id", "label": "load"}]


def answered(s: QuerySpec, known=KNOWN, rows=ROWS):
    planned = compile_plan(known, s, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(known, rows), planned.sql))
    return planned, [tuple(r) for r in got]


def of_each(expression: dict, rows=ROWS) -> dict:
    """The expression's number on each load, as the decimal it is written."""
    got = answered(spec(figure(expression), dimensions=BY_LOAD), rows=rows)[1]
    return {load: None if n is None else Decimal(str(n)) for load, n in got}


def bound(e: dict, known=KNOWN):
    return bound_expression(known, "wash.loads", Expression.model_validate(e), "charge", "x")


# ---- what a number is brought to -----------------------------------------------------


@pytest.mark.parametrize(
    ("unit", "way", "w1", "w3", "w4"),
    [
        # 1234.5 (and as much below zero), 1200 and 0.005.
        (None, "down", "1234", "1200", "0"),
        (None, "up", "1235", "1200", "1"),
        (None, "nearest", "1235", "1200", "0"),
        (10, "down", "1230", "1200", "0"),
        (10, "up", "1240", "1200", "10"),
        (10, "nearest", "1230", "1200", "0"),
        (100, "down", "1200", "1200", "0"),
        (100, "up", "1300", "1200", "100"),
        (100, "nearest", "1200", "1200", "0"),
        (0.1, "down", "1234.5", "1200", "0"),
        (0.1, "up", "1234.5", "1200", "0.1"),
        (0.01, "down", "1234.5", "1200", "0"),
        (0.01, "up", "1234.5", "1200", "0.01"),
        (0.01, "nearest", "1234.5", "1200", "0.01"),
        # Units that cut no digits: every fifteen, every two and a half, every quarter of one.
        (15, "down", "1230", "1200", "0"),
        (15, "up", "1245", "1200", "15"),
        (15, "nearest", "1230", "1200", "0"),
        (2.5, "down", "1232.5", "1200", "0"),
        (2.5, "up", "1235", "1200", "2.5"),
        (2.5, "nearest", "1235", "1200", "0"),
        (0.25, "down", "1234.5", "1200", "0"),
        (0.25, "up", "1234.5", "1200", "0.25"),
        (20, "down", "1220", "1200", "0"),
        (20, "up", "1240", "1200", "20"),
    ],
)
@pytest.mark.parametrize("name", ["weight", "price"])
def test_the_multiple_of_the_unit_each_way(name, unit, way, w1, w3, w4):
    """The same of a DOUBLE and a DECIMAL; below zero as above it, turned about; none of none."""
    counted = of_each(rounded(col(name), way, unit))
    # The code's own computing of one it knows (a constant, a row made up to compare two).
    known = {
        load: None if n is None else brought_to(Decimal(str(n)), way, Decimal(str(unit or 1)))
        for load, *_, n, _, _ in ROWS["wash.loads"]
    }
    told = {"w1": w1, "w2": f"-{w1}", "w3": w3, "w4": w4}
    assert counted == known == {load: Decimal(n) for load, n in told.items()} | {"w5": None}


@pytest.mark.parametrize("unit", [1, 5])
def test_half_of_one_is_the_farther_from_zero(unit):
    """Not the even one: 0.5, 1.5 and 2.5 of a unit are one, two and three of it."""
    halves = [(f"w{i}", "s1", "quilt", unit * (i + 0.5), None, None) for i in range(3)]
    below = [(f"b{i}", "s1", "quilt", -unit * (i + 0.5), None, None) for i in range(3)]
    counted = of_each(
        rounded(col("weight"), "nearest", unit), {**ROWS, "wash.loads": halves + below}
    )
    assert counted == {
        f"{at}{i}": s * unit * (i + 1) for at, s in (("w", 1), ("b", -1)) for i in range(3)
    }


@pytest.mark.parametrize(
    ("e", "way", "unit", "is_"),
    [
        # What a DOUBLE holds of each: 57.99999999999999, 100.49999999999999, and past the
        # number by as little, 55.00000000000001 and 0.30000000000000004.
        (op("*", col("weight"), {"number": 0.29}), "down", 1, {"w1": 58}),
        (op("*", col("weight"), {"number": 1.1}), "up", 1, {"w2": 55}),
        (op("*", col("weight"), {"number": 1.005}), "nearest", 1, {"w3": 101}),
        (op("*", col("weight"), {"number": 0.1}), "up", 0.1, {"w4": Decimal("0.3")}),
        # A quotient of whole numbers: 7 / 7 and 3 / 4.
        (op("/", col("minutes"), col("minutes")), "down", 1, {"w1": 1}),
        (op("/", col("minutes"), {"number": 4}), "up", 1, {"w1": 2, "w2": 1}),
    ],
)
def test_it_is_of_the_decimal_the_number_stands_for(e, way, unit, is_):
    weights = (200.0, 50.0, 100.0, 3.0)
    of = [
        (f"w{i}", "s1", "quilt", weight, None, minutes)
        for i, (weight, minutes) in enumerate(zip(weights, (7, 3, 8, 9), strict=True), 1)
    ]
    counted = of_each(rounded(e, way, unit), {**ROWS, "wash.loads": of})
    assert {load: counted[load] for load in is_} == is_


def test_a_number_no_decimal_holds_has_none():
    """More digits than one holds, or no number at all: no value, as of a row of none."""
    held = {"w1": 1e25, "w2": 1e27, "w3": float("nan"), "w4": float("inf"), "w5": 1e-13}
    rows = {**ROWS, "wash.loads": [(k, "s1", "quilt", n, None, None) for k, n in held.items()]}
    got = of_each(rounded(col("weight"), "up"), rows)
    assert got == {"w1": Decimal(10**25), "w2": None, "w3": None, "w4": None, "w5": 0}
    for name, n in held.items():
        read = as_written(n)
        assert (None if read is None else brought_to(read, "up", Decimal(1))) == got[name]


# ---- a number of the row as any other ------------------------------------------------


def test_each_row_is_brought_to_it_and_then_they_are_added_up():
    """The tax of each load (its price at its shop's rate) cut to the whole won: 40 and as much
    below, 150 and 0 of 40.7385, -40.7385, 150 and 0.000625. Their sum cut is another number."""
    tax = op("*", col("price"), col("rate", "wash.shops"))
    some = [r for r in ROWS["wash.loads"] if r[0] != "w2"]
    asked = spec(
        figure(rounded(tax), "sum", "each cut"),
        figure(rounded(tax, "up"), "sum", "each begun"),
        figure(rounded(tax), "avg", "mean of each cut"),
        figure(rounded(tax), "min", "least"),
        figure(tax, "sum", "whole"),
    )
    _, [got] = answered(asked, rows={**ROWS, "wash.loads": some})
    assert got[:4] == (190, 192, pytest.approx(190 / 3), 0)
    assert float(got[4]) == pytest.approx(190.739125)


def test_only_the_rows_whose_number_brought_to_it_is_so_much():
    """Charged by every thirty minutes begun: 46 and 45 minutes are sixty."""
    begun = rounded(col("minutes"), "up", 30)
    planned, got = answered(spec(COUNTED, filters=[compared(begun, ">=", 60)]))
    assert got == [(2,)]
    said = {n.code: n.text for n in planned.notes}
    assert said["filter.tree"] == "[1] >= 60인 행만 셌습니다."
    assert (
        said["filter.rounded"] == "[1]은(는) loads.minutes을(를) 행마다 30 단위로 올림한 값입니다."
    )
    # The load of no minutes known is in neither, but in what is none of them.
    assert answered(spec(COUNTED, filters=[compared(begun, "<", 60)]))[1] == [(2,)]
    assert answered(spec(COUNTED, filters=[{"none_of": [compared(begun, ">=", 60)]}]))[1] == [(3,)]
    # As one figure's own rows, beside all.
    of_those = {**COUNTED, "label": "long", "filters": [compared(begun, ">=", 60)]}
    assert answered(spec(COUNTED, of_those))[1] == [(5, 2)]


def test_what_a_case_chooses_and_what_it_chooses_by():
    """A quilt by the whole ten of its price, a shirt of thirty minutes or more by the hour."""
    quilt = {"table": "wash.loads", "column": "kind", "op": "=", "value": "quilt"}
    long = compared(rounded(col("minutes"), "nearest", 30), ">=", 60)
    chosen = {
        "case": {
            "branches": [
                {"when": quilt, "then": rounded(col("price"), "down", 10)},
                {"when": long, "then": rounded(col("weight"), "up", 0.5)},
            ],
            "otherwise": num(0.25),
        }
    }
    # The second: 45 minutes are sixty of the nearest thirty (half of one).
    is_ = {"w1": 1230, "w2": Decimal("-1234.5"), "w3": 1200, "w4": Decimal("0.25")}
    assert of_each(chosen) == is_ | {"w5": Decimal("0.25")}
    planned, _ = answered(spec(figure(chosen)))
    said = [n.text for n in planned.notes if n.code == "expression.rounded"]
    assert said == [
        "charge: [2]은(는) loads.price을(를) 행마다 10 단위로 버림한 값입니다.",
        "charge: [3]은(는) loads.minutes을(를) 행마다 30 단위로 반올림한 값입니다.",
        "charge: [4]은(는) loads.weight을(를) 행마다 0.5 단위로 올림한 값입니다.",
    ]


def test_a_case_brought_to_a_unit_is_read_whole():
    """Each of its branches is a field of the spec the plan reads, and what is divided or read
    as a number in it is said as outside it."""
    quilt = {"table": "wash.loads", "column": "kind", "op": "=", "value": "quilt"}
    ones = {"table": "wash.loads", "column": "kind", "numbers": [{"value": "shirt", "number": 11}]}
    seventh = {"when": quilt, "then": op("/", col("price"), num(7))}
    chosen = {"case": {"branches": [seventh], "otherwise": {"mapped": ones}}}
    asked = spec(figure(rounded(chosen, "up", 10)), dimensions=BY_LOAD)
    planned, got = answered(asked)
    # 1234.5 and 1200 over seven are 176.4 and 171.4.
    assert dict(got) == {"w1": 180, "w2": 20, "w3": 180, "w4": 20, "w5": 20}
    assert _trees(asked) == ["measures[0].expression"]
    said = [n.code for n in planned.notes]
    assert {"expression.divided", "expression.mapped_unlisted", "expression.case"} <= set(said)


def test_one_within_another():
    """The charge of a load brought to the nearest won, and its tax of that cut to ten."""
    inner = rounded(op("*", col("price"), num(1.1)), "nearest")
    assert of_each(rounded(op("*", inner, num(0.1)), "down", 10)) == {
        # 1357.95 is 1358, its tenth 135.8; 1320 its tenth 132; 0.0055 none.
        "w1": 130, "w2": -130, "w3": 130, "w4": 0, "w5": None,
    }  # fmt: skip
    planned, _ = answered(spec(figure(rounded(op("*", inner, num(0.1)), "down", 10), "sum")))
    said = [n.text for n in planned.notes if n.code == "expression.rounded"]
    assert said == [
        "charge: [1]은(는) [2] * 0.1을(를) 행마다 10 단위로 버림한 값입니다.",
        "charge: [2]은(는) loads.price * 1.1을(를) 행마다 1 단위로 반올림한 값입니다.",
    ]


def test_of_the_groups_of_an_inner_query():
    """Each shop's price of all its loads cut to the whole ten (1230 of 1234.5, 1200 of
    1200.005), and those averaged: not 1217.2525 cut, nor each load's."""
    by_shop = {
        "measures": [figure(col("price"), "sum", "price")],
        "dimensions": [{"table": "wash.loads", "column": "shop_id", "label": "shop"}],
    }
    whole = figure(rounded(col("m0", "over"), "down", 10), "avg", "of a shop")
    some = [r for r in ROWS["wash.loads"] if r[0] != "w2"]
    asked = spec({**whole, "table": "over"}, over=by_shop)
    assert answered(asked, rows={**ROWS, "wash.loads": some})[1] == [(1215,)]


def test_it_is_a_decimal_of_the_unit_s_own_places():
    """In the SQL too: Trino keeps the twelve places of what it cuts, and two numbers of
    twelve multiplied are of more digits than a DECIMAL holds."""
    for name in ("weight", "price"):
        for unit, places in ((1, 0), (10, 0), (0.01, 2), (2.5, 1), (15, 0)):
            for way in ("down", "up", "nearest"):
                asked = spec(figure(rounded(col(name), way, unit)))
                sql = compile_plan(KNOWN, asked, today_is=T).sql
                most = sqlglot.parse_one(sql, read="trino").find(exp.Max)
                assert most is not None and isinstance(most.this, exp.Cast)
                assert most.this.to.sql("trino") == f"DECIMAL(38, {places})", (unit, way)


def test_two_of_them_multiplied_are_exact():
    of = [("w1", "s1", "quilt", 123456789012.0, None, None)]
    whole = rounded(col("weight"))
    got = of_each(op("*", whole, whole), {**ROWS, "wash.loads": of})
    assert got == {"w1": Decimal(123456789012) ** 2}


def test_what_is_cut_to_a_power_of_ten_is_written_once():
    """And one brought up twice, so that one within another stays short."""
    for unit in (None, 1, 10, 0.01):
        for way, times in (("down", 1), ("nearest", 1), ("up", 2)):
            asked = spec(figure(rounded(col("weight"), way, unit)))
            sql = compile_plan(KNOWN, asked, today_is=T).sql
            assert sql.count('"weight"') == times, (unit, way)


def test_the_sum_is_of_the_units_places_and_exact():
    """A DECIMAL of the unit's places, whatever the number in it was: no DOUBLE's sum."""
    thirds = [(f"w{i}", "s1", "quilt", 0.1, None, 1) for i in range(1000)]
    asked = spec(
        figure(rounded(col("weight"), "nearest", 0.1), "sum"), figure(col("weight"), "sum")
    )
    planned, [got] = answered(asked, rows={**ROWS, "wash.loads": thirds})
    assert got[0] == 100 and isinstance(got[0], Decimal)
    assert "Project outputs: m0 DECIMAL(38,1)" in planned.explain
    for unit, scale in ((1, 0), (10, 0), (0.25, 2), (0.001, 3), (2.5, 1)):
        for e in (col("weight"), col("price"), op("/", col("minutes"), num(3))):
            assert kind_of(bound(rounded(e, "up", unit)), "x") == ("decimal", scale)


# ---- what the answer says ------------------------------------------------------------


def test_the_formula_says_it_by_its_place_and_the_plan_s_tree_inline():
    e = op("+", rounded(col("price"), "down", 10), rounded(col("weight"), "nearest", 0.01))
    planned, _ = answered(spec(figure(e, "sum", "bill")))
    said = {n.code: n.text for n in planned.notes}
    assert said["measure.expression"] == "bill: 행마다 [1] + [2]을(를) 계산해 집계했습니다."
    assert formula_text(bound(e)) == (
        "round_down(loads.price, 10) + round_nearest(loads.weight, 0.01)"
    )
    assert "round_down(loads.price, 10)" in planned.explain


# ---- what it is written of -----------------------------------------------------------


@pytest.mark.parametrize(
    ("unit", "why"),
    [
        (0, "greater_than"),
        (-10, "greater_than"),
        (float("inf"), "finite_number"),
        (0.0000001, "rounded_unit"),
        (10.0**ROUND_UNIT_DIGITS, "rounded_unit"),
    ],
)
def test_a_unit_is_a_number_of_few_digits_above_zero(unit, why):
    with pytest.raises(ValidationError) as invalid:
        Expression.model_validate(rounded(col("weight"), "up", unit))
    assert [e["type"] for e in invalid.value.errors()] == [why]


def test_the_least_and_the_most_unit_there_is():
    least, most = 10.0**-ROUND_UNIT_PLACES, 10.0 ** (ROUND_UNIT_DIGITS - 1)
    of = [("w1", "s1", "quilt", 1.23456789, None, None), ("w2", "s1", "quilt", 3.5e12, None, None)]
    rows = {**ROWS, "wash.loads": of}
    assert of_each(rounded(col("weight"), "up", least), rows)["w1"] == Decimal("1.234568")
    assert of_each(rounded(col("weight"), "nearest", most), rows) == {"w1": 0, "w2": 4 * 10**12}


def test_so_many_one_within_another_and_no_more():
    def within(times: int) -> dict:
        e = col("weight")
        for i in range(times):
            e = rounded(op("+", e, num(1)), "down", 10**i)
        return e

    deepest = Expression.model_validate(within(ROUNDINGS_NESTED))
    assert deepest.roundings() == ROUNDINGS_NESTED
    # 1234.5 and one, cut to the whole; and one, to ten; to a hundred; to a thousand.
    assert of_each(within(ROUNDINGS_NESTED))["w1"] == 1000
    with pytest.raises(ValidationError) as invalid:
        Expression.model_validate(within(ROUNDINGS_NESTED + 1))
    assert [e["type"] for e in invalid.value.errors()] == ["rounded_nested"]
    # One beside another is not within it, however a case or its condition holds them.
    beside = op("+", within(ROUNDINGS_NESTED), within(ROUNDINGS_NESTED))
    assert Expression.model_validate(beside).roundings() == ROUNDINGS_NESTED
    by = {"when": compared(within(2), ">", 1), "then": within(3)}
    held = Expression.model_validate({"case": {"branches": [by]}})
    # The case; of its condition, two cut and one more each, and the number they begin with; of
    # what it gives, three.
    assert held.roundings() == 3 and held.size() == 1 + (2 * 3 + 1) + (3 * 3 + 1)
    by_its_condition = {"when": compared(within(3), ">", 1), "then": num(1)}
    assert Expression.model_validate({"case": {"branches": [by_its_condition]}}).roundings() == 3
    with pytest.raises(ValidationError):
        Expression.model_validate(rounded({"case": {"branches": [by | {"then": within(4)}]}}))


def test_what_an_expression_of_one_holds():
    e = Expression.model_validate(op("*", rounded(op("+", col("price"), num(1)), "up"), num(2)))
    # The product, what is brought up, the sum in it, its two, the number.
    assert e.size() == 6 and e.roundings() == 1
    assert e.columns() == [("wash.loads", "price")]
    assert [x.name for x in columns_of(bound(e.model_dump(exclude_defaults=True)))] == ["price"]
    # What is not said is not written: a spec as it was before there was one.
    assert "rounded" not in json.loads(Expression.model_validate(col("price")).model_dump_json())
    for more in ({"number": 1}, col("weight"), {"sqrt": col("weight")}):
        with pytest.raises(ValidationError) as invalid:
            Expression.model_validate(rounded(col("price")) | more)
        assert [x["type"] for x in invalid.value.errors()] == ["expression_node"]
    for bad in ({"way": "even"}, {"way": "down", "places": 2}, {}):
        with pytest.raises(ValidationError):
            Expression.model_validate({"rounded": {"of": col("price")} | bad})


@pytest.mark.parametrize("membership", [False, True])
def test_the_writer_is_always_shown_it(membership):
    schema = tool_spec(KNOWN, membership=membership)["toolSpec"]["inputSchema"]["json"]
    assert "rounded" in schema["$defs"]["Expression"]["properties"]
    assert set(schema["$defs"]["Rounded"]["properties"]) == {"of", "way", "unit"}


# ---- a definition that says it -------------------------------------------------------


def test_two_calculations_of_another_unit_or_way_are_two():
    of = lambda *x: canonical(Expression.model_validate(rounded(*x)))  # noqa: E731
    assert of(col("price")) == of(col("price"), "down", 1) == of(col("price"), "down", 1.0)
    others = [
        of(col("price"), "up"),
        of(col("price"), "nearest"),
        of(col("price"), "down", 10),
        of(col("weight")),
        canonical(Expression.model_validate(col("price"))),
    ]
    assert len({of(col("price")), *others}) == 6
    # What is added in it in another order is the same.
    one, other = op("+", col("price"), num(1)), op("+", num(1), col("price"))
    assert of(one) == of(other)


def test_the_calculation_a_document_gives_is_used_by_its_name():
    held = HeldDefinition(
        id="doc:charge00",
        term="Load charge",
        kind="figure",
        table="wash.loads",
        figure=Expression.model_validate(rounded(col("price"), "down", 10)),
        words="Load charge: the price of the load, below ten won dropped",
        whole=True,
    )
    written = placed(spec(figure({"definition": held.id}, "sum")), {held.id: held})
    assert not written.sent_back()
    [used] = written.spec.measures
    assert used.expression is not None and used.expression.held == held.tag()
    assert used.expression.model_copy(update={"held": None}) == held.figure
    assert answered(written.spec)[1] == [(1200,)]


def test_a_limit_told_of_one_way_and_written_the_other_is_said():
    """A definition held in parts (its words write a number more than it uses): charged by
    every thirty minutes begun, written cut to those gone by."""

    def long(way: str, unit: int = 30) -> dict:
        return compared(rounded(col("minutes"), way, unit), ">=", 60)

    told = minted(
        KNOWN,
        term="Long load",
        source="document:guide",
        words="a load of 60 minutes or more, every 30 minutes begun counted whole (form 7)",
        table="wash.loads",
        figure=None,
        condition=ConditionTree.model_validate(long("up")),
        others={},
    )
    assert told is not None and told.parts and not told.whole
    assert misbound(spec(COUNTED, filters=[long("up")]), [told]) == []
    [found] = misbound(spec(COUNTED, filters=[long("down")]), [told])
    assert found.told() == "round_up(minutes, 30) >= 60"
    assert found.written == "round_down(minutes, 30) >= 60"
    [found] = misbound(spec(COUNTED, filters=[long("up", 20)]), [told])
    assert found.written == "round_up(minutes, 20) >= 60"


def test_each_side_of_what_a_document_s_calculation_chooses_is_brought_to_it():
    """A case within one is read as each of its numbers, each still brought to the unit."""
    quilt = {"table": "wash.loads", "column": "kind", "op": "=", "value": "quilt"}
    chosen = {"case": {"branches": [{"when": quilt, "then": col("price")}], "otherwise": num(5)}}
    sides = _sides(Expression.model_validate(rounded(chosen, "up", 10)))
    assert [s.model_dump(exclude_defaults=True) for s in sides] == [
        Expression.model_validate(rounded(x, "up", 10)).model_dump(exclude_defaults=True)
        for x in (col("price"), num(5))
    ]


def test_a_value_s_number_within_one_is_still_looked_for_in_the_words():
    """The number a writer gives a value is checked wherever it is written (value_mappings)."""
    given = {
        "table": "wash.loads",
        "column": "kind",
        "numbers": [{"value": "quilt", "number": 3}, {"value": "shirt", "number": 1}],
    }
    asked = spec(figure(rounded(op("*", {"mapped": given}, col("price")), "up", 10), "sum"))
    [found] = spec_mappings(asked)
    assert (found.column, found.pairs) == ("kind", (("quilt", 3), ("shirt", 1)))
    # What it multiplies is the price, as outside a rounding.
    [bare] = spec_mappings(spec(figure(op("*", {"mapped": given}, col("price")), "sum")))
    assert found == bare and found.factor


# ---- what a person may not read --------------------------------------------------------


@pytest.mark.parametrize(
    ("hidden", "asked"),
    [
        ("wash.loads.price", spec(figure(rounded(col("price"))))),
        (
            "wash.shops.rate",
            spec(figure(rounded(op("*", col("weight"), col("rate", "wash.shops"))))),
        ),
        ("wash.loads.minutes", spec(COUNTED, filters=[compared(rounded(col("minutes")), ">", 5)])),
    ],
)
def test_a_column_kept_from_a_person_is_kept_from_what_is_made_of_it(hidden, asked):
    scope = DataScope(denied_columns=frozenset({hidden}))
    table_id, _, name = hidden.rpartition(".")
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(visible(KNOWN, scope), asked, today_is=T)
    assert refused.value.code == "column.unknown"
    assert refused.value.params == {"table": table_id, "column": name}
    # Nor does the SQL of another's plan run for them.
    sql, places = compile_plan(KNOWN, asked, today_is=T).sql, source_columns(KNOWN)
    with pytest.raises(Refused):
        guard_sql(sql, places, scope)
    others = DataScope(denied_columns=frozenset({"wash.loads.shop_id"}))
    if hidden != "wash.shops.rate":  # whose join reads the shop
        assert "wash.loads" in guard_sql(sql, places, others)


def test_it_is_of_the_rows_a_person_may_read():
    asked = spec(figure(rounded(col("price"), "up", 100), "sum"), COUNTED)
    assert answered(asked)[1] == [(1300 - 1300 + 1200 + 100, 5)]
    rows = (RowScope(values=frozenset({"s2"}), table="wash.shops", column="shop_id"),)
    sql = compile_plan(visible(KNOWN, DataScope(rows=rows)), asked, today_is=T).sql
    places = {t.id: (t.database, t.name) for t in KNOWN.tables}
    held = restricted_sql(sql, places, restrictions(KNOWN, rows)[0])
    assert _ran(loaded(KNOWN, ROWS), held) == [(1300, 2)]


# ---- what it is not made of ----------------------------------------------------------


def test_what_no_number_is_of_is_refused_in_it_as_outside_it():
    for e, code in (
        (col("load_id"), "expression.not_number"),
        (col("nothing"), "column.unknown"),
        (
            {"elapsed": {"start": col("price"), "end": {"today": True}, "unit": "day"}},
            "elapsed.not_time",
        ),
    ):
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(KNOWN, spec(figure(rounded(e))), today_is=T)
        assert refused.value.code == code


def test_a_column_reached_two_ways_is_refused_at_its_place():
    came = join("wash.loads", "wash.shops", ("from_id", "shop_id"))
    moved = LOADS.model_copy(
        update={"columns": [*LOADS.columns, column("from_id", "string", "identifier")]}
    )
    known = snapshot([moved, SHOPS], [*KNOWN.joins, came.model_copy(update={"id": "came_from"})])
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, spec(figure(rounded(col("rate", "wash.shops")))), today_is=T)
    assert refused.value.code == "path.ambiguous"
    assert refused.value.params["field"] == "measures[0].expression.rounded.of"


def test_the_bound_number_is_what_was_written():
    e = bound(rounded(col("price"), "nearest", 0.1))
    assert isinstance(e, BoundRounded)
    assert (e.way, e.unit, e.value) == ("nearest", Decimal("0.1"), bound(col("price")))
