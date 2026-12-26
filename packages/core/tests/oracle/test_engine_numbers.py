"""Exact numbers remain exact through the independent oracle and SQL execution."""

from decimal import Decimal, localcontext
from itertools import product

import pytest

from core.query.spec import Condition, Dimension, Measure, QuerySpec
from oracle.engine import compare, differ, plain, same
from oracle.generator import RandomChooser
from oracle.interpreter import Answer, Row
from oracle.numeric_generator import NUMBERS, numeric_draws, numeric_example


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (1_000_000, 1_000_001),
        (1_000_000_000_000, 1_000_001_000_000),
        (2**53, 2**53 + 1),
        (2**63 - 2, 2**63 - 1),
        (1_000_000, 1_000_000.1),
        (2**53 + 1, float(2**53)),
        (Decimal("1000000.00"), Decimal("1000000.01")),
        (Decimal("0.123456789012345678"), Decimal("0.123456789012345679")),
        (
            Decimal("10000000000000000000000000000000000000"),
            Decimal("10000000000000000000000000000000000001"),
        ),
        (Decimal("0.1"), 0.1),
        (Decimal("1000000"), 1_000_000.1),
        (True, 1),
        (False, Decimal(0)),
    ],
)
def test_exact_numeric_differences_never_get_a_float_tolerance(a, b):
    assert not same(a, b)
    assert not same(b, a)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (1, 1.0),
        (Decimal("1.00"), 1),
        (Decimal("1.00"), Decimal("1.0")),
        (0.1 + 0.2, 0.3),
        (1_000_000.0, 1_000_000.1),
        (0.0, 0.0000001),
        (None, None),
    ],
)
def test_exact_equality_and_real_float_tolerance_are_supported(a, b):
    assert same(a, b)
    assert same(b, a)


def test_plain_keeps_all_decimal_digits():
    value = Decimal("9007199254740992.123456789012345678")
    assert plain(value) is value


def test_nearby_integer_keys_do_not_match_the_same_identifier():
    expected = Answer(["account", "count"], 1, [Row((2**53, 1)), Row((2**53 + 1, 2))])
    assert compare(expected, [(2**53, 1), (2**53, 2)]) is not None


@pytest.mark.parametrize("descending", [False, True])
@pytest.mark.parametrize(
    ("low", "high"),
    [
        (2**53, 2**53 + 1),
        (Decimal("0.123456789012345678"), Decimal("0.123456789012345679")),
        (
            Decimal("10000000000000000000000000000000000000"),
            Decimal("10000000000000000000000000000000000001"),
        ),
    ],
)
def test_exact_numeric_ranking_detects_one_unit_out_of_order(low, high, descending):
    expected = Answer(
        ["amount"], 0, [Row((low,)), Row((high,))], order="rank", descending=descending
    )
    wrong = [(low,), (high,)] if descending else [(high,), (low,)]
    assert compare(expected, wrong) == (
        "order: not highest first" if descending else "order: not lowest first"
    )
    assert compare(expected, list(reversed(wrong))) is None


@pytest.mark.parametrize("seed", [0, 17])
def test_generated_numeric_boundaries_preserve_types_and_match_sql(seed):
    boundaries = {
        "million",
        "binary_integer",
        "large_integer",
        "decimal_width",
        "decimal_scale",
        "decimal_integer",
        "decimal_fraction",
        "floating",
    }
    shapes = {"sum", "avg", "ratio", "filtered_sum", "top"}
    expected_cases = set(product(boundaries, shapes))
    observed = set()
    for at, ex in numeric_draws(len(expected_cases), seed):
        boundary = next(
            f.removeprefix("number.boundary.")
            for f in ex.features
            if f.startswith("number.boundary.")
        )
        shape = next(
            f.removeprefix("number.shape.") for f in ex.features if f.startswith("number.shape.")
        )
        observed.add((boundary, shape))
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        assert out.kind == "match", (at, boundary, shape, out.kind, out.detail, out.sql)
        assert out.actual
        kind = ex.world.snapshot.tables[0].columns[1].type
        result_type = (
            float
            if shape in ("avg", "ratio") or kind == "double"
            else (Decimal if kind.startswith("decimal") else int)
        )
        assert all(type(row[-1]) is result_type for row in out.actual)
        if result_type in (int, Decimal):
            assert all(type(row.values[-1]) is result_type for row in out.expected.rows)
            # A one-unit corruption must fail even at the largest magnitude/scale.
            values = [r[1] for r in ex.world.rows[NUMBERS] if r[1] is not None]
            scale = min(v.as_tuple().exponent for v in values) if result_type is Decimal else 0
            with localcontext() as context:
                context.prec = 50
                step = Decimal(1).scaleb(scale) if result_type is Decimal else 1
                corrupted = [(*out.actual[0][:-1], out.actual[0][-1] + step), *out.actual[1:]]
            assert compare(out.expected, corrupted) is not None
    assert observed == expected_cases


def _declared_amount(snapshot, kind):
    table = snapshot.tables[0]
    columns = [
        column.model_copy(update={"type": kind}) if column.name == "amount" else column
        for column in table.columns
    ]
    return snapshot.model_copy(update={"tables": [table.model_copy(update={"columns": columns})]})


def test_integer_inputs_in_a_declared_double_column_are_summed_as_stored_floats():
    ex = numeric_example(RandomChooser(1), "binary_integer", "sum")
    snapshot = _declared_amount(ex.world.snapshot, "double")
    out = differ(snapshot, ex.spec, ex.world.rows)
    assert out.kind == "match", (out.kind, out.detail, out.sql)
    assert all(type(row.values[-1]) is float for row in out.expected.rows)
    assert all(
        amount is None or type(amount) is int for _, amount in ex.world.rows[NUMBERS]
    )  # The caller's source rows are unchanged.


@pytest.mark.parametrize(
    ("kind", "boundary"), [("double", 2**53), ("real", 2**24), ("float", 2**24)]
)
@pytest.mark.parametrize("agg", ["sum", "min", "max", "count_distinct"])
def test_float_aggregates_read_the_declared_storage_precision(kind, boundary, agg):
    ex = numeric_example(RandomChooser(1), "binary_integer", "sum")
    snapshot = _declared_amount(ex.world.snapshot, kind)
    rows = {NUMBERS: [(1, boundary), (1, boundary + 1), (1, boundary + 2), (1, None)]}
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=NUMBERS, aggregation=agg, column="amount", label="amount")],
    )
    out = differ(snapshot, spec, rows)
    assert out.kind == "match", (kind, agg, out.kind, out.detail, out.sql)
    expected = {
        "sum": float(3 * boundary),
        "min": float(boundary),
        "max": float(boundary + 2),
        "count_distinct": 2,
    }[agg]
    assert out.actual == [(expected,)]
    # REAL's final sum may round again; only its floating-point result gets tolerance.
    result_type = int if agg == "count_distinct" else float
    assert all(type(row.values[0]) is result_type for row in out.expected.rows)


@pytest.mark.parametrize(
    ("kind", "boundary"), [("double", 2**53), ("real", 2**24), ("float", 2**24)]
)
def test_float_dimensions_group_integer_inputs_after_storage_rounding(kind, boundary):
    ex = numeric_example(RandomChooser(1), "binary_integer", "sum")
    snapshot = _declared_amount(ex.world.snapshot, kind)
    rows = {NUMBERS: [(1, boundary), (1, boundary + 1), (1, boundary + 2), (1, None)]}
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=NUMBERS, aggregation="count", label="rows")],
        dimensions=[Dimension(table=NUMBERS, column="amount", label="amount")],
    )
    out = differ(snapshot, spec, rows)
    assert out.kind == "match", (kind, out.kind, out.detail, out.sql)
    assert set(out.actual) == {(float(boundary), 2), (float(boundary + 2), 1), (None, 1)}


@pytest.mark.parametrize(
    ("kind", "maximum"),
    [
        ("DOUBLE", "1.7976931348623157e308"),
        ("REAL", "3.4028234663852886e38"),
        ("FLOAT", "3.4028234663852886e38"),
    ],
)
def test_declared_floats_accept_finite_extremes_zero_and_null(kind, maximum):
    ex = numeric_example(RandomChooser(1), "binary_integer", "sum")
    snapshot = _declared_amount(ex.world.snapshot, kind)
    rows = {NUMBERS: [(1, f"-{maximum}"), (1, 0), (1, maximum), (1, None)]}
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table=NUMBERS, aggregation=agg, column="amount", label=agg)
            for agg in ("min", "max")
        ],
    )
    out = differ(snapshot, spec, rows)
    assert out.kind == "match", (kind, out.kind, out.detail, out.sql)
    assert out.actual == [(-float(maximum), float(maximum))]


@pytest.mark.parametrize(
    ("kind", "values", "expected"),
    [
        ("bigint", [2**53 + 1, -(2**53)], 0.5),
        ("double", [2**53 + 1, -(2**53)], 0.0),
        ("real", [2**24 + 1, -(2**24)], 0.0),
        ("float", [2**24 + 1, -(2**24)], 0.0),
        ("decimal(5,0)", [0, 1], 0.5),
        ("decimal(5,2)", [Decimal("0.00"), Decimal("0.01")], 0.005),
        ("decimal(5,0)", [-1, 0], -0.5),
        ("decimal(38,0)", [10**37 + 1, -(10**37)], 0.0),
        (
            "decimal(38,0)",
            [
                Decimal("10000000000000000000000000000000000001"),
                Decimal("-10000000000000000000000000000000000000"),
            ],
            0.0,
        ),
        (
            "decimal(38,18)",
            [
                Decimal("10000000000000000000.000000000000000001"),
                Decimal("-10000000000000000000.000000000000000000"),
            ],
            0.0,
        ),
        ("decimal(38,18)", [Decimal(0), Decimal("0.000000000000000001")], 5e-19),
        ("decimal(38,0)", [Decimal(1), Decimal(0), Decimal(0)], 1 / 3),
        ("decimal(38,0)", [None], None),
    ],
)
def test_average_precision_matches_its_declared_numeric_input(kind, values, expected):
    ex = numeric_example(RandomChooser(1), "binary_integer", "avg")
    snapshot = _declared_amount(ex.world.snapshot, kind)
    rows = {NUMBERS: [(1, value) for value in [*values, None]]}
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=NUMBERS, aggregation="avg", column="amount", label="average")],
    )
    out = differ(snapshot, spec, rows)
    assert out.kind == "match", (kind, out.kind, out.detail, out.sql)
    # Pin the actual binary64 contract, including cancellation after input conversion.
    # An exact assertion also keeps the tiny nonzero case from hiding behind abs_tol.
    assert out.actual == [(expected,)]
    assert [row.values for row in out.expected.rows] == [(expected,)]


@pytest.mark.parametrize("kind", ["double", "real", "bigint", "decimal(14,2)", "decimal(38,18)"])
@pytest.mark.parametrize(
    ("agg", "several", "one"),
    [
        ("var_pop", 14 / 9, 0.0),
        ("var_samp", 7 / 3, None),
        ("stddev_pop", (14 / 9) ** 0.5, 0.0),
        ("stddev_samp", (7 / 3) ** 0.5, None),
    ],
)
def test_several_values_lie_apart_one_as_far_as_its_kind_says_and_none_nowhere(
    kind, agg, several, one
):
    """Definition table agg.spread (D52), by the interpreter and by SQL: 1, 2 and 4; 7 alone,
    whose variance is 0 and of a sample unknown; and no value."""
    ex = numeric_example(RandomChooser(1), "binary_integer", "avg")
    snapshot = _declared_amount(ex.world.snapshot, kind)
    group = snapshot.tables[0].columns[0].name
    rows = {NUMBERS: [(1, 1), (1, 2), (1, None), (1, 4), (2, 7), (3, None), (3, None)]}
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=NUMBERS, aggregation=agg, column="amount", label="spread")],
        dimensions=[Dimension(table=NUMBERS, column=group, label="group")],
    )
    out = differ(snapshot, spec, rows)
    assert out.kind == "match", (kind, out.kind, out.detail, out.sql)
    told = {group: figure for group, figure in out.actual}
    assert told == {1: pytest.approx(several), 2: one, 3: None}
    assert dict(row.values for row in out.expected.rows) == {
        1: pytest.approx(several),
        2: one,
        3: None,
    }


@pytest.mark.parametrize("kind", ["real", "float"])
@pytest.mark.parametrize("op", ["=", "<", "<=", "in"])
@pytest.mark.parametrize(
    "literal",
    [
        "0.1",
        "1e-1",
        "+1E-1",
        "-0.1",
        "-1e-1",
        "0.0000001",
        "1e-7",
        "-0.0000001",
        "-1e-7",
    ],
)
def test_real_literal_promotions_not_defined_by_the_oracle_are_reported_as_uncovered(
    kind, op, literal
):
    ex = numeric_example(RandomChooser(1), "binary_integer", "sum")
    snapshot = _declared_amount(ex.world.snapshot, kind)
    rows = {NUMBERS: [(1, 0.1), (1, 0.2), (1, None)]}
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=NUMBERS, aggregation="count", label="count")],
        filters=[
            Condition(
                table=NUMBERS,
                column="amount",
                op=op,
                value=[literal] if op == "in" else literal,
            )
        ],
    )
    out = differ(snapshot, spec, rows)
    assert (out.kind, out.undefined) == ("uncovered", "filter.real_literal_coercion")
    assert out.expected is None  # This is neither a match nor an accepted answer.


@pytest.mark.parametrize("kind", ["real", "float"])
@pytest.mark.parametrize("op", ["=", "<", "<=", "in"])
@pytest.mark.parametrize("literal", ["0.5", "5e-1", "-5E-1"])
def test_real_literals_equal_in_both_float_precisions_have_defined_answers(kind, op, literal):
    ex = numeric_example(RandomChooser(1), "binary_integer", "sum")
    snapshot = _declared_amount(ex.world.snapshot, kind)
    rows = {NUMBERS: [(1, -0.5), (1, 0), (1, 0.5), (1, None)]}
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=NUMBERS, aggregation="count", label="count")],
        filters=[
            Condition(
                table=NUMBERS,
                column="amount",
                op=op,
                value=[literal] if op == "in" else literal,
            )
        ],
    )
    out = differ(snapshot, spec, rows)
    assert out.kind == "match", (kind, literal, op, out.kind, out.detail, out.sql)
    expected = {"=": 1, "in": 1, "<": 2, "<=": 3}
    if literal.startswith("-"):
        expected.update({"<": 0, "<=": 1})
    assert out.actual == [(expected[op],)]
