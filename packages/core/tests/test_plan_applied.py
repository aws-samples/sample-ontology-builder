"""A function of a number of the row (definition table expression.applied): its logarithm to
base e, 10 or 2, e to it, its size without its sign, it to a power written or of the row's own.
There is no number where the function has none (the logarithm of 0 or below, a root of a number
below 0, 0 to a power below 0) or comes past every DOUBLE: the row then counts as one of no
value, never as an infinity. It is a number of the row as any other: summed, averaged,
compared, chosen by, of a parent's column, within another. Compiled and run on DuckDB as Trino
runs it. Synthetic data."""

import itertools
import json
import math
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import sqlglot
from pydantic import ValidationError

from core.query.document_calculation import _MOST_SIDES, _sides
from core.query.firewall import DataScope, Refused, guard_sql, source_columns, visible
from core.query.held import HeldDefinition
from core.query.intent import tool_spec
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.binding import misbound
from core.query.plan.bound import BoundApplied, BoundNumber
from core.query.plan.expression import (
    MOST_POWER,
    bound_expression,
    columns_of,
    function_of,
    functions_of,
    kind_of,
    mapped_of,
)
from core.query.plan.held import canonical, minted, placed
from core.query.plan.render import formula_text
from core.query.row_scope import RowScope, restricted_sql, restrictions
from core.query.spec import MOST_NESTED, ConditionTree, Expression, QuerySpec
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
        column("pace", "double", "measure"),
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
        ("w1", "s1", "quilt", 1000.0, 2.0, Decimal("1000.000"), 8),
        ("w2", "s1", "shirt", -8.0, 3.0, Decimal("-8.000"), -8),
        ("w3", "s2", "quilt", 0.0, -1.0, Decimal("0.000"), 0),
        ("w4", "s2", "shirt", 2.5, 0.5, Decimal("2.500"), 1),
        ("w5", None, "shirt", None, None, None, None),
    ],
    "wash.shops": [("s1", Decimal("0.033"), "north"), ("s2", Decimal("0.000"), "south")],
}


def col(name: str, table_id: str = "wash.loads") -> dict:
    return {"column": {"table": table_id, "column": name}}


def num(value: float) -> dict:
    return {"number": value}


def op(o: str, left: dict, right: dict) -> dict:
    return {"op": o, "left": left, "right": right}


def of(name: str, e: dict, by: dict | None = None) -> dict:
    return {"applied": {"name": name, "of": e} | ({} if by is None else {"by": by})}


def spec(*measures: dict, **extra) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, "measures": list(measures), **extra})


def figure(expression: dict, aggregation: str = "max", label: str = "index", **extra) -> dict:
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
    """The expression's number on each load."""
    return dict(answered(spec(figure(expression), dimensions=BY_LOAD), rows=rows)[1])


def bound(e: dict, known=KNOWN):
    return bound_expression(known, "wash.loads", Expression.model_validate(e), "index", "x")


def canonical_of(e: dict):
    return canonical(Expression.model_validate(e))


# ---- what each comes to ----------------------------------------------------------------

NAN, INF = float("nan"), float("inf")
HAS_ONE = [
    ("ln", 1.0, None, 0.0),
    ("ln", math.e, None, 1.0),
    ("ln", 5e-324, None, math.log(5e-324)),
    ("log10", 1000.0, None, 3.0),
    ("log10", 0.001, None, -3.0),
    ("log2", 8.0, None, 3.0),
    ("log2", 0.5, None, -1.0),
    ("exp", 0.0, None, 1.0),
    ("exp", -1000.0, None, 0.0),
    ("exp", 709.0, None, math.exp(709)),
    ("exp", -INF, None, 0.0),
    ("abs", -8.5, None, 8.5),
    ("abs", 0.0, None, 0.0),
    ("power", 2.0, 10.0, 1024.0),
    ("power", -8.0, 3.0, -512.0),
    ("power", 4.0, 0.5, 2.0),
    ("power", 8.0, 1 / 3, 2.0),
    ("power", -8.0, -1.0, -0.125),
    ("power", 0.0, 0.0, 1.0),
    ("power", 0.0, 2.0, 0.0),
    ("power", 10.0, 308.0, 1e308),
    ("power", 10.0, -400.0, 0.0),
]
HAS_NONE = [
    ("ln", 0.0, None),
    ("ln", -1.0, None),
    ("log10", 0.0, None),
    ("log10", -1000.0, None),
    ("log2", 0.0, None),
    ("log2", -8.0, None),
    ("ln", NAN, None),
    ("ln", INF, None),
    ("exp", 1000.0, None),
    ("exp", INF, None),
    ("power", -8.0, 1 / 3),
    ("power", -8.0, 0.5),
    ("power", 0.0, -1.0),
    ("power", -0.0, -0.5),
    ("power", 10.0, 400.0),
    ("power", -10.0, 401.0),
    ("power", 1.0, NAN),
    ("power", NAN, 2.0),
]


def each_as_a_row(name: str, cases: list[tuple]) -> dict:
    """The function `name` of each case's numbers, each case a load of its own."""
    some = {f"w{i}": c for i, c in enumerate(cases) if c[0] == name}
    rows = [(k, "s1", "quilt", c[1], c[2], None, None) for k, c in some.items()]
    e = of(name, col("weight"), col("pace") if name == "power" else None)
    return {some[k][1:3]: v for k, v in of_each(e, {**ROWS, "wash.loads": rows}).items()}


@pytest.mark.parametrize("name", ["ln", "log10", "log2", "exp", "abs", "power"])
def test_each_function_of_a_number_that_has_one(name):
    told = {c[1:3]: c[3] for c in HAS_ONE if c[0] == name}
    counted = each_as_a_row(name, HAS_ONE)
    # The code's own computing of one it knows (a row made up to compare two).
    known = {x: function_of(name, [n for n in x if n is not None]) for x in told}
    assert counted == known == {at: pytest.approx(n, rel=1e-12) for at, n in told.items()}
    # A power of ten is exact, whichever way it is asked: 3, not 2.9999999999999996.
    if name == "log10":
        assert set(counted.values()) == {3, -3}


@pytest.mark.parametrize("name", ["ln", "log10", "log2", "exp", "power"])
def test_a_number_the_function_has_none_of_leaves_the_row_none(name):
    """Never -Infinity, Infinity or NaN: one such row and an average is one of them too."""
    counted = each_as_a_row(name, HAS_NONE)
    assert len(counted) >= 2 and set(counted.values()) == {None}
    for x, by in counted:
        if by is None or math.isfinite(by):  # 1 to NaN is 1 to the code's own computing
            assert function_of(name, [x] if by is None else [x, by]) is None
    assert function_of(name, [None] if name != "power" else [2.0, None]) is None


def test_an_average_is_over_the_rows_that_have_one():
    """1000 and 2.5 of 1000, -8, 0, 2.5 and none."""
    asked = spec(
        figure(of("ln", col("weight")), "avg", "mean"),
        figure(of("ln", col("weight")), "sum", "all"),
        figure(of("log10", col("price")), "min", "least"),
        figure(of("power", col("minutes"), num(0.5)), "median", "middle root"),
        COUNTED,
    )
    _, [got] = answered(asked)
    both = math.log(1000) + math.log(2.5)
    least = pytest.approx(math.log10(2.5))
    assert got == (pytest.approx(both / 2), pytest.approx(both), least, 1, 5)  # of 8**.5, 0, 1


LOG_OF_LOG = math.log2(math.log10(2.5))


@pytest.mark.parametrize(
    ("e", "are"),
    [
        # Of a DECIMAL, of a whole number, of a sum of them; of one written, below 0 too.
        (of("ln", col("price")), {"w1": math.log(1000), "w4": math.log(2.5)}),
        (of("log2", col("minutes")), {"w1": 3, "w4": 0}),
        (of("log2", op("+", col("minutes"), num(1))), {"w1": math.log2(9), "w3": 0, "w4": 1}),
        (of("power", num(10), col("pace")), {"w1": 100, "w2": 1000, "w3": 0.1, "w4": 10**0.5}),
        (of("power", num(-2), col("minutes")), {"w1": 256, "w2": 1 / 256, "w3": 1, "w4": -2}),
        (of("power", col("minutes"), num(-2)), {"w1": 1 / 64, "w2": 1 / 64, "w4": 1}),
        # Of one another: none where the one inside has none.
        (of("log2", of("log10", col("weight"))), {"w1": math.log2(3), "w4": LOG_OF_LOG}),
        (of("exp", of("ln", col("weight"))), {"w1": 1000, "w4": 2.5}),
        # And where it comes to none of what the one inside gives: the logarithm of a number
        # below 0, a number past every DOUBLE.
        (of("ln", op("-", of("log10", col("weight")), num(1))), {"w1": math.log(2)}),
        (of("exp", op("*", of("ln", col("weight")), num(110))), {"w4": 2.5**110}),
        (of("log2", of("abs", col("minutes"))), {"w1": 3, "w2": 3, "w4": 0}),
        (of("abs", of("log10", col("weight"))), {"w1": 3, "w4": math.log10(2.5)}),
        ({"sqrt": of("log10", col("weight"))}, {"w1": 3**0.5, "w4": math.log10(2.5) ** 0.5}),
        (
            {"rounded": {"of": of("log10", col("weight")), "way": "up", "unit": 0.1}},
            {"w1": 3, "w4": 0.4},
        ),
    ],
)  # fmt: skip
def test_it_is_of_any_number_of_the_row_and_of_another(e, are):
    counted = {load: None if n is None else float(n) for load, n in of_each(e).items()}
    assert counted == {f"w{i}": None for i in range(1, 6)} | {
        load: pytest.approx(n) for load, n in are.items()
    }


# ---- a number of the row as any other --------------------------------------------------


def test_a_row_of_none_is_on_neither_side_of_a_limit():
    log = of("ln", col("weight"))
    for o, loads in ((">", ["w1"]), ("<=", ["w4"]), ("!=", ["w1", "w4"])):
        asked = spec(COUNTED, filters=[compared(log, o, 1)], dimensions=BY_LOAD)
        assert sorted(answered(asked)[1]) == [(load, 1) for load in loads]
    # A number held against another of the row.
    other = {"compared": {"expression": log, "op": "<", "other": col("pace")}}
    assert answered(spec(COUNTED, filters=[other]))[1] == [(0,)]


def test_what_a_case_chooses_and_what_it_chooses_by():
    log = of("log10", col("weight"))
    chosen = {
        "case": {
            "branches": [{"when": compared(log, ">=", 1), "then": log}],
            "otherwise": of("abs", col("minutes")),
        }
    }
    assert of_each(chosen) == {"w1": 3, "w2": 8, "w3": 0, "w4": 1, "w5": None}
    # And the choice put through one.
    assert of_each(of("log2", chosen)) == {
        "w1": pytest.approx(math.log2(3)), "w2": 3, "w3": None, "w4": 0, "w5": None,
    }  # fmt: skip


def test_of_a_parent_s_number():
    """The rate of the shop of each load: 0.033 and 0."""
    log = of("ln", col("rate", "wash.shops"))
    planned, [got] = answered(spec(figure(log, "avg"), figure(log, "sum", "both")))
    one = math.log(0.033)
    assert got == (pytest.approx(one), pytest.approx(2 * one))
    assert planned.sql.count(" JOIN ") == 1
    by_rate = of("power", col("weight"), col("rate", "wash.shops"))
    assert of_each(by_rate) == {
        "w1": pytest.approx(1000**0.033), "w2": None, "w3": 1, "w4": 1, "w5": None,
    }  # fmt: skip


def test_of_the_groups_of_an_inner_query():
    """The logarithm of each shop's weight, averaged over the shops: 992 and 2.5."""
    each = {"table": "wash.loads", "aggregation": "sum", "column": "weight", "label": "weight"}
    by = {"table": "wash.loads", "column": "shop_id", "label": "shop"}
    log = of("log10", {"column": {"table": "over", "column": "m0"}})
    asked = {
        "over": {"measures": [each], "dimensions": [by]},
        "measures": [{"table": "over", "aggregation": "avg", "label": "mean", "expression": log}],
    }
    [(got,)] = answered(QuerySpec.model_validate({"answerable": True, **asked}))[1]
    assert got == pytest.approx((math.log10(992) + math.log10(2.5)) / 2)


# ---- the SQL ---------------------------------------------------------------------------


def functions_in(sql: str) -> list[str]:
    """The functions `sql` calls by name, in the order they are written."""
    calls = sqlglot.tokenize(sql, read="trino")
    at = ("LN", "LOG10", "LOG2", "LOG", "EXP", "POWER", "ABS")
    return [t.text.upper() for t in calls if t.text.upper() in at]


def test_a_logarithm_to_base_ten_is_written_by_its_name():
    """LOG(10, x) is one natural logarithm divided by another on Trino, and 1000 is then
    2.9999999999999996: a load at three is short of it."""
    planned, got = answered(spec(COUNTED, filters=[compared(of("log10", col("weight")), ">=", 3)]))
    assert got == [(1,)] and set(functions_in(planned.sql)) == {"LOG10"}
    assert "LOG(10" not in planned.sql.replace(" ", "")


def test_its_kind_and_the_type_the_sql_gives_it():
    """A number without its sign stays exact, a DECIMAL of its places; every other is a
    DOUBLE, of a DECIMAL or a whole number read as one."""
    for e, kind in (
        (of("abs", col("price")), ("decimal", 3)),
        (of("abs", col("minutes")), ("integer", 0)),
        (of("abs", of("ln", col("price"))), ("double", 0)),
        (of("ln", col("price")), ("double", 0)),
        (of("power", col("minutes"), num(3)), ("double", 0)),
        (op("*", of("abs", col("price")), num(0.1)), ("decimal", 4)),
    ):
        assert kind_of(bound(e), "index") == kind, e
    [(total, root)] = answered(
        spec(
            figure(of("abs", col("price")), "sum"),
            figure(of("power", col("price"), num(0.5)), "sum", "root"),
        )
    )[1]
    assert total == Decimal("1010.500") and isinstance(total, Decimal)
    assert root == pytest.approx(1000**0.5 + 2.5**0.5) and isinstance(root, float)
    # A DOUBLE is read as it is, and what is none as one.
    sql = compile_plan(KNOWN, spec(figure(of("ln", col("weight")))), today_is=T).sql
    assert 'LN(t0."weight")' in sql
    sql = compile_plan(KNOWN, spec(figure(of("ln", col("price")))), today_is=T).sql
    assert 'LN(CAST(t0."price" AS DOUBLE))' in sql
    # Without its sign a number is no DOUBLE on the way: a DECIMAL of more places than one
    # holds would come back another.
    sql = compile_plan(KNOWN, spec(figure(of("abs", col("price")))), today_is=T).sql
    assert 'ABS(t0."price")' in sql and "IS_FINITE" not in sql.upper()


def within(times: int) -> dict:
    """So many functions one within another, each of the one before and one more."""
    e = col("weight")
    for i in range(times):
        e = of("exp" if i % 2 else "ln", op("+", e, num(i % 2 - 1)))
    return e


def test_so_many_one_within_another_and_no_more():
    """Each is asked for twice, is it a number and it: of one of another of another, that would
    be twice and twice again. The one inside is written once, however many there are."""
    lengths = [
        len(compile_plan(KNOWN, spec(figure(within(n))), today_is=T).sql)
        for n in range(1, MOST_NESTED + 1)
    ]
    more = [b - a for a, b in itertools.pairwise(lengths)]
    assert max(more) < 1.2 * min(more)
    deepest = compile_plan(KNOWN, spec(figure(within(MOST_NESTED))), today_is=T).sql
    assert deepest.count('"weight"') == 2
    # Less one and its logarithm, e to it; again: as heavy less two, of those above that.
    assert of_each(of("exp", of("ln", of("exp", of("ln", col("weight")))))) == {
        "w1": pytest.approx(1000), "w2": None, "w3": None, "w4": pytest.approx(2.5), "w5": None,
    }  # fmt: skip
    assert Expression.model_validate(within(MOST_NESTED)).nested() == MOST_NESTED
    with pytest.raises(ValidationError) as invalid:
        Expression.model_validate(within(MOST_NESTED + 1))
    assert [x["type"] for x in invalid.value.errors()] == ["applied_nested"]
    # A rounding is one of them, and a power's exponent holds them as its number does.
    cut = {"rounded": {"of": within(MOST_NESTED), "way": "up"}}
    by = of("power", num(2), within(MOST_NESTED))
    for one_more, kind in ((cut, "rounded_nested"), (by, "applied_nested")):
        with pytest.raises(ValidationError) as invalid:
            Expression.model_validate(one_more)
        assert [x["type"] for x in invalid.value.errors()] == [kind]
    # One beside another is not within it; a number without its sign is no more SQL than it.
    beside = op("+", within(MOST_NESTED), of("abs", within(MOST_NESTED)))
    assert Expression.model_validate(beside).nested() == MOST_NESTED


# ---- what the answer says --------------------------------------------------------------


def test_the_answer_says_the_function_and_that_a_row_may_have_none():
    e = op("+", of("ln", col("weight")), of("power", of("abs", col("pace")), num(0.3)))
    planned, _ = answered(spec(figure(e, "avg")))
    said = [(n.code, n.text) for n in planned.notes if n.code.startswith(("expr", "measure.expr"))]
    assert said == [
        (
            "measure.expression",
            "index: 행마다 ln(loads.weight) + power(abs(loads.pace), 0.3)을(를) 계산해 "
            "집계했습니다.",
        ),
        *(
            (
                "expression.undefined",
                f"index: {name} 값이 정해지지 않는 행은 값이 없는 것으로 보았습니다.",
            )
            for name in ("ln", "power")
        ),
    ]
    assert "ln(loads.weight)" in planned.explain
    # Said once of the same function; of a number without its sign there is nothing to say.
    twice = op("-", of("ln", col("weight")), of("ln", col("pace")))
    codes = [n.code for n in answered(spec(figure(twice)))[0].notes]
    assert codes.count("expression.undefined") == 1
    codes = [n.code for n in answered(spec(figure(of("abs", col("weight")))))[0].notes]
    assert "measure.expression" in codes and "expression.undefined" not in codes


def test_the_formula_writes_each_by_its_name():
    for e, text in (
        (of("log10", op("+", col("price"), num(1))), "log10(loads.price + 1)"),
        (of("exp", op("*", num(-1), col("pace"))), "exp(-1 * loads.pace)"),
        (of("power", col("weight"), col("pace")), "power(loads.weight, loads.pace)"),
        (op("*", of("log2", col("weight")), num(2)), "log2(loads.weight) * 2"),
    ):
        assert formula_text(bound(e)) == text


# ---- what it is written of --------------------------------------------------------------


def test_what_an_expression_of_one_holds():
    e = Expression.model_validate(
        op("*", of("power", op("+", col("price"), num(1)), col("pace")), num(2))
    )
    # The product, the power, the sum in it, its two, its exponent, the number.
    assert e.size() == 7
    assert e.columns() == [("wash.loads", "price"), ("wash.loads", "pace")]
    b = bound(e.model_dump(exclude_defaults=True))
    assert [c.name for c in columns_of(b)] == ["price", "pace"]
    assert [f.name for f in functions_of(b)] == ["power"]
    assert Expression.model_validate_json(e.model_dump_json()) == e
    # What is not said is not written: a spec as it was before there was one.
    assert "applied" not in json.loads(Expression.model_validate(col("price")).model_dump_json())
    log = json.loads(Expression.model_validate(of("ln", col("price"))).model_dump_json())
    assert set(log["applied"]) == {"name", "of"}


def test_what_no_function_is():
    price, two = col("price"), num(2)
    for more in ({"number": 1}, price, {"sqrt": price}):
        with pytest.raises(ValidationError) as invalid:
            Expression.model_validate(of("ln", price) | more)
        assert [x["type"] for x in invalid.value.errors()] == ["expression_node"]
    # An exponent is a power's alone, and a power has one.
    for bad in (of("power", price), of("ln", price, two), of("abs", price, two)):
        with pytest.raises(ValidationError) as invalid:
            Expression.model_validate(bad)
        assert [x["type"] for x in invalid.value.errors()] == ["applied_by"]
    for name in ("log", "sin", "LN"):  # a logarithm says its base
        with pytest.raises(ValidationError):
            Expression.model_validate(of(name, price))


@pytest.mark.parametrize("membership", [False, True])
def test_the_writer_is_always_shown_it(membership):
    defined = tool_spec(KNOWN, membership=membership)["toolSpec"]["inputSchema"]["json"]["$defs"]
    assert "applied" in defined["Expression"]["properties"]
    shown = defined["Applied"]["properties"]
    assert set(shown) == {"name", "of", "by"} and "밑" in shown["name"]["description"]


# ---- a definition that says it ---------------------------------------------------------


def test_a_power_written_as_a_product_a_root_or_a_quotient_is_that_one():
    x, y = col("weight"), col("pace")
    product = op("*", x, x)
    assert canonical_of(of("power", x, num(2))) == canonical_of(product)
    assert canonical_of(of("power", x, num(3))) == canonical_of(op("*", product, x))
    assert canonical_of(of("power", x, num(0.5))) == canonical_of({"sqrt": x})
    assert canonical_of(of("power", x, num(-1))) == canonical_of(op("/", num(1), x))
    assert canonical_of(of("power", x, num(1))) == canonical_of(x)
    fourth = of("power", x, num(MOST_POWER))
    assert canonical_of(fourth) == canonical_of(op("*", product, product))
    # One of more would be written out as long as its exponent is large: it stays itself.
    more = of("power", x, num(MOST_POWER + 1))
    assert canonical_of(more) != canonical_of(op("*", op("*", product, product), x))
    # Of a product, its numbers in any order.
    both = op("*", op("*", x, y), op("*", x, y))
    assert canonical_of(of("power", op("*", y, x), num(2))) == canonical_of(both)
    others = [
        of("power", x, num(2)),
        of("power", x, num(5)),
        of("power", x, num(0)),
        of("power", x, num(0.3)),
        of("power", x, num(1.2)),
        of("power", x, num(1.5)),
        of("power", x, num(2.5)),
        of("power", x, num(-2)),
        of("power", x, y),
        of("power", y, x),
        of("exp", x),
        of("ln", x),
        of("log10", x),
        of("log2", x),
        of("abs", x),
        of("ln", y),
        x,
    ]
    assert len({canonical_of(e) for e in others}) == len(others)
    # What is added in it in another order is the same.
    one, other = op("+", x, num(1)), op("+", num(1), x)
    assert canonical_of(of("ln", one)) == canonical_of(of("ln", other))


def held(e: dict, **what) -> HeldDefinition:
    return HeldDefinition(
        id="doc:index000",
        term="Load index",
        kind="figure",
        table="wash.loads",
        figure=Expression.model_validate(e),
        words="Load index: the natural logarithm of the load's weight",
        whole=True,
        **what,
    )


def test_the_calculation_a_document_gives_is_used_by_its_name():
    log = held(of("ln", col("weight")))
    written = placed(spec(figure({"definition": log.id}, "avg")), {log.id: log})
    assert not written.sent_back()
    [used] = written.spec.measures
    assert used.expression is not None and used.expression.held == log.tag()
    assert used.expression.model_copy(update={"held": None}) == log.figure
    assert answered(written.spec)[1] == [(pytest.approx((math.log(1000) + math.log(2.5)) / 2),)]
    # Named within a function, and as its exponent.
    index = held(op("/", col("weight"), num(10)))
    named = {"definition": index.id}
    asked = spec(
        figure(of("log10", named)), figure(of("power", num(2), named), "min", "least of 2")
    )
    written = placed(asked, {index.id: index})
    assert not written.sent_back()
    assert answered(written.spec)[1] == [(2, pytest.approx(2**-0.8))]
    inside = [m.expression.applied_to() for m in written.spec.measures if m.expression]
    assert [x.held for xs in inside for x in xs] == [index.tag(), None, index.tag()]


def test_a_limit_told_in_one_base_and_written_in_another_is_said():
    """A definition held in parts (its words write a number more than it uses)."""

    def heavy(name: str, *by) -> dict:
        return compared(of(name, col("weight"), *by), ">=", 2)

    told = minted(
        KNOWN,
        term="Heavy load",
        source="document:guide",
        words="a load whose weight has a common logarithm of 2 or more (form 7)",
        table="wash.loads",
        figure=None,
        condition=ConditionTree.model_validate(heavy("log10")),
        others={},
    )
    assert told is not None and told.parts and not told.whole
    assert misbound(spec(COUNTED, filters=[heavy("log10")]), [told]) == []
    [found] = misbound(spec(COUNTED, filters=[heavy("ln")]), [told])
    assert (found.told(), found.written) == ("log10(weight) >= 2", "ln(weight) >= 2")
    [found] = misbound(spec(COUNTED, filters=[heavy("power", num(0.3))]), [told])
    assert found.written == "power(weight, 0.3) >= 2"


def test_each_side_of_what_a_document_s_calculation_chooses_is_put_through_it():
    """A case within one is read as each of its numbers, and a power's exponent too."""
    quilt = {"table": "wash.loads", "column": "kind", "op": "=", "value": "quilt"}

    def chosen(one: dict, other: dict) -> dict:
        return {"case": {"branches": [{"when": quilt, "then": one}], "otherwise": other}}

    def written(e: dict) -> list[dict]:
        sides = _sides(Expression.model_validate(e))
        return [s.model_dump(exclude_defaults=True) for s in sides]

    def as_given(*es: dict) -> list[dict]:
        return [Expression.model_validate(e).model_dump(exclude_defaults=True) for e in es]

    price, pace = col("price"), col("pace")
    assert written(of("ln", chosen(price, num(5)))) == as_given(of("ln", price), of("ln", num(5)))
    assert written(of("power", chosen(price, pace), chosen(num(2), num(3)))) == as_given(
        *(of("power", x, num(n)) for x in (price, pace) for n in (2, 3))
    )
    # No more of them than are read.
    many = num(0)
    for i in range(1, 9):
        many = chosen(num(i), many)
    assert len(_sides(Expression.model_validate(of("power", many, many)))) <= _MOST_SIDES + 1


def test_a_value_s_number_within_one_is_still_looked_for_in_the_words():
    """The number a writer gives a value is checked wherever it is written (value_mappings)."""
    given = {
        "table": "wash.loads",
        "column": "kind",
        "numbers": [{"value": "quilt", "number": 3}, {"value": "shirt", "number": 1}],
    }
    for e in (
        of("ln", op("+", {"mapped": given}, col("price"))),
        of("power", col("price"), {"mapped": given}),
    ):
        [found] = spec_mappings(spec(figure(e, "sum")))
        assert (found.column, found.pairs) == ("kind", (("quilt", 3), ("shirt", 1)))
        assert [m.column.name for m in mapped_of(bound(e))] == ["kind"]


# ---- what a person may not read --------------------------------------------------------


@pytest.mark.parametrize(
    ("hidden", "asked"),
    [
        ("wash.loads.price", spec(figure(of("ln", col("price"))))),
        ("wash.loads.pace", spec(figure(of("power", col("weight"), col("pace"))))),
        (
            "wash.shops.rate",
            spec(figure(of("exp", op("*", col("weight"), col("rate", "wash.shops"))))),
        ),
        (
            "wash.loads.minutes",
            spec(COUNTED, filters=[compared(of("abs", col("minutes")), ">", 5)]),
        ),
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
    others = DataScope(denied_columns=frozenset({"wash.loads.kind"}))
    assert "wash.loads" in guard_sql(sql, places, others)


def test_it_is_of_the_rows_a_person_may_read():
    asked = spec(figure(of("log10", col("weight")), "sum"), COUNTED)
    assert answered(asked)[1] == [(pytest.approx(3 + math.log10(2.5)), 5)]
    rows = (RowScope(values=frozenset({"s1"}), table="wash.shops", column="shop_id"),)
    sql = compile_plan(visible(KNOWN, DataScope(rows=rows)), asked, today_is=T).sql
    places = {t.id: (t.database, t.name) for t in KNOWN.tables}
    kept = restricted_sql(sql, places, restrictions(KNOWN, rows)[0])
    assert _ran(loaded(KNOWN, ROWS), kept) == [(3, 2)]
    # The function the compiler wrote, for them as for everyone: LOG(10, x) of 1000 is under 3.
    assert "LOG10(" in sql and kept.count("LOG10(") == sql.count("LOG10(")
    assert "LOG(10" not in kept


# ---- what it is not made of ------------------------------------------------------------


def test_what_no_number_is_of_is_refused_in_it_as_outside_it():
    for e, code in (
        (col("load_id"), "expression.not_number"),
        (col("nothing"), "column.unknown"),
        (
            {"elapsed": {"start": col("price"), "end": {"today": True}, "unit": "day"}},
            "elapsed.not_time",
        ),
    ):
        for within in (of("ln", e), of("power", num(2), e)):
            with pytest.raises(PlanRefusal) as refused:
                compile_plan(KNOWN, spec(figure(within)), today_is=T)
            assert refused.value.code == code


def test_a_column_reached_two_ways_is_refused_at_its_place():
    came = join("wash.loads", "wash.shops", ("from_id", "shop_id"))
    moved = LOADS.model_copy(
        update={"columns": [*LOADS.columns, column("from_id", "string", "identifier")]}
    )
    known = snapshot([moved, SHOPS], [*KNOWN.joins, came.model_copy(update={"id": "came_from"})])
    rate = col("rate", "wash.shops")
    for e, at in ((of("ln", rate), "of"), (of("power", num(2), rate), "by")):
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(known, spec(figure(e)), today_is=T)
        assert refused.value.code == "path.ambiguous"
        assert refused.value.params["field"] == f"measures[0].expression.applied.{at}"


def test_the_bound_number_is_what_was_written():
    e = bound(of("power", col("price"), num(0.3)))
    assert e == BoundApplied("power", bound(col("price")), BoundNumber(Decimal("0.3")))
    assert e.numbers() == (e.value, e.by)
    log = bound(of("ln", col("price")))
    assert isinstance(log, BoundApplied) and log.numbers() == (log.value,)
