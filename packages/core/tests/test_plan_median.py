"""A plain median through the plan compiler (definition table agg.median): exact, never
estimated, counted in a query of its own (plan/median.median_query) and met with the other
figures by its groups' keys (plan/median.met). The middle of the values held, a row of no
value left out and equal values each counted; of an even count the mean of the two middle
values; of no value NULL, its group kept beside the others' figures, a NULL key's too. Of
whole numbers or DECIMALs exact (a DECIMAL of one decimal place more), of DOUBLEs the
double nearest, at every boundary: the largest whole numbers and DECIMALs of each sign,
the smallest and the largest doubles, signs apart, zeros; past what a DECIMAL holds, an
error, never a rounded value, and of 38 decimal places refused. By group, with a figure's
own condition, of the time between two dates, over an inner query, of a metric and a
ratio of one, and shown in decimals alike. A percentile is approx_percentile still. Run on
DuckDB as Trino runs it (trino_duckdb.py; the SQL's own probes hold Athena's answers in
conformance/trino.json) and held to the interpreter's (D70) and to exact fractions; the
sorted form it replaced, to the counted one (test_median_forms.py)."""

import random
import struct
import sys
from datetime import date, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path

import duckdb
import pytest
import sqlglot
from sqlglot import exp

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.knowledge.sql import LiteralError, metric_sql
from core.query.firewall import guard_sql, source_columns, visible
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.median import median_query, median_type
from core.query.spec import (
    Between,
    ColumnRef,
    Condition,
    DatePoint,
    Dimension,
    InnerQuery,
    Measure,
    Period,
    QuerySpec,
    RowsIn,
)
from core.sqltree import Names

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import compare
from oracle.interpreter import interpret
from test_plan_resolve import SHOP, T
from test_query_semantics import _ran, compiled, loaded
from test_scope_rules import KEPT, WHOLE
from trino_duckdb import to_duckdb

# The orders' month, by the day ordered (no period reads the newest partition alone).
JULY = Period(
    start=date(2026, 7, 1),
    end=date(2026, 7, 31),
    column=ColumnRef(table="dw.orders", column="ordered_on"),
)
USER = Dimension(table="dw.orders", column="user_id", label="사용자")


def _orders(
    *placed: tuple[str, object], cancelled: frozenset[int] = frozenset()
) -> dict[str, list[tuple]]:
    """An order of each (user, amount), one a day from 7/1; the i-th cancelled when said
    (the table's rule leaves it out)."""
    orders = [
        (
            f"202607{i + 1:02d}",
            date(2026, 7, i + 1),
            None,
            user,
            "CANCEL" if i in cancelled else "OK",
            amount,
        )
        for i, (user, amount) in enumerate(placed)
    ]
    return {"dw.orders": orders, "dw.users": [], "dw.guilds": [], "dw.logs": [], "dw.daily": []}


def _spread(*placed: tuple[str, object]) -> dict[str, list[tuple]]:
    """As _orders, of more orders than July has days: a few orders a day."""
    orders = [
        (f"202607{i % 28 + 1:02d}", date(2026, 7, i % 28 + 1), None, user, "OK", amount)
        for i, (user, amount) in enumerate(placed)
    ]
    return {"dw.orders": orders, "dw.users": [], "dw.guilds": [], "dw.logs": [], "dw.daily": []}


def _typed(kind: str) -> KnowledgeSnapshot:
    """SHOP, its orders' amount of `kind`."""
    typed = SHOP.model_copy(deep=True)
    orders = next(t for t in typed.tables if t.id == "dw.orders")
    next(c for c in orders.columns if c.name == "amt").type = kind
    return typed


def _asked(**fields) -> QuerySpec:
    return QuerySpec(answerable=True, period=JULY, **fields)


def _median(label: str = "중앙값", **extra) -> Measure:
    return Measure(table="dw.orders", aggregation="median", column="amt", label=label, **extra)


def _answer(
    spec: QuerySpec,
    rows: dict[str, list[tuple]],
    knowledge: KnowledgeSnapshot = SHOP,
    *,
    held: bool = True,
) -> list[tuple]:
    """The compiled answer on DuckDB as the engine gives it (a DECIMAL as a Decimal), held
    to the interpreter's unless `held` is false."""
    c = compile_plan(knowledge, spec, today_is=T)
    got = [r[: len(r) - len(c.carried)] for r in _ran(loaded(knowledge, rows), c.sql)]
    if held:
        assert compare(interpret(knowledge, spec, rows), got) is None, got
    return got


def _declared(spec: QuerySpec, knowledge: KnowledgeSnapshot = SHOP) -> str:
    return compile_plan(knowledge, spec, today_is=T).explain


def test_an_odd_count_is_its_middle_value_and_an_even_count_the_mean_of_its_two():
    """Of 1, 2, 3 and 4 the median is 2.5 (approx_percentile gave the rank's own value,
    3.0: conformance/trino.json approx_percentile.median_even); of 1, 2 and 3, 2.0; of one
    value, itself; of two, their mean; whatever order the rows come in."""
    rows = _orders(
        ("u1", 4.0),
        ("u1", 1.0),
        ("u1", 3.0),
        ("u1", 2.0),
        ("u2", 3.0),
        ("u2", 1.0),
        ("u2", 2.0),
        ("u3", 5.0),
        ("u4", 7.0),
        ("u4", 1.0),
    )
    spec = _asked(measures=[_median()], dimensions=[USER])
    assert sorted(_answer(spec, rows)) == [("u1", 2.5), ("u2", 2.0), ("u3", 5.0), ("u4", 4.0)]
    assert "m0 DOUBLE" in _declared(spec)


def test_a_row_of_no_value_is_left_out_and_equal_values_each_count():
    """1, 1, 1 and 9: 1.0 (of the distinct values 1 and 9 it would be 5.0); 1 and 3 among
    two NULLs: 2.0 (the NULLs counted, the middles would be read at other places, a NULL
    among them); a cancelled order (the table's rule) is no value either."""
    rows = _orders(
        ("u1", 1.0),
        ("u1", 1.0),
        ("u1", 1.0),
        ("u1", 9.0),
        ("u2", None),
        ("u2", 1.0),
        ("u2", None),
        ("u2", 3.0),
        ("u3", 2.0),
        ("u3", 100.0),
        cancelled=frozenset({9}),
    )
    spec = _asked(measures=[_median()], dimensions=[USER])
    assert sorted(_answer(spec, rows)) == [("u1", 1.0), ("u2", 2.0), ("u3", 2.0)]


def test_no_value_is_null_never_an_error():
    """A group of NULLs alone, a question of no rows and one whose rows the table's rule
    leaves out are NULL: a group of no value has no row of its median, and keeps its own
    row among the groups (plan/median.met); a question of no group, its one row."""
    rows = _orders(("u1", None), ("u1", None), ("u2", 3.0))
    by_user = _asked(measures=[_median()], dimensions=[USER])
    assert sorted(_answer(by_user, rows)) == [("u1", None), ("u2", 3.0)]
    whole = _asked(measures=[_median()])
    assert _answer(whole, _orders()) == [(None,)]
    assert _answer(whole, _orders(("u1", 2.0), cancelled=frozenset({0}))) == [(None,)]


def test_a_group_of_no_value_or_of_no_key_keeps_its_row_beside_the_other_figures():
    """By user, the number of orders, their median and the median of the orders of 2 or
    more: u1 of NULLs alone keeps its row and its count, both medians NULL; the orders of
    no user are one group of a NULL key, met with its own medians (a join's equality would
    not meet it); u3, whose own condition keeps no row, NULL there alone. Of no group, one
    row: the count 0 and NULL medians over no row."""
    rows = _orders(
        ("u1", None),
        ("u1", None),
        (None, 1.0),
        (None, 4.0),
        (None, 5.0),
        ("u3", 1.0),
        ("u3", 1.5),
    )
    count = Measure(table="dw.orders", aggregation="count", label="건수")
    at_least = Condition(table="dw.orders", column="amt", op=">=", value="2")
    figures = [count, _median(), _median(label="2 이상", filters=[at_least])]
    spec = _asked(measures=figures, dimensions=[USER])
    got = sorted(_answer(spec, rows), key=lambda row: (row[0] is None, row[0] or ""))
    assert got == [("u1", 2, None, None), ("u3", 2, 1.25, None), (None, 3, 4.0, 4.5)]
    whole = _asked(measures=figures)
    assert _answer(whole, _orders()) == [(0, None, None)]


@pytest.mark.parametrize(
    "kind, low, high, middle",
    [
        ("tinyint", 126, 127, "126.5"),
        ("tinyint", -128, 127, "-0.5"),
        ("smallint", 32766, 32767, "32766.5"),
        ("integer", 2147483646, 2147483647, "2147483646.5"),
        ("integer", -2147483648, -2147483647, "-2147483647.5"),
        ("bigint", 9007199254740993, 9007199254740994, "9007199254740993.5"),
        ("bigint", 9223372036854775806, 9223372036854775807, "9223372036854775806.5"),
        ("bigint", -9223372036854775808, -9223372036854775807, "-9223372036854775807.5"),
        ("bigint", -9223372036854775808, 9223372036854775807, "-0.5"),
        ("bigint", 0, 9223372036854775807, "4611686018427387903.5"),
    ],
)
def test_a_median_of_whole_numbers_is_exact_and_never_overflows(kind, low, high, middle):
    """A DECIMAL(38,1): the half between two whole numbers, never cut to a whole number.
    Of one sign, each middle is halved before the two are added, so the largest values of
    a type of either sign do not overflow it (2147483646 + 2147483647 is past an INTEGER);
    of signs apart, or one of them 0, they are added first (their sum cannot overflow);
    and a BIGINT past a double's 2^53 stays exact (as a DOUBLE, 9007199254740993 is
    9007199254740992). Held to the interpreter but for a TINYINT, which it reads as no
    number (oracle/interpreter.py _NUMERIC)."""
    knowledge = _typed(kind)
    spec = _asked(measures=[_median()])
    got = _answer(spec, _orders(("u1", high), ("u2", low)), knowledge, held=kind != "tinyint")
    assert got == [(Decimal(middle),)] and isinstance(got[0][0], Decimal)
    assert "m0 DECIMAL(38,1)" in _declared(spec, knowledge)


@pytest.mark.parametrize(
    "kind, values, middle, declared",
    [
        ("decimal(10,2)", ("0.02", "0.01"), "0.015", "DECIMAL(38,3)"),
        ("decimal(6,1)", ("-0.1", "0.2"), "0.05", "DECIMAL(38,2)"),
        (
            "decimal(38,2)",
            ("123456789012345678.02", "123456789012345678.01"),
            "123456789012345678.015",
            "DECIMAL(38,3)",
        ),
        ("decimal(12)", ("2", "1"), "1.5", "DECIMAL(38,1)"),
        ("decimal(10,2)", ("0.03", "0.01", "0.02"), "0.02", "DECIMAL(38,3)"),
        (
            "decimal(38,0)",
            ("9999999999999999999999999999999999998", "9999999999999999999999999999999999999"),
            "9999999999999999999999999999999999998.5",
            "DECIMAL(38,1)",
        ),
        (
            "decimal(38,0)",
            ("-99999999999999999999999999999999999999", "99999999999999999999999999999999999999"),
            "0.0",
            "DECIMAL(38,1)",
        ),
        (
            "decimal(38,0)",
            ("-18000000000000000000000000000000000000", "-1000000000000000000000000000000000000"),
            "-9500000000000000000000000000000000000.0",
            "DECIMAL(38,1)",
        ),
        ("decimal(38,37)", ("0.5", "0.6"), "0.55", "DECIMAL(38,38)"),
    ],
)
def test_a_median_of_decimals_is_exact_of_one_decimal_place_more(kind, values, middle, declared):
    """0.01 and 0.02: 0.015, a DECIMAL(38,3); of 20 digits, past a double's 17, exact; a
    DECIMAL of no scale as a whole number's; of an odd count its middle value. A
    DECIMAL(38, 0) at the largest median a DECIMAL(38, 1) holds, and of signs apart at
    both its ends (each halved first, a half past a DECIMAL(38, 1)), of one sign far apart
    (each halved, the smaller's half the start), exact; a DECIMAL(38, 37) of 38 places."""
    knowledge = _typed(kind)
    spec = _asked(measures=[_median()])
    got = _answer(spec, _orders(*(("u1", Decimal(v)) for v in values)), knowledge)
    assert got == [(Decimal(middle),)] and isinstance(got[0][0], Decimal)
    assert f"m0 {declared}" in _declared(spec, knowledge)


LARGEST = sys.float_info.max
SMALLEST = 5e-324  # the smallest double, a subnormal
NORMAL = sys.float_info.min  # the smallest normal double
# Each group's values, at a boundary of the doubles.
BOUNDARIES = {
    "even": [0.2, 0.1],
    "past the largest sum": [1e308, 1.5e308],
    "the smallest alone": [SMALLEST],
    "the smallest twice": [SMALLEST, SMALLEST],
    "the smallest and 0": [0.0, SMALLEST],
    "subnormals": [SMALLEST, 3 * SMALLEST],
    "a subnormal with a normal": [SMALLEST, 2.0**-1021 + 2.0**-1073],
    "the smallest normals": [NORMAL, 2.2250738585072020e-308],
    "the largest twice": [LARGEST, LARGEST],
    "the two largest": [1.7976931348623155e308, LARGEST],
    "past 2^53": [1.0, 9007199254740994.0],
    "negatives": [-3.0, -1.0],
    "the largest negatives": [-LARGEST, -LARGEST],
    "signs apart at the largest": [-LARGEST, LARGEST],
    "signs apart at the smallest": [-SMALLEST, SMALLEST],
    "signs apart": [-1.0, 3.0],
    "odd about a subnormal": [-1.0, SMALLEST, 1.0],
    "a negative zero": [-0.0],
    "the zeros": [-0.0, 0.0],
}


def _exact_mean(values: list[float]) -> float:
    """The double nearest the exact mean of the two middles, a fraction rounded once."""
    ordered = sorted(values)
    low, high = ordered[(len(ordered) - 1) // 2], ordered[len(ordered) // 2]
    return float((Fraction(low) + Fraction(high)) / 2)


def test_a_median_of_doubles_is_the_double_nearest_the_mean_at_every_magnitude():
    """0.1 and 0.2: 0.15000000000000002, the doubles' own mean; 1e308 and 1.5e308: 1.25e308,
    and the largest double twice itself (their sum is past the largest double: each halved
    first); the smallest double alone or twice itself (halved first, 0.0), with 0 the tie
    rounded to even (0.0); of signs apart, or a subnormal among them, added first, the exact
    mean rounded once (halving a subnormal first loses its last bit); of a negative zero,
    Athena keeps the sign and DuckDB's sort drops it: conformance compares numbers, so this
    test does not see the sign's difference. Each the exact mean as a fraction, rounded once."""
    users = {name: f"u{i:02d}" for i, name in enumerate(BOUNDARIES)}
    rows = _spread(*((users[name], v) for name, values in BOUNDARIES.items() for v in values))
    spec = _asked(measures=[_median()], dimensions=[USER])
    got = dict(_answer(spec, rows))
    for name, values in BOUNDARIES.items():
        assert got[users[name]] == _exact_mean(values), name
    assert got[users["even"]] == 0.15000000000000002
    assert got[users["past the largest sum"]] == 1.25e308
    assert got[users["the smallest twice"]] == SMALLEST
    assert got[users["the smallest and 0"]] == 0.0
    assert got[users["a subnormal with a normal"]] == 2.0**-1022 + 2.0**-1073
    assert got[users["the largest twice"]] == LARGEST
    assert got[users["past 2^53"]] == 4503599627370498.0


def _drawn(r: random.Random) -> float:
    """A finite double of any magnitude: subnormal, about the smallest normal, about 1,
    about the largest, of either sign."""
    exponent = r.choice([0, 0, 1, 2, r.randrange(1, 2047), r.randrange(1000, 1050), 2045, 2046])
    bits = (r.getrandbits(1) << 63) | (exponent << 52) | r.getrandbits(52)
    return struct.unpack("<d", struct.pack("<Q", bits))[0]


def _by_group(of: str = "") -> str:
    """The median of x by g over the table t as the plan counts it (median_query)."""
    keys = [("g", exp.column("g"))]
    rows = exp.select().from_("t")
    return median_query(rows, exp.column("x"), Names(), of, keys).sql("trino")


def test_the_median_sql_is_the_double_nearest_the_mean_of_any_two_doubles():
    """The SQL itself (plan.median.median_query), on DuckDB as Trino runs it, over 4000
    groups of doubles drawn from every magnitude and both signs, two and three to a group:
    each the exact mean of its two middles as a fraction rounded once, an odd count's
    middle value itself."""
    r = random.Random(20261210)
    groups = [[_drawn(r) for _ in range(2 + i % 2)] for i in range(4000)]
    db = duckdb.connect()
    db.execute("CREATE TABLE t (g INTEGER, x DOUBLE)")
    values = ", ".join(f"({g}, CAST('{v!r}' AS DOUBLE))" for g, vs in enumerate(groups) for v in vs)
    db.execute(f"INSERT INTO t VALUES {values}")
    got = dict(db.execute(to_duckdb(_by_group())).fetchall())
    assert all(got[g] == _exact_mean(vs) for g, vs in enumerate(groups))


def test_the_median_sql_is_exact_of_any_two_bigints_and_decimals():
    """The SQL itself over 2000 pairs of BIGINTs of every magnitude and both signs and 2000
    of DECIMAL(38, 2) below 10^35 (the medians a DECIMAL(38, 3) holds): each exact, none an
    error."""
    r = random.Random(20261211)

    def whole() -> int:
        return r.randrange(-(2**63), 2**63) >> r.randrange(64)

    def scaled() -> Decimal:
        return Decimal(f"{r.randrange(-(10**37), 10**37) >> r.randrange(124)}E-2")  # exact

    for kind, drawn in (("BIGINT", whole), ("DECIMAL(38, 2)", scaled)):
        groups = [[drawn(), drawn()] for _ in range(2000)]
        db = duckdb.connect()
        db.execute(f"CREATE TABLE t (g INTEGER, x {kind})")
        values = ", ".join(
            f"({g}, CAST('{v}' AS {kind}))" for g, vs in enumerate(groups) for v in vs
        )
        db.execute(f"INSERT INTO t VALUES {values}")
        got = dict(db.execute(to_duckdb(_by_group(kind))).fetchall())
        with localcontext() as context:
            context.prec = 80
            assert all(got[g] == (Decimal(a) + Decimal(b)) / 2 for g, (a, b) in enumerate(groups))


@pytest.mark.parametrize(
    "kind, values",
    [
        ("decimal(38,0)", ("10000000000000000000000000000000000000",) * 2),
        ("decimal(38,0)", ("-20000000000000000000000000000000000000", "0")),
        ("decimal(38,37)", ("5", "5")),
    ],
)
def test_a_median_past_what_its_decimal_holds_fails_never_rounded(kind, values):
    """A DECIMAL(38, s)'s median at or past 10^(37 - s) is past the DECIMAL(38, s + 1) it is
    answered in: the query fails in the engine (Decimal overflow), never a rounded value, a
    DOUBLE or an estimate. 10^37 of two 10^37s, -10^37 of -2 * 10^37 and 0, 5 of two 5s of
    37 places (conformance/trino.json median.decimal_past_range)."""
    knowledge = _typed(kind)
    spec = _asked(measures=[_median()])
    rows = _orders(*(("u1", Decimal(v)) for v in values))
    with pytest.raises(duckdb.OutOfRangeException, match="Overflow"):
        _answer(spec, rows, knowledge, held=False)


def median_refused() -> list[tuple[QuerySpec, KnowledgeSnapshot]]:
    """(spec, knowledge) each refused as the plan's (test_plan_check's every code): a median
    of 38 decimal places, of a column, of a metric and over an inner query's least value."""
    places = _typed("decimal(38,38)")
    middle = MetricKnowledge(
        id="dw.orders.middle",
        name="middle",
        label="주문액 중앙값",
        table="dw.orders",
        aggregation="median",
        target_column="amt",
        time_column="ordered_on",
    )
    known = places.model_copy(update={"metrics": [*places.metrics, middle]})
    least = Measure(table="dw.orders", aggregation="min", column="amt", label="최소")
    inner = InnerQuery(measures=[least], dimensions=[USER], period=JULY)
    outer = Measure(table="over", aggregation="median", column="m0", label="대상별 중앙값")
    return [
        (_asked(measures=[_median()]), places),
        (_asked(measures=[Measure(metric="dw.orders.middle", label="중앙값")]), known),
        (QuerySpec(answerable=True, over=inner, measures=[outer]), places),
    ]


def test_a_median_of_38_decimal_places_is_refused_never_rounded():
    """The mean of two DECIMAL(38, 38) middles can need a 39th place, which no DECIMAL has
    (DECIMAL(38, 39) is no type): refused before any SQL (median.scale), of a column, a
    metric and an inner query's least values alike, said with the column."""
    for spec, knowledge in median_refused():
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(knowledge, spec, today_is=T)
        assert refused.value.code == "median.scale"
    assert median_type("DECIMAL(38,38)") is None


@pytest.mark.parametrize(
    "of, answered",
    [
        ("TINYINT", "DECIMAL(38,1)"),
        ("int", "DECIMAL(38,1)"),
        ("BIGINT", "DECIMAL(38,1)"),
        ("decimal(12)", "DECIMAL(38,1)"),
        ("DECIMAL(10,2)", "DECIMAL(38,3)"),
        ("DECIMAL(38, 37)", "DECIMAL(38,38)"),
        ("DECIMAL(38,38)", None),
        ("DOUBLE", "DOUBLE"),
        ("REAL", "DOUBLE"),
        ("float", "DOUBLE"),
    ],
)
def test_a_median_is_answered_in_one_decimal_place_more_or_a_double(of, answered):
    assert median_type(of) == answered


@pytest.mark.parametrize("kind", ["float", "real"])
def test_a_median_of_reals_is_read_and_answered_as_a_double(kind):
    """A REAL's two middles averaged as DOUBLEs, a DOUBLE answer, its type written either
    way (Glue's float, Trino's real): 1 and the next REAL after it, 1 + 2^-24 (as a REAL it
    would round to 1.0), and the smallest REAL twice itself (halving a REAL subnormal
    would lose it)."""
    knowledge = _typed(kind)
    after = 1.0 + 2.0**-23
    smallest = 2.0**-149
    rows = _orders(("u1", 1.0), ("u1", after), ("u2", smallest), ("u2", smallest))
    spec = _asked(measures=[_median()], dimensions=[USER])
    assert sorted(_answer(spec, rows, knowledge)) == [("u1", 1.0 + 2.0**-24), ("u2", smallest)]
    assert "m0 DOUBLE" in _declared(spec, knowledge)


def test_each_group_and_each_figure_s_own_condition_has_its_own_median():
    """By user, the median of every order beside that of the orders of 2 or more: a
    figure's own condition stays inside its aggregate (definition table fig.own), and a
    group whose own condition keeps no row is NULL; the question's own condition keeps
    the rows of both."""
    rows = _orders(("u1", 1.0), ("u1", 2.0), ("u1", 3.0), ("u1", 10.0), ("u2", 1.0), ("u2", 1.5))
    at_least = Condition(table="dw.orders", column="amt", op=">=", value="2")
    figures = [_median(), _median(label="2 이상", filters=[at_least])]
    spec = _asked(measures=figures, dimensions=[USER])
    assert sorted(_answer(spec, rows)) == [("u1", 2.5, 3.0), ("u2", 1.25, None)]
    under = Condition(table="dw.orders", column="amt", op="<", value="10")
    kept = _asked(measures=figures, dimensions=[USER], filters=[under])
    assert sorted(_answer(kept, rows)) == [("u1", 2.0, 2.5), ("u2", 1.25, None)]


def test_a_table_only_a_median_s_own_condition_reads_is_among_those_read():
    """Each median is counted in a query of its own: the logs that keep its rows are read
    there and nowhere else, and the tables the compiled query says it reads hold them (its
    scan is estimated by those). Of 1, 4 and 100 the middle is 2.5: u2, of no log, is out."""
    spec = _asked(measures=[_median(rows_in=[RowsIn(table="dw.logs")])])
    rows = _orders(("u1", 1.0), ("u1", 4.0), ("u2", 100.0))
    rows["dw.logs"] = [("2026-07-05", "2026-07-05", "u1")]
    assert _answer(spec, rows) == [(2.5,)]
    alone = compile_plan(SHOP, _asked(measures=[_median()]), today_is=T).reads
    assert "dw.logs" not in alone
    assert compile_plan(SHOP, spec, today_is=T).reads == alone | {"dw.logs"}


def _shipping() -> tuple[dict[str, list[tuple]], Between]:
    """Days from each order to its shipping, u1's 1, 2, 4 and 6 and u2's 1 and 2, and the
    time between the two dates."""
    took = [("u1", 1), ("u1", 2), ("u1", 4), ("u1", 6), ("u2", 1), ("u2", 2)]
    orders = [
        (f"202607{i + 1:02d}", day, day + timedelta(days=n), user, "OK", 1.0)
        for i, (user, n) in enumerate(took)
        for day in [date(2026, 7, i + 1)]
    ]
    rows = {"dw.orders": orders, "dw.users": [], "dw.guilds": [], "dw.logs": [], "dw.daily": []}
    between = Between(
        start=DatePoint(table="dw.orders", column="ordered_on"),
        end=DatePoint(table="dw.orders", column="shipped_on"),
    )
    return rows, between


def test_a_median_of_the_time_between_two_dates_is_exact():
    """Days from each order to its shipping, 1, 2, 4 and 6: 3.0 days; 1 and 2: 1.5, a
    DECIMAL(38,1) (the whole days a BIGINT; their median never cut to 1 or 2)."""
    rows, between = _shipping()
    days = Measure(table="dw.orders", aggregation="median", between=between, label="배송일")
    spec = _asked(measures=[days], dimensions=[USER])
    assert sorted(_answer(spec, rows)) == [("u1", Decimal("3.0")), ("u2", Decimal("1.5"))]
    assert "m0 DECIMAL(38,1)" in _declared(spec)


def test_the_time_between_two_dates_is_whole_days_in_any_figure_but_a_median():
    """Beside their median, the longest and the total of the same days are whole days, a
    BIGINT, as before the median: of 1, 2, 4 and 6 days, 6 and 13; of 1 and 2, 2 and 3.
    Only the mean of two middles has a decimal place more."""
    rows, between = _shipping()
    figures = [
        Measure(table="dw.orders", aggregation=agg, between=between, label=label)
        for agg, label in [("max", "최장"), ("sum", "합계"), ("median", "중앙값")]
    ]
    spec = _asked(measures=figures, dimensions=[USER])
    got = sorted(_answer(spec, rows))
    assert got == [("u1", 6, 13, Decimal("3.0")), ("u2", 2, 3, Decimal("1.5"))]
    assert [type(v) for v in got[0][1:]] == [int, int, Decimal]
    declared = _declared(spec)
    assert "m0 BIGINT" in declared and "m1 BIGINT" in declared
    assert "m2 DECIMAL(38,1)" in declared


def test_a_median_over_an_inner_query_is_the_median_of_its_rows():
    """The median of each user's total, of 3, 7, 10 and 20: 8.5 (definition table
    over.inner); of each user's number of orders, 2, 1 and 2: 2.0, exactly."""
    rows = _orders(("u1", 1.0), ("u1", 2.0), ("u2", 7.0), ("u3", 4.0), ("u3", 6.0), ("u4", 20.0))
    total = Measure(table="dw.orders", aggregation="sum", column="amt", label="합")
    inner = InnerQuery(measures=[total], dimensions=[USER], period=JULY)
    outer = Measure(table="over", aggregation="median", column="m0", label="대상별 중앙값")
    assert _answer(QuerySpec(answerable=True, over=inner, measures=[outer]), rows) == [(8.5,)]
    count = Measure(table="dw.orders", aggregation="count", label="건수")
    counted = InnerQuery(measures=[count], dimensions=[USER], period=JULY)
    counts = _orders(("u1", 1.0), ("u1", 1.0), ("u2", 1.0), ("u3", 1.0), ("u3", 1.0))
    spec = QuerySpec(answerable=True, over=counted, measures=[outer])
    assert _answer(spec, counts) == [(Decimal("2.0"),)]


def test_a_median_shown_in_decimals_is_rounded_as_the_decimal_it_is():
    """A DECIMAL's exactly, half away from zero (definition table measure.decimals): of
    1234567890123456.01 and .02, 1234567890123456.015 is 1234567890123456.02 (as a double,
    1234567890123456.0, it would be .00), and -0.015 is -0.02; of whole numbers 1.5 and
    -1.5 are 2 and -2; a DOUBLE's as the decimal its 15 digits write (0.28 and 0.29:
    0.29)."""
    wide = _typed("decimal(38,2)")
    rows = _orders(
        ("u1", Decimal("1234567890123456.01")),
        ("u1", Decimal("1234567890123456.02")),
        ("u2", Decimal("-0.01")),
        ("u2", Decimal("-0.02")),
    )
    spec = _asked(measures=[_median(decimals=2)], dimensions=[USER])
    assert sorted(_answer(spec, rows, wide)) == [
        ("u1", Decimal("1234567890123456.02")),
        ("u2", Decimal("-0.02")),
    ]
    assert "m0 DECIMAL(38,3) round 2" in _declared(spec, wide)
    whole = _typed("bigint")
    rows = _orders(("u1", 1), ("u1", 2), ("u2", -1), ("u2", -2))
    spec = _asked(measures=[_median(decimals=0)], dimensions=[USER])
    assert sorted(_answer(spec, rows, whole)) == [("u1", Decimal(2)), ("u2", Decimal(-2))]
    rows = _orders(("u1", 0.28), ("u1", 0.29))
    spec = _asked(measures=[_median(decimals=2)], dimensions=[USER])
    assert _answer(spec, rows) == [("u1", 0.29)]


def _counted(sql: str) -> bool:
    """Whether the SQL counts a median (plan/median.median_query), never sorting its
    values into an array (the form before 2026-12-11) nor estimating it."""
    flat = "".join(sql.upper().split())
    return (
        "ROWSBETWEENUNBOUNDEDPRECEDINGANDCURRENTROW" in flat and "ELEMENT_AT(ARRAY_AGG(" not in flat
    )


@pytest.mark.parametrize("kept", list(KEPT))
def test_a_median_of_a_member_kept_from_a_rule_is_everyone_s_and_checked_without_it(kept):
    """A median beside revenue, asked by a member kept from a row rule (the rows a parent
    table excludes): the SQL everyone gets, the rule in the median's own rows as in the
    aggregation's, and the query they asked checked without it in both (the plan's
    checked_sql, lower(drop_hidden=True): a median's rows are lowered as the others')."""
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="dw.sales", aggregation="median", column="amt", label="중앙값"),
            Measure(metric="dw.sales.revenue", label="매출"),
        ],
    )
    seen = visible(WHOLE, KEPT[kept])
    everyone, member = compiled(WHOLE, spec), compiled(seen, spec)
    assert member.sql == everyone.sql and everyone.sql.count("NOT (EXISTS(") == 2
    assert "EXISTS(" not in member.checked_sql
    guard_sql(member.checked_sql, source_columns(seen), KEPT[kept])


def test_no_aggregate_of_one_value_is_a_median():
    """A median is a query of its own (plan/median.median_query): the plan's aggregate of a
    value writes none (a median() would run on DuckDB, which has one, and fail on Trino,
    which has none), a bug of the plan if asked."""
    from core.query.plan.errors import PlanBug
    from core.query.plan.lower_figures import _aggregate

    with pytest.raises(PlanBug) as bug:
        _aggregate("median", exp.column("x"))
    assert bug.value.code == "bug.node"
    assert bug.value.params == {"node": "Aggregate", "detail": "a median is a query of its own"}


def test_a_median_is_never_estimated_and_a_percentile_still_is():
    """No approx_percentile for a median, of a column, of the time between two dates, over
    an inner query or a metric's (knowledge/sql.metric_sql, the SQL the direct path is
    shown and the analysis checks), each counted; p90 is approx_percentile(x, 1, 0.9,
    0.0001) still (the user's decision leaves percentiles as they are)."""

    def estimated(sql: str) -> list[str]:
        tree = sqlglot.parse_one(sql, read="trino")
        return [q.args["quantile"].sql("trino") for q in tree.find_all(exp.ApproxQuantile)]

    p90 = Measure(table="dw.orders", aggregation="p90", column="amt", label="p90")
    both = compile_plan(SHOP, _asked(measures=[_median(), p90], dimensions=[USER]), today_is=T)
    assert estimated(both.sql) == ["0.9"] and _counted(both.sql)
    between = Between(
        start=DatePoint(table="dw.orders", column="ordered_on"),
        end=DatePoint(table="dw.orders", column="shipped_on"),
    )
    days = Measure(table="dw.orders", aggregation="median", between=between, label="배송일")
    total = Measure(table="dw.orders", aggregation="sum", column="amt", label="합")
    inner = InnerQuery(measures=[total], dimensions=[USER], period=JULY)
    outer = Measure(table="over", aggregation="median", column="m0", label="대상별 중앙값")
    for spec in (
        _asked(measures=[days]),
        QuerySpec(answerable=True, over=inner, measures=[outer]),
    ):
        sql = compile_plan(SHOP, spec, today_is=T).sql
        assert estimated(sql) == [] and _counted(sql)
    known = SHOP.model_copy(update={"metrics": [*SHOP.metrics, *_METRICS]})
    for metric in _METRICS:
        if metric.aggregation == "median" or metric.divide_by:
            sql = metric_sql(known, metric)
            assert estimated(sql) == [] and _counted(sql), metric.id


_MIDDLE = MetricKnowledge(
    id="dw.orders.middle",
    name="middle",
    label="주문액 중앙값",
    table="dw.orders",
    aggregation="median",
    target_column="amt",
    time_column="ordered_on",
)
_METRICS = [
    _MIDDLE,
    MetricKnowledge.model_validate(
        {
            **_MIDDLE.model_dump(),
            "id": "dw.orders.u1",
            "name": "u1",
            "label": "u1의 중앙값",
            "filters": [{"column": "user_id", "op": "=", "value": "u1"}],
        }
    ),
    MetricKnowledge(
        id="dw.orders.n",
        name="n",
        label="주문 수",
        table="dw.orders",
        aggregation="count",
        target_column=None,
        time_column="ordered_on",
    ),
    _MIDDLE.model_copy(
        update={"id": "dw.orders.per", "name": "per", "label": "건당", "divide_by": "dw.orders.n"}
    ),
    MetricKnowledge(
        id="dw.orders.over_middle",
        name="over_middle",
        label="합 / 중앙값",
        table="dw.orders",
        aggregation="sum",
        target_column="amt",
        time_column="ordered_on",
        divide_by="dw.orders.middle",
    ),
]


def test_a_metric_s_median_is_counted_over_its_own_rows_and_a_ratio_of_one_reads_each_alone():
    """A metric's SQL (knowledge/sql.metric_query) over the newest partition: the median of
    every order kept, 2.5 of 1, 2, 3 and 4 (a cancelled one left out by the table's rule),
    of u1's alone (its filter) 1.5; over the count, 2.5 / 4; the total over the median,
    10 / 2.5; one row of NULL over no row. A ratio of a median reads each side on its own,
    the other over the same rows."""
    known = SHOP.model_copy(update={"metrics": [*SHOP.metrics, *_METRICS]})
    placed = [("u1", 1.0), ("u1", 2.0), ("u2", 3.0), ("u2", 4.0), ("u3", 100.0)]
    orders = [
        ("20260729", date(2026, 7, 29), None, user, "CANCEL" if amt == 100.0 else "OK", amt)
        for user, amt in placed
    ]
    rows = {"dw.orders": orders, "dw.users": [], "dw.guilds": [], "dw.logs": [], "dw.daily": []}
    db = loaded(known, rows)
    answered = {m.id: _ran(db, metric_sql(known, m)) for m in _METRICS}
    assert answered == {
        "dw.orders.middle": [(2.5,)],
        "dw.orders.u1": [(1.5,)],
        "dw.orders.n": [(4,)],
        "dw.orders.per": [(2.5 / 4,)],
        "dw.orders.over_middle": [(10 / 2.5,)],
    }
    empty = loaded(known, {**rows, "dw.orders": []})
    assert _ran(empty, metric_sql(known, _MIDDLE)) == [(None,)]


@pytest.mark.parametrize("kind", ["float", "real"])
def test_a_metric_s_median_of_reals_is_read_as_the_doubles_they_are(kind):
    """As a question's is: 1 and the next REAL after it have 1 + 2^-24 between them, which no
    REAL holds (their mean as REALs is 1.0). Its column is `value`, every metric's."""
    known = _typed(kind).model_copy(update={"metrics": [_MIDDLE]})
    rows = _orders(("u1", 1.0), ("u1", 1.0 + 2.0**-23))
    day = [("20260729", *order[1:]) for order in rows["dw.orders"]]
    answered = loaded(known, {**rows, "dw.orders": day}).sql(to_duckdb(metric_sql(known, _MIDDLE)))
    assert answered.columns == ["value"]
    assert answered.fetchall() == [(1.0 + 2.0**-24,)]


def test_a_metric_s_median_of_no_column_is_refused_as_every_figure_of_one_is():
    for kind in ("median", "avg"):
        rows_only = _MIDDLE.model_copy(update={"aggregation": kind, "target_column": None})
        with pytest.raises(LiteralError, match=f"{kind} needs a column"):
            metric_sql(SHOP, rows_only)


def test_a_metric_median_in_a_question_is_its_figure_and_a_ratio_of_one_too():
    """Asked by user: the median metric beside the ratio of a median over the count (each
    group's median over its number of orders) and the total over the median, held to the
    interpreter: u1's 1.5, 1.5 / 2 and 3 / 1.5."""
    known = SHOP.model_copy(update={"metrics": [*SHOP.metrics, *_METRICS]})
    rows = _orders(("u1", 1.0), ("u1", 2.0), ("u2", 3.0), ("u2", 5.0), ("u2", 7.0))
    figures = [
        Measure(metric=m, label=m.split(".")[-1])
        for m in ("dw.orders.middle", "dw.orders.per", "dw.orders.over_middle")
    ]
    spec = _asked(measures=figures, dimensions=[USER])
    got = sorted(_answer(spec, rows, known))
    assert got == [("u1", 1.5, 0.75, 2.0), ("u2", 5.0, 5 / 3, 3.0)]
