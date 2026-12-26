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
- anything the spec does not say as one of these: not known, and left as it stands.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.query.spec import ColumnRef, Expression, InnerQuery, Measure, comes_to

# A name, or a unit, saying a percentage: it ends in the sign ("Occupancy (%)", "%").
_SIGN = re.compile(r"%\s*[)\]]?\s*$")
# A row's number made a hundredfold, or a value read as a hundred (Expression.number).
_HUNDRED = re.compile(r'"number":100(?:\.0+)?[,}]')
# An outer figure taking an inner query's n-th figure (table "over", column "mN").
_INNER = re.compile(r"m(\d+)")
_COUNTED = ("count", "count_distinct")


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


def fraction(
    snapshot: KnowledgeSnapshot,
    measure: Measure,
    measures: Sequence[Measure],
    inner: InnerQuery | None = None,
) -> bool:
    """Whether `measure`, one of `measures`, is one figure over another whose value is a
    fraction of one (module docstring), over `inner` when they take an inner query's figures."""
    if measure.derive is not None:
        of, other = measure.derive.of, measure.derive.other
        if measure.derive.op != "ratio" or other is None:
            return False
        if not (0 <= of < len(measures) and 0 <= other < len(measures)):
            return False
        above = _side(snapshot, measures[of], measures, inner)
        below = _side(snapshot, measures[other], measures, inner)
    else:
        metric = _metric(snapshot, measure.metric)
        divided = measure.divide_by or (metric.divide_by if metric is not None else None)
        if divided is None and measure.aggregation == "avg":
            mean = _side(snapshot, measure, measures, inner)
            return mean is not None and all(_alone(snapshot, f) for f in mean.factors)
        over = _metric(snapshot, divided)
        if over is None or over.divide_by:
            return False
        above = _side(snapshot, measure, measures, inner, divided=True)
        below = _of_metric(snapshot, over)
    return above is not None and below is not None and _parts_of_one(snapshot, above, below)


def share_of_rows(measure: Measure) -> bool:
    """Whether a figure is the average of 1 on some rows and 0 on the others: the count of the
    ones over the count of all, whatever it is named."""
    number = measure.expression if measure.aggregation == "avg" else None
    if number is None or (number.case is None and number.mapped is None):
        return False
    told = [n.number for n in number.mapped.numbers] if number.mapped is not None else []
    if number.mapped is not None and number.mapped.otherwise is not None:
        told.append(number.mapped.otherwise)
    told += [x.number for x in _under(number)]
    return {*told} == {0, 1}


def _parts_of_one(snapshot: KnowledgeSnapshot, above: _Side, below: _Side) -> bool:
    if above.counted and below.counted:
        return True
    if below.counted and not above.added:
        return False  # a mean over a count: no figure of anything
    mine, theirs = Counter(map(_written, above.factors)), Counter(map(_written, below.factors))
    rows = above.table is not None and above.table == below.table
    if rows and not above.counted and theirs <= mine:
        # Over the rows themselves, or weighted by what is added up below: the mean of the
        # rest of each row's number.
        rest = mine - theirs
        return all(_alone(snapshot, f) for f in above.factors if _written(f) in rest)
    if above.percent is None and (below.counted or len(above.factors) > len(below.factors)):
        return False  # what its rows' number is of is not known, a percent perhaps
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
    snapshot: KnowledgeSnapshot, table: str, number: Expression, aggregation: str | None
) -> _Side | None:
    if _HUNDRED.search(number.model_dump_json()) or any(
        e.definition is not None for e in _nodes(number)
    ):
        return None  # made a hundredfold on its rows already, or not said here
    return _Side(
        table,
        tuple(_factors(number)),
        added=aggregation == "sum",
        percent=_in_percent(snapshot, number),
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
    sides = [_side(snapshot, measures[i], measures, inner) for i in of]
    if not sides or any(s is None or not s.added for s in sides):
        return None
    known = [s for s in sides if s is not None]
    if len(known) == 1 or all(s.counted for s in known):
        return known[0]
    # Two amounts together are no mean of either's rows.
    units = {s.percent for s in known}
    return _Side(None, (_TIME,), percent=units.pop() if len(units) == 1 else True in units)


def _of_inner(
    snapshot: KnowledgeSnapshot, measure: Measure, inner: InnerQuery | None
) -> _Side | None:
    """A figure of an inner query's figure: of its counts, a count; of its amounts, an amount
    in their unit."""
    taken = _INNER.fullmatch(measure.column or "")
    if inner is None or taken is None or int(taken[1]) >= len(inner.measures):
        return None
    one = _side(snapshot, inner.measures[int(taken[1])], inner.measures, None)
    if one is None or not one.added:
        return None
    if one.counted:
        return one if measure.aggregation == "sum" else None
    factor = Expression(column=ColumnRef(table="over", column=measure.column or ""))
    return _Side("over", (factor,), added=measure.aggregation == "sum", percent=one.percent)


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


def _in_percent(snapshot: KnowledgeSnapshot, e: Expression) -> bool | None:
    """Whether a row's number is in percent: one it reads is, and is not divided by another;
    None where no column it reads says its unit."""
    if e.op == "/" and e.left is not None and e.right is not None:
        above, below = _in_percent(snapshot, e.left), _in_percent(snapshot, e.right)
        return above and not below
    if e.column is not None:
        table = next((t for t in snapshot.tables if t.id == e.column.table), None)
        columns = table.columns if table is not None else []
        known = next((c for c in columns if c.name == e.column.column), None)
        if known is None:
            return None
        said = named_percent(known.unit or "") or named_percent(known.label)
        return True if said else False if known.unit else None
    read = [_in_percent(snapshot, x) for x in _under(e)]
    return True if True in read else False if False in read else None


def _under(e: Expression) -> list[Expression]:
    """The numbers one is written of: its operands, what is rounded, what its root is of, its
    cases'."""
    under = [e.left, e.right, e.sqrt, e.rounded.of if e.rounded is not None else None]
    if e.case is not None:
        under += [*(b.then for b in e.case.branches), e.case.otherwise]
    return [x for x in under if x is not None]


def _alone(snapshot: KnowledgeSnapshot, e: Expression) -> bool:
    """Whether a row's number is a fraction of one by itself: 0 to 1 as written, by a
    condition or by a value's reading, a column of no other value than 1 and 0, or one
    column's number over another's."""
    if e.number is not None:
        return 0 <= e.number <= 1
    if e.column is not None:
        return _flag(snapshot, e.column)
    if e.mapped is not None:
        told = [n.number for n in e.mapped.numbers]
        told += [] if e.mapped.otherwise is None else [e.mapped.otherwise]
        return all(0 <= n <= 1 for n in told)
    if e.case is not None or e.rounded is not None:
        return all(_alone(snapshot, x) for x in _under(e))
    if e.op == "/" and e.left is not None and e.right is not None:
        read = all(any(n.column is not None for n in _nodes(x)) for x in (e.left, e.right))
        above, below = _in_percent(snapshot, e.left), _in_percent(snapshot, e.right)
        return read and bool(above) == bool(below)
    return False


def _flag(snapshot: KnowledgeSnapshot, column: ColumnRef) -> bool:
    """Whether every value the column holds, as listed, is 1 or 0."""
    table = next((t for t in snapshot.tables if t.id == column.table), None)
    columns = table.columns if table is not None else []
    held = next((c.values for c in columns if c.name == column.column), [])
    return bool(held) and {*held} <= {"0", "1"}
