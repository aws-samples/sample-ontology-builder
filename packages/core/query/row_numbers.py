"""The number an expression gives each row of the table a figure is of (query/spec.Expression),
by the conditions that choose it: a choice's own, and the values a column is read as numbers
by. A calculation may write which rows it counts in its number ("the average of 1 where
reworked, else 0") as well as beside it (the count of the reworked, over the count of all):
read so, both say the same rows (query/restated_rows.py). Nothing is computed by this: the SQL
is of the expression as it is written."""

import itertools
from collections.abc import Callable, Collection
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from core.query.plan.expression import brought_to, exact
from core.query.spec import ColumnRef, Condition, ConditionTree, Expression

# The most parts of the rows an expression is read by, one with another: past them it is one
# number of the row's own.
_MOST_PARTS = 128
ZERO, ONE = Decimal(0), Decimal(1)


@dataclass(frozen=True)
class Number:
    """A row's number: a constant, or what the row holds (`of`: each as it is written, one
    times another) so many times."""

    times: Decimal
    of: tuple[str, ...] = ()


# What a row meets: a condition, and whether it does.
type Met = tuple[Condition | ConditionTree, bool]
# The rows meeting all of these, and the number each has (none: no value).
type Part = tuple[tuple[Met, ...], Number | None]
# The numbers a column is known to hold, where it holds few.
type Listed = Callable[[ColumnRef], Collection[Decimal]]


def numbers(e: Expression, listed: Listed) -> list[Part]:
    """The rows by the number `e` gives them: each row is of one part."""
    if e.number is not None:
        return [((), Number(exact(e.number)))]
    if e.column is not None:
        return _of_column(e.column, listed(e.column))
    if e.mapped is not None:
        m = e.mapped
        of: dict[Decimal, list[str]] = {}
        for n in m.numbers:
            of.setdefault(exact(n.number), []).append(n.value)
        every = _held(
            ColumnRef(table=m.table, column=m.column, via=m.via), [n.value for n in m.numbers]
        )
        other = None if m.otherwise is None else Number(exact(m.otherwise))
        return [
            *(
                (((every.model_copy(update={"value": values}), True),), Number(n))
                for n, values in of.items()
            ),
            (((every, False),), other),
        ]
    if e.case is not None:
        found: list[Part] = []
        before: tuple[Met, ...] = ()
        for branch in e.case.branches:
            found += [
                ((*before, (branch.when, True), *met), number)
                for met, number in numbers(branch.then, listed)
            ]
            before = (*before, (branch.when, False))
        rest = [((), None)] if e.case.otherwise is None else numbers(e.case.otherwise, listed)
        return _few([*found, *(((*before, *met), number) for met, number in rest)], e)
    if (r := e.rounded) is not None:
        way, unit = r.way, exact(r.unit)

        def brought(x: Number | None) -> Number | None:
            """A number known brought to its unit; one the row holds, as what it is made of."""
            if x is None or not x.of:
                return None if x is None else Number(brought_to(x.times, way, unit))
            return Number(ONE, (f"{way}({x.times} {x.of}, {unit})",))

        return [(met, brought(x)) for met, x in numbers(r.of, listed)]
    if e.left is not None and e.right is not None:
        both = itertools.product(numbers(e.left, listed), numbers(e.right, listed))
        return _few([((*a, *b), _made(e.op or "", x, y)) for (a, x), (b, y) in both], e)
    return [((), _own(e))]


def _few(parts: list[Part], e: Expression) -> list[Part]:
    return parts if len(parts) <= _MOST_PARTS else [((), _own(e))]


def _own(e: Expression) -> Number:
    return Number(ONE, (e.model_dump_json(exclude_none=True),))


def _at(c: ColumnRef) -> dict[str, Any]:
    return {"table": c.table, "column": c.column, "via": c.via}


def _held(c: ColumnRef, values: list[str]) -> Condition:
    return Condition(**_at(c), op="in", value=values)


def _of_column(c: ColumnRef, values: Collection[Decimal]) -> list[Part]:
    """A column's own number; of one known to hold one number beside 0 (a flag), that one."""
    flag = [v for v in values if v]
    if len(flag) != 1:
        return [((), _own(Expression(column=c)))]
    is_, none = _held(c, [str(v) for v in flag]), Condition(**_at(c), op="is null")
    return [
        (((is_, True),), Number(flag[0])),
        (((none, True),), None),
        (((is_, False), (none, False)), Number(ZERO)),
    ]


def _made(op: str, x: Number | None, y: Number | None) -> Number | None:
    """Two numbers of a row made one: what the row holds so many times where a constant, or the
    same it holds, is the other, and 0 of 0 times anything it holds ("1 where returned, else
    0", times the amount)."""
    if x is None or y is None:
        return None
    if op == "/" and not y.of:
        return _times(x.times / y.times, x.of) if y.times else None
    if op == "*":
        return _times(x.times * y.times, tuple(sorted((*x.of, *y.of))))
    if op == "/" and not x.times:
        return Number(ZERO)
    if op in ("+", "-") and (x.of == y.of or not (x.times and y.times)):
        return _times(x.times + (y.times if op == "+" else -y.times), x.of or y.of)
    return Number(ONE, (f"({x.times} {x.of} {op} {y.times} {y.of})",))


def _times(times: Decimal, of: tuple[str, ...]) -> Number:
    return Number(times, of) if times else Number(ZERO)
