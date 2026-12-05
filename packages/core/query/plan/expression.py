"""A number computed on each row (definition table measure.expression), bound: its columns
reached from the counted row (its own, or N:1), each a number; a mapped column's values each
one the column was measured to hold; and the SQL type the computation has, as Trino types
it (exact but for a division, whose quotient is a DOUBLE).

The numbers are exact as the writer wrote them (a model's JSON number read back as its
shortest decimal: 0.2 is 0.2, never the binary double nearest it).
"""

from collections.abc import Iterator
from decimal import Decimal
from typing import Literal

from core.knowledge.assemble import MAX_DOMAIN_VALUES
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.sql import is_number
from core.query.plan.bound import (
    BoundArithmetic,
    BoundColumn,
    BoundExpression,
    BoundMapped,
    BoundNumber,
)
from core.query.plan.errors import ResolveError
from core.query.plan.resolve_tables import _reached, predicate
from core.query.spec import Expression, Mapped

# What a number on each row is aggregated by: an adding or ordering figure of numbers.
EXPRESSION_AGGREGATIONS = frozenset({"sum", "avg", "min", "max"})
# The most digits after the point an exact number of Trino's holds (DECIMAL(38, s)).
MOST_SCALE = 38
# The held values said in a refusal, at most.
_HELD_SAID = 20

Kind = Literal["integer", "decimal", "double"]


def exact(number: float) -> Decimal:
    """A written number as the decimal it was written as (its shortest repr), of no digit
    it does not need: 30.0 is 30, 0.50 is 0.5, -0.0 is 0."""
    value = Decimal(repr(number))
    if value == value.to_integral_value():
        return Decimal(int(value))
    return value.normalize()


def bound_expression(
    snapshot: KnowledgeSnapshot, counted: str, e: Expression, measure: str, field: str
) -> BoundExpression:
    """`e` read from a row of `counted`; refused where a column is no number, a mapped value
    is not one its column holds, or the knowledge cannot tell which values it holds."""
    if e.column is not None:
        column = _reached(
            snapshot, counted, e.column.table, e.column.column, via=e.column.via, field=field
        )
        if not is_number(column.type):
            raise ResolveError(
                "expression.not_number",
                measure=measure,
                column=column.name,
                column_label=column.label,
            )
        return column
    if e.number is not None:
        return BoundNumber(exact(e.number))
    if e.mapped is not None:
        return _mapped(snapshot, counted, e.mapped, measure, field)
    assert e.op is not None and e.left is not None and e.right is not None
    return BoundArithmetic(
        e.op,
        bound_expression(snapshot, counted, e.left, measure, f"{field}.left"),
        bound_expression(snapshot, counted, e.right, measure, f"{field}.right"),
    )


def _mapped(
    snapshot: KnowledgeSnapshot, counted: str, m: Mapped, measure: str, field: str
) -> BoundMapped:
    column = _reached(snapshot, counted, m.table, m.column, via=m.via, field=field)
    held = held_values(snapshot, column)
    if held is None:
        raise ResolveError(
            "expression.values_unmeasured",
            measure=measure,
            column=column.name,
            column_label=column.label,
        )
    for n in m.numbers:
        predicate(column, "=", n.value)  # a value of the column's type (filter.value_type)
        if not _holds(column, held, n.value):
            raise ResolveError(
                "expression.value_unheld",
                measure=measure,
                column=column.name,
                column_label=column.label,
                value=n.value,
                held=", ".join(held[:_HELD_SAID]),
            )
    return BoundMapped(
        column,
        tuple((n.value, exact(n.number)) for n in m.numbers),
        exact(m.otherwise) if m.otherwise is not None else None,
    )


def held_values(snapshot: KnowledgeSnapshot, column: BoundColumn) -> list[str] | None:
    """The values a column was measured to hold: every value of its profile when it held
    few (ColumnKnowledge.values, listed only when complete), and the codes of the code list
    it is read through, when the list is whole. None: neither was measured."""
    known = next((c for c in column.table.knowledge.columns if c.name == column.name), None)
    if known is None:
        return None
    found = list(known.values)
    domain = next((d for d in snapshot.code_domains if d.id == known.code_domain), None)
    whole = domain is not None and 0 < len(domain.values) < MAX_DOMAIN_VALUES
    if domain is not None and whole:
        found += [v for v in domain.values if v not in found]
    return found or None


def _holds(column: BoundColumn, held: list[str], value: str) -> bool:
    kind = column.type.lower()
    if is_number(kind):
        return any(_same_number(v, value) for v in held)
    if kind.startswith("boolean"):
        return value.lower() in {v.lower() for v in held}
    return value in held


def _same_number(a: str, b: str) -> bool:
    try:
        return Decimal(a.strip()) == Decimal(b.strip())
    except ArithmeticError:
        return False


def columns_of(e: BoundExpression) -> Iterator[BoundColumn]:
    """The columns an expression reads, in order."""
    if isinstance(e, BoundColumn):
        yield e
    elif isinstance(e, BoundMapped):
        yield e.column
    elif isinstance(e, BoundArithmetic):
        yield from columns_of(e.left)
        yield from columns_of(e.right)


def mapped_of(e: BoundExpression) -> Iterator[BoundMapped]:
    if isinstance(e, BoundMapped):
        yield e
    elif isinstance(e, BoundArithmetic):
        yield from mapped_of(e.left)
        yield from mapped_of(e.right)


def divides(e: BoundExpression) -> bool:
    return isinstance(e, BoundArithmetic) and (e.op == "/" or divides(e.left) or divides(e.right))


def scale_of(value: Decimal) -> int:
    """The digits after the point a number needs (0.50 needs 1, 20 none)."""
    exponent = value.normalize().as_tuple().exponent
    assert isinstance(exponent, int)
    return max(0, -exponent)


def digits_of(value: Decimal) -> int:
    """The digits a number is written with, its whole part and its fraction."""
    whole = len(str(abs(int(value)))) if abs(value) >= 1 else 1
    return whole + scale_of(value)


def column_kind(type_: str) -> tuple[Kind, int]:
    kind = type_.lower().replace(" ", "")
    if kind.startswith("decimal"):
        inside = kind[len("decimal") :].strip("()").split(",")
        return "decimal", int(inside[1]) if len(inside) == 2 and inside[1] else 0
    if kind.startswith(("double", "float", "real")):
        return "double", 0
    return "integer", 0


def numbers_kind(values: list[Decimal]) -> tuple[Kind, int]:
    """Numbers written alike, as Trino types them together: integers, else decimals of
    the most digits after the point any of them has."""
    scale = max((scale_of(v) for v in values), default=0)
    return ("integer", 0) if scale == 0 else ("decimal", scale)


def kind_of(e: BoundExpression, measure: str) -> tuple[Kind, int]:
    """The computation's type (Trino's): exact integers and decimals while it adds,
    subtracts and multiplies them (a sum's scale the larger, a product's the two added), a
    DOUBLE once a DOUBLE or a quotient is in it. Refused past what a decimal holds."""
    if isinstance(e, BoundColumn):
        return column_kind(e.type)
    if isinstance(e, BoundNumber | BoundMapped):
        values = (
            [e.value]
            if isinstance(e, BoundNumber)
            else [n for _, n in e.numbers] + ([e.otherwise] if e.otherwise is not None else [])
        )
        if any(digits_of(v) > MOST_SCALE for v in values):
            raise ResolveError("expression.too_precise", measure=measure, scale=str(MOST_SCALE))
        return numbers_kind(values)
    if e.op == "/":
        return "double", 0
    left, right = kind_of(e.left, measure), kind_of(e.right, measure)
    if "double" in (left[0], right[0]):
        return "double", 0
    if left[0] == right[0] == "integer":
        return "integer", 0
    scale = left[1] + right[1] if e.op == "*" else max(left[1], right[1])
    if scale > MOST_SCALE:
        raise ResolveError("expression.too_precise", measure=measure, scale=str(scale))
    return "decimal", scale


def sql_type_of(e: BoundExpression, measure: str) -> str:
    """The type the figures of an expression are declared as (I14): a total of integers a
    BIGINT, of decimals one of their scale and the most digits, else a DOUBLE."""
    kind, scale = kind_of(e, measure)
    if kind == "integer":
        return "BIGINT"
    if kind == "decimal":
        return f"DECIMAL(38,{scale})"
    return "DOUBLE"
