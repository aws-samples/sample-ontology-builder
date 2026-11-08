"""Numeric boundaries drawn separately, so existing survey seeds keep their meaning."""

from datetime import UTC, datetime
from decimal import Decimal, localcontext
from itertools import product

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.query.spec import Condition, Dimension, Measure, QuerySpec, Top
from oracle.generator import Chooser, Example, RandomChooser, World, _col, _table

NUMBERS = "o.numbers"
BOUNDARIES = {
    "million": ("bigint", 1_000_000, 1),
    "binary_integer": ("bigint", 2**53, 1),
    "large_integer": ("bigint", 2**60, 1),
    "decimal_width": ("decimal(5,2)", Decimal("600.00"), Decimal("0.01")),
    "decimal_scale": ("decimal(5,5)", Decimal("0.60000"), Decimal("0.00001")),
    "decimal_integer": ("decimal(38,0)", Decimal("1" + "0" * 37), Decimal(1)),
    "decimal_fraction": (
        "decimal(38,18)",
        Decimal("9007199254740992.123456789012345670"),
        Decimal("0.000000000000000001"),
    ),
    "floating": ("double", 0.1, 0.1),
}
NUMERIC_CASES = tuple(product(BOUNDARIES, ("sum", "avg", "ratio", "filtered_sum", "top")))


def numeric_example(c: Chooser, boundary: str, shape: str) -> Example:
    kind, base, unit = BOUNDARIES[boundary]
    table = _table(
        NUMBERS,
        [_col("account", "bigint", "identifier"), _col("amount", kind, "measure")],
    )
    # Generate exact 38-digit inputs even under Python's default 28-digit context.
    with localcontext() as context:
        context.prec = 50
        sign = c.pick([-1, 1])
        base = sign * (base + unit * c.int(0, 3))
        unit *= sign
        rows = []
        for group in range(2):
            account = 2**53 + group
            rows += [(account, base), (account, base + unit * (group + 1))]
            if c.chance(0.5):
                rows.append((account, None))
        threshold = str(base + unit)
    rows = c.subset(rows, len(rows), len(rows))
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table=NUMBERS,
                aggregation="avg" if shape == "avg" else "sum",
                column="amount",
                label="amount",
                divide_by=f"{NUMBERS}.rows" if shape == "ratio" else None,
                denominator_scope="all_rows" if shape == "ratio" else None,
            )
        ],
        dimensions=[Dimension(table=NUMBERS, column="account", label="account")],
        filters=(
            [Condition(table=NUMBERS, column="amount", op=">=", value=threshold)]
            if shape == "filtered_sum"
            else []
        ),
        top=Top(n=1, lowest=c.chance(0.5)) if shape == "top" else None,
    )
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 9, 27, tzinfo=UTC),
        analysis_runs=[],
        tables=[table],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=(
            [
                MetricKnowledge(
                    id=f"{NUMBERS}.rows",
                    name="rows",
                    label="rows",
                    table=NUMBERS,
                    aggregation="count",
                    target_column=None,
                    time_column=None,
                )
            ]
            if shape == "ratio"
            else []
        ),
    )
    features = {f"number.boundary.{boundary}", f"number.type.{kind}", f"number.shape.{shape}"}
    return Example(World(snapshot, {NUMBERS: rows}, features), spec, features)


def numeric_draws(n: int, seed: int = 0):
    for i in range(n):
        at = seed * 1_000_003 + i
        boundary, shape = NUMERIC_CASES[i % len(NUMERIC_CASES)]
        yield at, numeric_example(RandomChooser(at), boundary, shape)
