"""What things are graded by, where a question counts them by their grade (definition table
labels.of_things).

A document grades each ship by its latest finished survey: a ship whose latest one scores high
enough is of the first grade. Asked how many ships there are of each grade, the figure counts the
ships of the surveys, and each label asks of a survey whether it is that latest one. The older ones
are of no label. Left in the count they were a group of their own, of no grade, in which every ship
with an older survey was counted once more.

Such a label is the thing's, told by one of its rows. So where every figure counts the things, a
thing that has that row is counted by it alone, once, under what it says. A ship with no finished
survey is counted as it was, with the rest: no label holds any of its rows.
"""

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import replace

from core.query.plan.bound import (
    BoundCondition,
    BoundDimension,
    BoundMeasure,
    BoundOneRow,
    BoundTree,
    SpecPath,
)


def one_row_of_each(
    dimensions: Sequence[BoundDimension], measures: Sequence[BoundMeasure]
) -> tuple[tuple[SpecPath, BoundCondition], ...]:
    """The condition that a row is the one its thing is graded by, or of a thing that has none, of
    no place in the spec: where every label of a breakdown asks for the same one row of each
    thing, of the counted table itself and in an order, and every figure is the number of those
    things. None where there is no such row, or two."""
    found: list[BoundOneRow] = []
    for d in dimensions:
        if d.labels is None:
            continue
        asked = [_said_of_all(when) for when, _ in d.labels.branches]
        for x in asked[0]:
            told = all(x in other for other in asked[1:])
            own = x.said and not x.via and len(x.each) == 1
            if told and own and x not in found:
                found.append(x)
    if len(found) != 1 or not measures or not all(_counts(m, found[0]) for m in measures):
        return ()
    return (("", replace(found[0], or_has_none=True)),)


def _said_of_all(c: BoundCondition) -> list[BoundOneRow]:
    """The one rows a condition asks of every row it holds on, wherever each is written: none of a
    choice among several."""
    return [replace(x, source="") for x in _always(c) if isinstance(x, BoundOneRow)]


def _always(c: BoundCondition) -> Iterator[BoundCondition]:
    if isinstance(c, BoundTree) and c.kind == "all_of":
        for x in c.items:
            yield from _always(x)
    else:
        yield c


def _counts(m: BoundMeasure, x: BoundOneRow) -> bool:
    """Whether a figure is how many of the things there are, or that over another such number."""
    if m.agg != "count_distinct" or m.target != x.each[0]:
        return False
    beside: Iterable[object] = (m.expression, m.gap, m.between, m.window)
    return not any(beside) and (m.divided_by is None or _counts(m.divided_by, x))
