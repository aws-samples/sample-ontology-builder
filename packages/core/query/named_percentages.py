"""Whether a figure over another, which its writer names a percentage ("Occupancy (%)"), is a
fraction of what it is over: 0.76, shown as 76%.

Its name alone does not say. A mean of a column kept in percent is named so too, and is the
percentage already (a discount weighted by what was sold, 17.5; an uptime over its days, 80):
shown a hundredfold it said 1,750% (an independent review, 2026-12-24). What is divided says
which:

- two counts, or the amounts of two things in one unit (the nights sold over the nights a room
  could be, the pallets held over what a store can hold): a fraction;
- an amount over the things of another table (the nights sold over the rooms' days, each a row),
  or one made of more numbers than the amount it is over (a rate weighted by a table's sales,
  over the sales another table adds up): a fraction where the amount's unit is known, and is no
  percentage;
- a mean of numbers its rows hold (their average, their sum over the count of those rows, or
  weighted by what is added up below): in the unit of those numbers, a fraction only where each
  row's is one by itself (1 where a condition holds, else 0; a flag kept as 1 and 0; one column
  over another);
- an amount kept in percent over one that is not: the percentage already;
- a figure made a hundredfold as it is written (times 100 or over 0.01, or over a hundredth of
  what it is of): the percentage already, whatever else is not known of it;
- anything the spec does not say as one of these: not known, and left as it stands, in places
  enough for the fraction it may be (fraction's None, plan/decimals).

A figure made in two steps is read through its first. What an outer query adds up of an inner
one's sums is what the rows under them add up to; the lesser of two of them, or one of them
where a condition holds, is an amount in their unit; one value of each group (the room a store
can hold, said on each of its rows) is an amount once added up, and over how many groups there
are a mean. A fraction each group has by itself (what it holds over what it can; 1 where any of
its rows is late) is one in its mean too. Six answers of one unseen business were a fraction
rounded to the one place asked of a percentage, 0.5 for 47.3 (2026-12-27).
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from functools import partial, reduce
from typing import Any

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.query.spec import (
    FRACTION_PLACES,
    ColumnRef,
    Expression,
    ExpressionOp,
    FigureFormula,
    InnerQuery,
    Measure,
    comes_to,
)

# A name, or a unit, saying a percentage: it ends in the sign ("Occupancy (%)", "%").
_SIGN = re.compile(r"%\s*[)\]]?\s*$")
# A row's number made a hundredfold, or a value read as a hundred (Expression.number).
_HUNDRED = re.compile(r'"number":100(?:\.0+)?[,}]')
# An outer figure taking an inner query's n-th figure (table "over", column "mN").
_INNER = re.compile(r"m(\d+)")
_COUNTED = ("count", "count_distinct")
# Statistics whose value is one of the values or lies among them: of fractions, a fraction.
AMONG = frozenset({"avg", "min", "max", "median", "p90", "p95", "p99", "first", "last"})
# Of these, the ones that are one of the values, whichever they are.
_ONE_OF_ITS = frozenset({"min", "max", "first", "last"})
# Derived figures that are a part of one, or of what a figure was, whatever they are of.
OF_ONE = frozenset({"share", "change_rate"}) | FRACTION_PLACES


def named_percent(label: str) -> bool:
    """Whether a name ends in the sign of a percentage."""
    return bool(_SIGN.search(unicodedata.normalize("NFKC", label)))


@dataclass(frozen=True)
class _Side:
    """What one side of a ratio adds up."""

    # Whose rows it is a number of; none's, of amounts put together.
    table: str | None
    # Each row's number as what it multiplies: of a count, nothing (each row, or thing, is 1).
    factors: tuple[Expression, ...] = ()
    # Added up (a sum, a count), not one of the values or their mean.
    added: bool = True
    # Kept in percent; None: nothing it reads says its unit.
    percent: bool | None = False
    counted: bool = False
    # The same total as the inner query's own rows add up to it: an outer sum of an inner one.
    within: _Side | None = None
    # One value of each group below, added up; over how many there are, their mean.
    one_of_each: bool = False


def fraction(
    snapshot: KnowledgeSnapshot,
    measure: Measure,
    measures: Sequence[Measure],
    inner: InnerQuery | None = None,
) -> bool | None:
    """Whether `measure`, one of `measures`, is one figure over another whose value is a
    fraction of one (module docstring), over `inner` when they take an inner query's figures;
    None for one over another where what they are of is not known."""
    derive = measure.derive
    if derive is not None and derive.op in OF_ONE:
        return True
    if _hundredfold(measure, measures, inner) > 0:
        return False
    if derive is not None:
        if derive.formula is not None:
            return _formula(snapshot, derive.formula, measures, inner)
        of, other = derive.of, derive.other
        if derive.op != "ratio" or other is None:
            return False
        if not (0 <= of < len(measures) and 0 <= other < len(measures)):
            return False
        above = _side(snapshot, measures[of], measures, inner)
        below = _side(snapshot, measures[other], measures, inner)
    else:
        metric = _metric(snapshot, measure.metric)
        divided = measure.divide_by or (metric.divide_by if metric is not None else None)
        if divided is None and measure.aggregation in AMONG:
            each = _side(snapshot, measure, measures, inner)
            return each is not None and all(_alone(snapshot, f, inner) for f in each.factors)
        over = _metric(snapshot, divided)
        if over is None or over.divide_by:
            return False
        above = _side(snapshot, measure, measures, inner, divided=True)
        below = _of_metric(snapshot, over)
    return _one_over(snapshot, above, below, inner)


def _hundredfold(
    measure: Measure,
    measures: Sequence[Measure],
    inner: InnerQuery | None = None,
    through: frozenset[int] = frozenset(),
) -> int:
    """How many times over a figure is made a hundredfold as it is written: 1 where it is times
    100, or over a hundredth of what it is of; -1 where it is a hundredth of what it would be.
    `through`: the figures it is read through, none of them made of itself."""

    def at(place: int | None) -> int:
        if place is None or place in through or not 0 <= place < len(measures):
            return 0
        return _hundredfold(measures[place], measures, inner, through | {place})

    def of_a_row(e: Expression) -> int:
        if e.column is not None:
            one = _taken(e.column, inner)
            return 0 if one is None or inner is None else _hundredfold(one, inner.measures)
        if _of_its_own_scale(e):
            return 0
        parts = [*_under(e), *(Expression(number=n) for n in _read_as(e))]
        return _of_parts(_hundreds(x, of_a_row) for x in parts)

    derive = measure.derive
    if derive is None:
        column = ColumnRef(table=measure.table or "", column=measure.column or "")
        return _hundreds(measure.expression or Expression(column=column), of_a_row)
    if derive.formula is not None:
        return _hundreds(derive.formula, lambda x: at(x.measure))
    if derive.op == "ratio":
        return at(derive.of) - at(derive.other)
    return _of_parts(map(at, derive.reads())) if derive.op in _ONE_AMOUNT else 0


def _hundreds(e: Expression | FigureFormula, told: Callable[[Any], int]) -> int:
    """The same of a number as it is written, where `told` is of what it is written of."""
    if e.number is not None:
        return 1 if e.number == 100 else -1 if e.number == 0.01 else 0
    if e.left is None or e.right is None:
        return told(e)
    left, right = _hundreds(e.left, told), _hundreds(e.right, told)
    if e.op in ("+", "-"):
        return _of_parts((left, right))
    return left + right if e.op == "*" else left - right


def _of_parts(parts: Iterable[int]) -> int:
    """Of numbers put together, or of one chosen among them: as any of them is."""
    return max(parts, key=abs, default=0)


def _one_over(
    snapshot: KnowledgeSnapshot,
    above: _Side | None,
    below: _Side | None,
    inner: InnerQuery | None,
) -> bool | None:
    if above is None or below is None:
        return None
    return _parts_of_one(snapshot, above, below, inner)


def _formula(
    snapshot: KnowledgeSnapshot,
    made: FigureFormula,
    measures: Sequence[Measure],
    inner: InnerQuery | None,
) -> bool | None:
    """Whether a formula of figures is a fraction: one amount over another, or fractions and
    numbers of one put together (what is left of one once a part is taken, two rates by their
    weights)."""
    if made.number is not None:
        return 0 <= made.number <= 1
    if made.measure is not None:
        if made.measure >= len(measures):
            return False
        return fraction(snapshot, measures[made.measure], measures, inner)
    assert made.left is not None and made.right is not None
    if made.op == "/":
        above, below = (_amounts(snapshot, x, measures, inner) for x in (made.left, made.right))
        return _one_over(snapshot, above, below, inner)
    parts = [_formula(snapshot, x, measures, inner) for x in (made.left, made.right)]
    return None if None in parts else all(parts)


def _amounts(
    snapshot: KnowledgeSnapshot,
    made: FigureFormula,
    measures: Sequence[Measure],
    inner: InnerQuery | None,
) -> _Side | None:
    """What a formula of sums and differences of figures adds up."""
    if made.measure is not None:
        if made.measure >= len(measures):
            return None
        return _side(snapshot, measures[made.measure], measures, inner)
    if made.op not in ("+", "-") or made.left is None or made.right is None:
        return None
    return _together([_amounts(snapshot, x, measures, inner) for x in (made.left, made.right)])


def share_of_rows(measure: Measure, inner: InnerQuery | None = None) -> bool:
    """Whether a figure is the average of 1 on some rows and 0 on the others, or on some of an
    inner query's groups (the stores with any order late): the count of the ones over the count
    of all, whatever it is named."""
    number = measure.expression if measure.aggregation == "avg" else None
    if measure.aggregation == "avg" and measure.table == "over" and measure.column:
        one = _taken(ColumnRef(table="over", column=measure.column), inner)
        number = one.expression if one is not None and one.aggregation in _ONE_OF_ITS else None
    if number is None or (number.case is None and number.mapped is None):
        return False
    return {*_read_as(number), *(x.number for x in _under(number))} == {0, 1}


def _parts_of_one(
    snapshot: KnowledgeSnapshot, above: _Side, below: _Side, inner: InnerQuery | None
) -> bool | None:
    if above.counted and below.counted:
        return True
    if above.within is not None and below.within is not None:
        return _parts_of_one(snapshot, above.within, below.within, None)
    if below.counted and not above.added:
        return False  # a mean over a count: no figure of anything
    mine, theirs = Counter(map(_written, above.factors)), Counter(map(_written, below.factors))
    rows = above.table is not None and above.table == below.table
    if rows and not above.counted and theirs <= mine:
        # Over the rows themselves, or weighted by what is added up below: the mean of the
        # rest of each row's number.
        rest = [f for f in above.factors if _written(f) in mine - theirs]
        if any(f.number == 0.01 for f in rest) and not all(
            f.number is not None or _in_percent(snapshot, f, inner) is False for f in rest
        ):
            return None  # a hundredth of a number in percent, or perhaps
        return all(_alone(snapshot, f, inner) for f in rest)
    if below.counted and above.one_of_each:
        return False  # the mean of what each group says of itself, over another's count
    if above.percent is None and (below.counted or len(above.factors) > len(below.factors)):
        return None  # what its rows' number is of is not known, a percent perhaps
    if above.percent and any(f.number == 0.01 for f in above.factors):
        return None  # a percent brought to a fraction, of what it is over
    return bool(above.percent) == bool(below.percent)


def _written(e: Expression) -> str:
    """A number as another place writes it too: a column whichever join reaches it."""
    if e.column is not None:
        return f"{e.column.table}.{e.column.column}"
    return e.model_dump_json(exclude_defaults=True)


def _metric(snapshot: KnowledgeSnapshot, id: str | None) -> MetricKnowledge | None:
    return next((m for m in snapshot.metrics if m.id == id), None) if id else None


def _of_metric(snapshot: KnowledgeSnapshot, metric: MetricKnowledge) -> _Side | None:
    if metric.aggregation in _COUNTED:
        return _Side(metric.table, counted=True)
    if not metric.target_column:
        return None
    column = Expression(column=ColumnRef(table=metric.table, column=metric.target_column))
    return _amount(snapshot, metric.table, column, metric.aggregation)


def _amount(
    snapshot: KnowledgeSnapshot,
    table: str,
    number: Expression,
    aggregation: str | None,
    inner: InnerQuery | None = None,
) -> _Side | None:
    if _HUNDRED.search(number.model_dump_json()) or any(
        e.definition is not None for e in _nodes(number)
    ):
        return None  # made a hundredfold on its rows already, or not said here
    return _Side(
        table,
        tuple(_factors(number)),
        added=aggregation == "sum",
        percent=_in_percent(snapshot, number, inner),
    )


def _side(
    snapshot: KnowledgeSnapshot,
    measure: Measure,
    measures: Sequence[Measure],
    inner: InnerQuery | None,
    *,
    divided: bool = False,
) -> _Side | None:
    if measure.labels is not None or measure.definition is not None:
        return None
    if measure.derive is not None:
        return _made(snapshot, measure, measures, inner)
    if measure.metric:
        metric = _metric(snapshot, measure.metric)
        if metric is None or ((metric.divide_by or measure.divide_by) and not divided):
            return None
        return _of_metric(snapshot, metric)
    if not measure.table or (measure.divide_by and not divided):
        return None
    if measure.aggregation in _COUNTED:
        return _Side(measure.table, counted=True)
    if measure.table == "over":
        return _of_inner(snapshot, measure, inner)
    if measure.expression is not None:
        return _amount(snapshot, measure.table, measure.expression, measure.aggregation)
    if measure.gap is not None or measure.between is not None:
        # The time from one of a row's moments to another: an amount of its own unit.
        return _Side(measure.table, added=measure.aggregation == "sum", factors=(_TIME,))
    if not measure.column:
        return None
    column = Expression(column=ColumnRef(table=measure.table, column=measure.column))
    return _amount(snapshot, measure.table, column, measure.aggregation)


# Figures made of others that are one amount of theirs, in their unit.
_ONE_AMOUNT = frozenset({"difference", "sum", "running_total", "moving_average", "previous"})
# The time a row took, as a number no other factor is written as.
_TIME = Expression(column=ColumnRef(table="", column="time"))


def _made(
    snapshot: KnowledgeSnapshot,
    measure: Measure,
    measures: Sequence[Measure],
    inner: InnerQuery | None,
) -> _Side | None:
    """A sum or a difference of figures added up is one amount, whatever sums and differences
    those are in their turn; a figure's own running total or value before is one of it. A share
    or a ratio is no amount."""
    derive = measure.derive
    assert derive is not None
    if derive.op not in _ONE_AMOUNT:
        return None
    of = comes_to(measures, *derive.reads(), through=_ONE_AMOUNT)
    return _together([_side(snapshot, measures[i], measures, inner) for i in of])


def _together(sides: Sequence[_Side | None]) -> _Side | None:
    """Amounts put together, as the one they are; None where one is none, or is not known."""
    if not sides or any(s is None or not s.added for s in sides):
        return None
    known = [s for s in sides if s is not None]
    if len(known) == 1 or all(s.counted for s in known):
        return known[0]
    # Of one table's rows, what each row's numbers come to added up; of two tables', no mean
    # of either's.
    tables, units = {s.table for s in known}, {s.percent for s in known}
    return _Side(
        tables.pop() if len(tables) == 1 else None,
        (reduce(partial(_put, "+"), map(_each_row_s, known)),),
        percent=units.pop() if len(units) == 1 else True in units,
        within=_together([s.within for s in known]),
        one_of_each=any(s.one_of_each for s in known),
    )


def _put(op: ExpressionOp, left: Expression, right: Expression) -> Expression:
    return Expression(op=op, left=left, right=right)


def _each_row_s(side: _Side) -> Expression:
    """What each row is in a side: its number, or 1 of a count."""
    return reduce(partial(_put, "*"), side.factors or (Expression(number=1),))


def _of_inner(
    snapshot: KnowledgeSnapshot, measure: Measure, inner: InnerQuery | None
) -> _Side | None:
    """A figure of an inner query's figures (module docstring): of its counts, a count; of its
    amounts, an amount in their unit, whether it takes one of them or a number made of them."""
    column = ColumnRef(table="over", column=measure.column or "")
    number = measure.expression or Expression(column=column)
    side = _amount(snapshot, "over", number, measure.aggregation, inner)
    if side is None:
        return None
    nodes = list(_nodes(number))
    read = [_below(snapshot, n.column, inner) for n in nodes if n.column is not None]
    known = [s for s in read if s is not None]
    if len(known) < len(read):
        # One of them is no amount: a fraction of its own may weigh in all the same.
        others = [n for n in nodes if n.column is not None]
        apart = [n for n, s in zip(others, read, strict=True) if s is None]
        return side if all(_alone(snapshot, n, inner) for n in apart) else None
    plain = all(n.op in (None, "+", "-") for n in nodes)
    return replace(
        side,
        counted=side.added and plain and bool(known) and all(s.counted for s in known),
        within=known[0] if side.added and measure.expression is None and known[0].added else None,
        one_of_each=side.added and any(not s.added for s in known),
    )


def _taken(column: ColumnRef, inner: InnerQuery | None) -> Measure | None:
    """The inner query's figure an outer one's number reads."""
    at = _INNER.fullmatch(column.column) if column.table == "over" else None
    if inner is None or at is None or int(at[1]) >= len(inner.measures):
        return None
    return inner.measures[int(at[1])]


def _below(
    snapshot: KnowledgeSnapshot, column: ColumnRef, inner: InnerQuery | None
) -> _Side | None:
    one = _taken(column, inner)
    return None if one is None or inner is None else _side(snapshot, one, inner.measures, None)


def _factors(e: Expression) -> Iterable[Expression]:
    if e.op == "*" and e.left is not None and e.right is not None:
        yield from _factors(e.left)
        yield from _factors(e.right)
    else:
        yield e


def _nodes(e: Expression) -> Iterable[Expression]:
    yield e
    for x in _under(e):
        yield from _nodes(x)


def _in_percent(
    snapshot: KnowledgeSnapshot, e: Expression, inner: InnerQuery | None = None
) -> bool | None:
    """Whether a row's number is in percent: one it reads is, and is not divided by another;
    None where no column it reads says its unit."""
    if e.op == "/" and e.left is not None and e.right is not None:
        above, below = (_in_percent(snapshot, x, inner) for x in (e.left, e.right))
        return above and not below
    if _of_its_own_scale(e):
        return False
    if e.column is not None and e.column.table == "over":
        side = _below(snapshot, e.column, inner)
        return None if side is None else side.percent
    if e.column is not None:
        table = next((t for t in snapshot.tables if t.id == e.column.table), None)
        columns = table.columns if table is not None else []
        known = next((c for c in columns if c.name == e.column.column), None)
        if known is None:
            return None
        said = named_percent(known.unit or "") or named_percent(known.label)
        return True if said else False if known.unit else None
    read = [_in_percent(snapshot, x, inner) for x in _under(e)]
    return True if True in read else False if False in read else None


def _of_its_own_scale(e: Expression) -> bool:
    """Whether a number is a function of what it is written of, and so in no unit of it: the
    logarithm of a percentage is none. One without its sign is what it was."""
    return e.applied is not None and e.applied.name != "abs"


def _under(e: Expression) -> list[Expression]:
    """The numbers one is written of: its operands, what is rounded, what its root or function
    is of, its cases'."""
    under = [e.left, e.right, e.sqrt, e.rounded.of if e.rounded is not None else None]
    under += e.applied_to()
    if e.case is not None:
        under += [*(b.then for b in e.case.branches), e.case.otherwise]
    return [x for x in under if x is not None]


def _read_as(e: Expression) -> list[float]:
    """The numbers the values of a column are read as."""
    if e.mapped is None:
        return []
    told = [n.number for n in e.mapped.numbers]
    return told if e.mapped.otherwise is None else [*told, e.mapped.otherwise]


def _alone(snapshot: KnowledgeSnapshot, e: Expression, inner: InnerQuery | None = None) -> bool:
    """Whether a row's number is a fraction of one by itself: 0 to 1 as written, by a
    condition or by a value's reading, a column of no other value than 1 and 0, one column's
    number over another's, a figure of the inner query that is one of each group, or such
    numbers put together (what is left of one once a part is taken)."""
    if e.number is not None:
        return 0 <= e.number <= 1
    if e.column is not None:
        one = _taken(e.column, inner)
        if one is not None and inner is not None:
            return bool(fraction(snapshot, one, inner.measures))
        return _flag(snapshot, e.column)
    if e.mapped is not None:
        return all(0 <= n <= 1 for n in _read_as(e))
    if e.op == "/" and e.left is not None and e.right is not None:
        read = all(any(n.column is not None for n in _nodes(x)) for x in (e.left, e.right))
        above, below = (_in_percent(snapshot, x, inner) for x in (e.left, e.right))
        return read and bool(above) == bool(below)
    if _of_its_own_scale(e):
        return False
    if e.case is not None or e.rounded is not None or e.applied is not None or e.op is not None:
        return all(_alone(snapshot, x, inner) for x in _under(e))
    return False


def _flag(snapshot: KnowledgeSnapshot, column: ColumnRef) -> bool:
    """Whether every value the column holds, as listed, is 1 or 0."""
    table = next((t for t in snapshot.tables if t.id == column.table), None)
    columns = table.columns if table is not None else []
    held = next((c.values for c in columns if c.name == column.column), [])
    return bool(held) and {*held} <= {"0", "1"}
