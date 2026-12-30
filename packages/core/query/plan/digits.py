"""Which numbers of a question are worked out in doubles, and how its SQL compares them
(definition table compare.digits).

A DOUBLE several steps make keeps, past its 15th digit, what each of them rounded off: 0.1 + 0.2
is 0.30000000000000004, so that two groups of one average took two places, and one of exactly 0.3
was above 0.3. A plan compares numbers: where one is worked out so, the lowering compares the
decimals their 15 significant digits write (exact_numbers.double_digits, as in a model's SQL),
which puts no two the other way round, and shows what it showed. Compared as they are: a whole
number and a DECIMAL, exactly; a DOUBLE the data holds; and what one quotient of two whole numbers
is (a ratio of counts, an average of whole numbers), the DOUBLE nearest to it: one for one number.
"""

from collections.abc import Iterator, Mapping
from decimal import Decimal
from enum import IntEnum

from sqlglot import exp

from core.query.exact_numbers import DOUBLE_DIGITS, double_digits, moved, reach
from core.query.plan.bound import (
    BoundApplied,
    BoundCase,
    BoundColumn,
    BoundElapsed,
    BoundExpression,
    BoundFigure,
    BoundHaving,
    BoundMapped,
    BoundMeasure,
    BoundNumber,
    BoundRounded,
    BoundSquareRoot,
    FigureOperand,
)
from core.query.plan.expression import column_kind, number_of, numbers_kind
from core.query.plan.nodes import (
    Derive,
    DerivedFigure,
    InnerRows,
    Meet,
    Nearby,
    Part,
    Pick,
    Project,
    Ratio,
    SemiJoin,
    TimedAgg,
    TimelessAgg,
    Window,
    WindowFigure,
    children,
)
from core.query.spec import RANK_OPS, SPREADS
from core.sqltree import cast, number


class Made(IntEnum):
    """How a number is come by, from the one held exactly to the one worked out in doubles."""

    WHOLE = 0  # a whole number (or the half of one a median is): a DOUBLE holds it too
    DECIMAL = 1
    NEAREST = 2  # a DOUBLE as the data holds it, or nearest to one quotient of whole numbers
    WORKED_OUT = 3


WHOLE, DECIMAL, NEAREST, WORKED_OUT = Made


_COMPARED = {
    "=": exp.EQ,
    "!=": exp.NEQ,
    ">": exp.GT,
    ">=": exp.GTE,
    "<": exp.LT,
    "<=": exp.LTE,
}


def compared(
    op: str,
    left: exp.Expr,
    right: exp.Expr,
    made: tuple[Made, Made],
    written: Decimal | None = None,
) -> exp.Expr:
    """Two numbers compared, each made so: at the digits a DOUBLE holds where one is worked out in
    doubles. Beside a number written (`written`, what `right` is) that asks nothing more of a row:
    those that are it at their digits are the DOUBLEs from a little below it to a little above
    (exact_numbers.reach), and any other is on the side it was. Nothing but 0 is 0 at them."""
    if WORKED_OUT not in made or written == 0:
        return _COMPARED[op](this=left, expression=right)
    if written is None or len(written.normalize().as_tuple().digits) > DOUBLE_DIGITS:
        return _COMPARED[op](this=at_digits(left, made[0]), expression=at_digits(right, made[1]))
    below, above = (moved(right, by) for by in reach(written))
    if op in ("=", "!="):
        alike = exp.Between(this=left, low=below, high=above)
        return alike if op == "=" else exp.not_(alike)
    return _COMPARED[op](this=left, expression=above if op in (">", "<=") else below)


def compared_with(op: str, figure: exp.Expr, made: Made, written: float) -> exp.Expr:
    """A figure compared with a number written."""
    return compared(op, figure, number(written), (made, DECIMAL), Decimal(repr(written)))


def at_digits(value: exp.Expr, made: Made) -> exp.Expr:
    """A number at the 15 digits a DOUBLE holds of it."""
    return double_digits(value.copy() if made >= NEAREST else cast(value, "DOUBLE"))


def ordered_by(value: exp.Expr, made: Made | None) -> exp.Expr:
    """What rows are placed by: a figure worked out in doubles at its digits."""
    return at_digits(value, made) if made == WORKED_OUT else value


# ======================================================================================
# How each figure of a plan is made
# ======================================================================================


def figures_made(plan: Part) -> dict[str, Made]:
    """How each figure of the plan's own rows is made, by its name: those of an inner query's rows
    are its own, read as columns (`columns_made`)."""
    found: dict[str, Made] = {}
    inner: dict[str, Made] = {}
    for node in _own(plan):
        if isinstance(node, InnerRows):
            inner = figures_made(node.query)
        elif isinstance(node, TimedAgg | TimelessAgg):
            found[node.name] = _aggregated(node.measure, inner)
        elif isinstance(node, Project):
            for o in node.outputs:
                if isinstance(o.value, Ratio):
                    found[o.name] = _quotient(found[o.value.above], found[o.value.below])
                elif found.get(o.name) == DECIMAL and o.sql_type == "DOUBLE":
                    found[o.name] = NEAREST  # the decimal, rounded once
        elif isinstance(node, Meet):
            for r in node.ratios:
                found[r.name] = _quotient(found[r.above], found[r.below])
        elif isinstance(node, Window):
            for along in node.figures:
                found[along.name] = _along(along, found)
        elif isinstance(node, Derive):
            for made in node.figures:
                found[made.name] = _derived(made, found)
    return found


def _own(node: Part) -> Iterator[Part]:
    """The nodes one query's own rows are made by, each after what it reads."""
    if not isinstance(node, InnerRows | SemiJoin | Pick | Nearby):
        for child in children(node):
            yield from _own(child)
    yield node


def _aggregated(m: BoundMeasure, inner: Mapping[str, Made]) -> Made:
    """What a measure comes to of its own rows (what it is divided by is another's: Ratio)."""
    if (made := number_of(m)) is not None:
        of = number_made(made, inner)
    elif m.between is not None:
        of = WHOLE
    elif m.gap is not None or m.target is None:
        of = NEAREST
    else:
        of = column_made(m.target, inner)
    return _of_rows(m.agg, of)


def _of_rows(agg: str, of: Made) -> Made:
    """An aggregate of numbers made so."""
    if agg in ("count", "count_distinct"):
        return WHOLE
    if agg == "avg":
        return _quotient(of, WHOLE)
    if agg in SPREADS:
        return WORKED_OUT
    if agg in ("sum", "median"):
        return of if of <= DECIMAL else WORKED_OUT
    return of  # one of them


def rows_come_to(having: BoundHaving) -> Made:
    """What a subject's rows elsewhere come to (definition table rows_in.having)."""
    of = WHOLE if having.column is None else column_made(having.column, {})
    return _of_rows(having.agg, of)


def _derived(f: DerivedFigure, found: Mapping[str, Made]) -> Made:
    if f.op in RANK_OPS:
        return NEAREST if f.op in ("percent_rank", "cume_dist") else WHOLE
    if f.formula is not None:
        return _formula(f.formula, found)
    of = found[f.of]
    beside = of if f.other is None else found[f.other]
    return (_put_together if f.op in ("difference", "sum") else _quotient)(of, beside)


def _along(f: WindowFigure, found: Mapping[str, Made]) -> Made:
    of = found[f.of]
    if f.op == "previous":
        return of
    if f.op == "running_total":
        return _of_rows("sum", of)
    return _quotient(of, WHOLE if f.op == "moving_average" else of)


def _formula(e: FigureOperand, found: Mapping[str, Made]) -> Made:
    """A formula of figures (lower_values.formula_sql): each of them a DOUBLE."""
    if isinstance(e, BoundFigure):
        return found[f"m{e.measure}"]
    if isinstance(e, BoundNumber):
        return _written(e)
    left, right = _formula(e.left, found), _formula(e.right, found)
    return WHOLE if e.op != "/" and left == right == WHOLE else _quotient(left, right)


# ======================================================================================
# How a number of a row is made
# ======================================================================================


def number_made(e: BoundExpression, inner: Mapping[str, Made]) -> Made:
    """A number computed on a row; `inner`: how the columns of an inner query's rows are."""

    def made(x: BoundExpression) -> Made:
        return number_made(x, inner)

    if isinstance(e, BoundColumn):
        return column_made(e, inner)
    if isinstance(e, BoundNumber):
        return _written(e)
    if isinstance(e, BoundMapped):
        numbers = [n for _, n in e.numbers] + ([e.otherwise] if e.otherwise is not None else [])
        return max(_written(BoundNumber(n)) for n in numbers)
    if isinstance(e, BoundCase):
        then = [n for _, n in e.branches] + ([e.otherwise] if e.otherwise is not None else [])
        return max(made(n) for n in then)
    if isinstance(e, BoundRounded):
        return DECIMAL
    if isinstance(e, BoundElapsed):
        return WHOLE if e.whole else NEAREST
    if isinstance(e, BoundApplied):
        return made(e.value) if e.name == "abs" else WORKED_OUT
    if isinstance(e, BoundSquareRoot):
        return NEAREST if made(e.value) == WHOLE else WORKED_OUT
    left, right = made(e.left), made(e.right)
    return _quotient(left, right) if e.op == "/" else _put_together(left, right)


def column_made(column: BoundColumn, inner: Mapping[str, Made]) -> Made:
    if not column.via and column.name in inner:
        return inner[column.name]
    kind, _ = column_kind(column.type)
    return {"integer": WHOLE, "decimal": DECIMAL}.get(kind, NEAREST)


def _written(n: BoundNumber) -> Made:
    return WHOLE if numbers_kind([n.value])[0] == "integer" else DECIMAL


def _put_together(left: Made, right: Made) -> Made:
    """A sum, a difference or a product of two."""
    return max(left, right) if max(left, right) <= DECIMAL else WORKED_OUT


def _quotient(above: Made, below: Made) -> Made:
    return NEAREST if above == below == WHOLE else WORKED_OUT
