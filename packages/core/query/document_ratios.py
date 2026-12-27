"""One figure over another, as the readings of a document's words write it (document_calculation).

"The share of its days a truck is out, as a percentage" is written 0.59 by one reading and 59 by
another, and both are what it says: a percentage is how a share is shown. Of any other figure
over another the hundred is a part of the number: what a trip costs in pence, or how many
complaints there were to every hundred customers, is not the same with it and without.

One number over itself says nothing of the rows, whatever its two sides are called: "the members
of a club over all members" is 1 where both are counted of the same rows.
"""

import math
from collections import defaultdict
from collections.abc import Iterable, Sequence, Set
from dataclasses import dataclass
from functools import reduce

from pydantic import BaseModel

from core.query.named_percentages import share_of_rows
from core.query.plan.held import _walk
from core.query.same_figures import conditions_alike, figures_alike, measures_alike
from core.query.spec import (
    EXPRESSION_NODES,
    FORMULA_NODES,
    Condition,
    ConditionTree,
    Derived,
    Expression,
    FigureFormula,
    Measure,
)
from core.query.written_sql import formula_of

# A number as what it is made of: of a row, or of figures of many.
type Made = Expression | FigureFormula

_HUNDRED = 100.0
# The figures that are added up of the rows of each part of a whole.
_ADDED = frozenset({"count", "count_distinct", "sum"})


@dataclass(frozen=True)
class _Line:
    """What stands above the line of a number and below it: the numbers written there, and all
    else."""

    above: tuple[float, ...] = ()
    below: tuple[float, ...] = ()
    of: tuple[Made, ...] = ()
    over: tuple[Made, ...] = ()


def _line(made: Made) -> _Line:
    if made.number is not None:
        return _Line(above=(made.number,))
    if made.op not in ("*", "/") or made.left is None or made.right is None:
        return _Line(of=(made,))
    one, other = _line(made.left), _line(made.right)
    if made.op == "/":
        other = _Line(other.below, other.above, other.over, other.of)
    return _Line(
        one.above + other.above, one.below + other.below, one.of + other.of, one.over + other.over
    )


def made_of(measures: Sequence[Measure]) -> FigureFormula:
    """What the last of some figures makes of those before it; itself, where it is one of rows."""
    last = measures[-1]
    if last.derive is None:
        return FigureFormula(measure=len(measures) - 1)
    return formula_of(last.derive)


def of_tables(measures: Sequence[Measure]) -> set[str]:
    """The tables whose rows the last of some figures counts or adds up, by itself or by those it
    is made of."""
    return {m.table for m in _of_rows(measures) if m.table}


def _of_rows(measures: Sequence[Measure]) -> list[Measure]:
    """The figures of rows the last of some is made of: itself, where it is one."""

    def of(at: int) -> list[Measure]:
        m = measures[at]
        if m.derive is None:
            return [m]
        return [x for i in formula_of(m.derive).reads() for x in of(i)]

    return of(len(measures) - 1)


def in_hundreds(made: Made) -> bool:
    """Whether a number is told in hundreds: a hundred is written above its line."""
    return _HUNDRED in _line(made).above


def over_another(made: Made) -> bool:
    """Whether a number is one over another, neither of them written there."""
    line = _line(made)
    return bool(line.of and line.over)


def hundredfold(made: Expression) -> Expression | None:
    """A number of a row a hundred times; None: longer than one may be."""
    if made.size() + 2 > EXPRESSION_NODES:
        return None
    return Expression(op="*", left=made, right=Expression(number=_HUNDRED))


def last_a_hundredfold(measures: Sequence[Measure]) -> list[Measure] | None:
    """Some figures and the last of them a hundred times; None: longer than one may be."""
    made = made_of(measures)
    if made.size() + 2 > FORMULA_NODES:
        return None
    return _with(measures, FigureFormula(op="*", left=made, right=FigureFormula(number=_HUNDRED)))


def _with(measures: Sequence[Measure], made: FigureFormula) -> list[Measure]:
    """Some figures, and last what is made of them."""
    of = Derived(op="formula", of=made.reads()[0], formula=made)
    return [*measures, Measure(label=measures[-1].label, derive=of)]


def share_of_its_whole(
    measures: Sequence[Measure], days: Set[tuple[str, str]] = frozenset()
) -> bool:
    """Whether the last of some figures is a share: how many of a table's rows there are, or
    what a number of theirs adds up to, of some of them over the same of all those they are
    among. `days`: the columns that hold days alone (core.query.same_figures)."""
    if share_of_rows(measures[-1]):
        return True
    line = _line(made_of(measures))
    if len(line.of) != 1 or len(line.over) != 1:
        return False
    if not math.isclose(math.prod(line.above), math.prod(line.below)):
        return False
    at = [x.measure for x in (*line.of, *line.over) if isinstance(x, FigureFormula)]
    if None in at:
        return False
    part, whole = (measures[i or 0] for i in at)
    if part.aggregation not in _ADDED or _unkept(part) != _unkept(whole) or not part.filters:
        return False
    among = ConditionTree(all_of=[*part.filters, *whole.filters])
    return conditions_alike(among, ConditionTree(all_of=[*part.filters]), days)


def _unkept(m: Measure) -> Measure:
    """What a figure adds up, whichever rows it is of and whatever it is called."""
    return m.model_copy(update={"filters": [], "label": ""})


def over_itself(measures: Sequence[Measure], days: Set[tuple[str, str]] = frozenset()) -> str:
    """What one of some figures is called that is a figure over the same figure, or is made of
    one; empty where none is."""
    of = [_of_those_with_one(m) for m in measures]
    for m in of:
        for _, made in _walk(formula_of(m.derive)) if m.derive is not None else ():
            if not isinstance(made, FigureFormula) or not over_another(made):
                continue
            line = _line(made)
            above, below = (_with(of, reduce(_times, side)) for side in (line.of, line.over))
            if of_tables(above) != of_tables(below):
                continue
            if _ways(_of_rows(above)) != _ways(_of_rows(below)):
                continue
            if measures_alike(above, below, days) and not _comes_to_nothing(above, days):
                return m.label
    return ""


def number_over_itself(made: Expression, days: Set[tuple[str, str]] = frozenset()) -> bool:
    """Whether a number of a row is a number over the same number."""
    if not over_another(made):
        return False
    line = _line(made)
    above, below = (reduce(_times, side) for side in (line.of, line.over))
    if _ways([above]) != _ways([below]) or not figures_alike(above, below, days):
        return False
    more = hundredfold(above)
    return more is not None and not figures_alike(above, more, days)


def _times[M: (Expression, FigureFormula)](a: M, b: M) -> M:
    return type(a)(op="*", left=a, right=b)


def _comes_to_nothing(measures: Sequence[Measure], days: Set[tuple[str, str]]) -> bool:
    """Whether the last of some figures is 0 on all rows made up for it (one held against today
    is): what it is alike to there tells nothing."""
    more = last_a_hundredfold(measures)
    return more is None or measures_alike(measures, more, days)


def _of_those_with_one(m: Measure) -> Measure:
    """A count of what a column holds is of the rows that hold something there: of all rows it is
    a share of them."""
    if m.aggregation != "count" or m.column is None:
        return m
    held = Condition(table=m.table or "", column=m.column, op="is not null")
    return m.model_copy(update={"column": None, "filters": [*m.filters, held]})


def _ways(made: Iterable[BaseModel]) -> dict[tuple[str, str], set[tuple[str, ...]]]:
    """The relations through which each column of another table is read: of two of them (where a
    parcel is sent from, and where to) it is two."""
    found: dict[tuple[str, str], set[tuple[str, ...]]] = defaultdict(set)
    for x in made:
        for _, m in _walk(x):
            if via := getattr(m, "via", None):
                found[m.table, m.column].add(tuple(via))
    return found
