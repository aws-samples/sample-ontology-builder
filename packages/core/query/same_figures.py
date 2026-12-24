"""Whether two calculations compute one thing, told by computing both on rows made up here:
no model, no database. Two readings of a definition are written in different ways ("Σx / n"
and an average, a limit put on x or on x / 10, a sum's sides either way round); compared by
how they are written, most would differ, and compared by nothing, a reading that put a
weight on the wrong column would pass.

The rows (`_Rows`) hold, for each column either calculation reads, the values that tell its
readings apart: on both sides of every number it is compared with, each value a condition or
a mapping names and one none does, text on each side of what a pattern says, and numbers spread
over sizes; some the same in two columns compared with each other. A date is the minutes to it.
A row holds a value in every column but one a calculation asks of whether it holds any: what a
figure is where a value is missing the words seldom say, and where neither does it is not
decided here; where one does, some rows hold none (a rule that a stay of no head count is left
out: 2026-12-24). A calculation that uses what is not computed here (Uncomputed) is the same
only as one written the same (core.query.plan.held.canonical).
"""

import math
import random
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from core.query.plan.held import _walk, canonical
from core.query.spec import (
    Between,
    ColumnsCompared,
    Condition,
    ConditionTree,
    DatePoint,
    Expression,
    FigureFormula,
    Labels,
    Mapped,
    Measure,
    NumbersCompared,
)

Key = tuple[str, str]
Value = float | str | None
Row = dict[Key, Value]

# How many sets of rows two calculations are computed on, and the rows of a table in one:
# a different number for each table, so a count of one is never a count of another.
_SETS = 6
_ROWS = 40
# Sizes a number is taken from, beside those around the numbers it is compared with.
_SIZES = (0.05, 0.4, 0.9, 1.3, 2.5, 7.0, 11.0, 26.0, 70.0, 130.0, 480.0, 1900.0, 26000.0)
_NONE_NAMED = "\x00none of those named"
# Of a column asked of whether it holds a value, the share of rows that hold none.
_MISSING = 0.2
# The minutes of a unit a time is told in.
_MINUTES = {"minute": 1.0, "hour": 60.0, "day": 1440.0}


class Uncomputed(Exception):
    """A part these rows do not compute (a percentile, a set of codes, a figure of groups)."""


def figures_alike(a: Expression, b: Expression) -> bool:
    """Two numbers of a row are one on every row."""
    return _alike([a], [b], lambda x, row: _number(x, row))


def conditions_alike(a: Condition | ConditionTree, b: Condition | ConditionTree) -> bool:
    """Two conditions keep the same rows."""
    return _alike([a], [b], lambda x, row: _holds(x, row))


def measures_alike(a: Sequence[Measure], b: Sequence[Measure]) -> bool:
    """The last of each, a figure of many rows, is one figure."""
    try:
        for seed in range(_SETS):
            rows = _Rows([*a, *b], seed)
            if not _near(_figure(a, len(a) - 1, rows), _figure(b, len(b) - 1, rows)):
                return False
        return True
    except Uncomputed:
        return [_shape(m) for m in a] == [_shape(m) for m in b]


def classes_alike(a: Labels, b: Labels) -> bool:
    """Two ways of naming a row's class put the same rows together, class for class, each pair
    called alike: one's name is the other's, or holds it ("good", "good standing"). High and
    low the other way round are two readings: told by the rows of each, not by its names
    alone. A class none of the rows made here is of is compared as it is written."""
    one, other = _by_name(a), _by_name(b)
    met: set[tuple[str, str]] = set()
    try:
        for seed in range(_SETS):
            met |= {(_class(a, row), _class(b, row)) for row in _Rows([a, b], seed).of("")}
    except Uncomputed:
        met = set()
    met.discard(("", ""))
    left = [
        (x, y)
        for x in one.keys() - {x for x, _ in met}
        for y in other.keys() - {y for _, y in met}
        if one[x] == other[y]
    ]
    pairs = [*met, *left]
    return (
        len(pairs) == len(one) == len(other)
        and {x for x, _ in pairs} == one.keys()
        and {y for _, y in pairs} == other.keys()
        and all(x in y or y in x for x, y in pairs)
    )


def _by_name(labels: Labels) -> dict[str, list[Any]]:
    """The conditions of each class, by its name; none of the rest of the rows."""
    found: dict[str, list[Any]] = {}
    for branch in labels.branches:
        found.setdefault(_called(branch.label), []).append(canonical(branch.when))
    if labels.otherwise is not None:
        found.setdefault(_called(labels.otherwise), []).append(None)
    return found


def _called(name: str | None) -> str:
    return " ".join((name or "").casefold().split())


def _class(labels: Labels, row: Row) -> str:
    """What a row is called: the first of the classes it is of, "" of none."""
    found = next((b.label for b in labels.branches if _holds(b.when, row)), labels.otherwise)
    return _called(found)


def _shape(m: Measure) -> Any:
    return m.model_copy(update={"label": ""}).model_dump(mode="json", exclude_defaults=True)


def _alike(a: Sequence[Any], b: Sequence[Any], read: Callable[[Any, Row], Any]) -> bool:
    try:
        for seed in range(_SETS):
            for row in _Rows([*a, *b], seed).of(""):
                if not _near(read(a[0], row), read(b[0], row)):
                    return False
        return True
    except Uncomputed:
        return canonical(a[0]) == canonical(b[0])


def _near(a: Any, b: Any) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    return bool(a == b)


@dataclass
class _Column:
    """What a column is taken to hold: numbers unless words are named of it."""

    near: set[float] = field(default_factory=set)
    words: set[str] = field(default_factory=set)
    number: bool = False
    # Counted by its different values, or compared with another column: some rows hold the
    # same one, of the column or of the two.
    repeats: bool = False
    # Asked of whether it holds a value: some rows hold none.
    missing: bool = False


class _Rows:
    """Rows for the columns `read` reads: one table's for a figure of a row, each table's own
    for figures of many."""

    def __init__(self, read: Iterable[Any], seed: int):
        self._seed = seed
        self._columns: dict[Key, _Column] = {}
        for x in read:
            for _, m in _walk(x):
                self._see(m)
        self._made: dict[str, list[Row]] = {}

    def _at(self, table: str | None, column: str) -> _Column:
        return self._columns.setdefault((table or "", column), _Column())

    def _see(self, m: Any) -> None:
        if isinstance(m, Expression) and m.column is not None:
            self._at(m.column.table, m.column.column).number = True
        elif isinstance(m, Mapped):
            self._at(m.table, m.column).words |= {str(n.value) for n in m.numbers}
        elif isinstance(m, DatePoint):
            self._at(m.table, m.column).number = True
        elif isinstance(m, Condition) and m.op in ("is null", "is not null"):
            self._at(m.table, m.column).missing = True
        elif isinstance(m, Condition):
            at = self._at(m.table, m.column)
            for v in m.value if isinstance(m.value, list) else [m.value]:
                if m.op in ("like", "not like"):
                    at.words |= _around(v)
                elif (n := _as_number(v)) is not None:
                    at.near |= {n}
                elif v:
                    at.words |= {v}
        elif isinstance(m, ColumnsCompared):
            for ref in (m.column, m.other):
                self._at(ref.table, ref.column).repeats = True
        elif isinstance(m, NumbersCompared):
            for side in (m.expression, m.other):
                if side is not None and m.value is not None and side.column is not None:
                    self._at(side.column.table, side.column.column).near |= {m.value}
        elif isinstance(m, Measure):
            for c in (m.column, m.by):
                if c is not None:
                    self._at(m.table, c)
            if m.column is not None and m.aggregation == "count_distinct":
                self._at(m.table, m.column).repeats = True
            elif m.column is not None and m.aggregation != "count":
                self._at(m.table, m.column).number = True

    def of(self, table: str) -> list[Row]:
        """The rows of `table`: every column named in the calculations is on each (one of
        another table is read through its join, one value for the row)."""
        if table not in self._made:
            order = sorted(self._columns)
            at = random.Random(f"{self._seed}|{table}")
            count = _ROWS + 7 * sorted({t for t, _ in order} | {table}).index(table)
            self._made[table] = [
                {key: self._value(self._columns[key], at) for key in order} for _ in range(count)
            ]
        return self._made[table]

    def _value(self, column: _Column, at: random.Random) -> Value:
        if column.missing and at.random() < _MISSING:
            return None
        if column.words and not column.number:
            return at.choice([*sorted(column.words), *map(str, sorted(column.near)), _NONE_NAMED])
        near = [n + d for n in sorted(column.near) for d in (-1.0, -0.01, 0.0, 0.01, 1.0)]
        if column.repeats:
            return at.choice([*near, *_SIZES])
        size = at.choice(_SIZES) * at.uniform(0.5, 1.5)
        spread = [size, size, -size]
        return at.choice([*near, *spread] if near else spread)


def _as_number(value: Any) -> float | None:
    try:
        found = float(value)
    except TypeError, ValueError:
        return None
    return found if math.isfinite(found) else None


def _number(e: Expression, row: Row) -> float | None:
    if e.number is not None:
        return float(e.number)
    if e.column is not None:
        return _as_number(row[e.column.table, e.column.column])
    if e.mapped is not None:
        held = row[e.mapped.table, e.mapped.column]
        found = next((n.number for n in e.mapped.numbers if str(n.value) == held), None)
        found = e.mapped.otherwise if found is None else found
        return None if found is None else float(found)
    if e.sqrt is not None:
        x = _number(e.sqrt, row)
        return math.sqrt(x) if x is not None and x >= 0 else None
    if e.case is not None:
        for branch in e.case.branches:
            if _holds(branch.when, row):
                return _number(branch.then, row)
        return None if e.case.otherwise is None else _number(e.case.otherwise, row)
    if e.op is None or e.left is None or e.right is None:
        raise Uncomputed("definition")
    a, b = _number(e.left, row), _number(e.right, row)
    if a is None or b is None:
        return None
    if e.op == "+":
        return a + b
    if e.op == "-":
        return a - b
    if e.op == "*":
        return a * b
    return None if b == 0 else a / b


_COMPARED: dict[str, Callable[[Any, Any], bool]] = {
    "=": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
}


def _lasted(between: Between, row: Row) -> float | None:
    """The time between two dates of a row; not one picked among other rows."""
    ends = (between.start, between.end)
    if any(p.pick or p.filters or p.per for p in ends):
        raise Uncomputed("picked date")
    start, end = (_as_number(row[p.table, p.column]) for p in ends)
    if start is None or end is None:
        return None
    return (end - start) / _MINUTES[between.unit]


def _holds(c: Condition | ConditionTree, row: Row) -> bool:
    if isinstance(c, Condition):
        return _condition(c, row[c.table, c.column])
    if c.all_of:
        return all(_holds(x, row) for x in c.all_of)
    if c.any_of:
        return any(_holds(x, row) for x in c.any_of)
    if c.none_of:
        return not any(_holds(x, row) for x in c.none_of)
    if c.compared is not None:
        a = _number(c.compared.expression, row)
        b = c.compared.value if c.compared.other is None else _number(c.compared.other, row)
        return a is not None and b is not None and _COMPARED[c.compared.op](a, b)
    if c.columns is not None:
        one, two = (row[x.table, x.column] for x in (c.columns.column, c.columns.other))
        # (One of them compared with a day holds words where the other holds numbers.)
        return one is not None and two is not None and _COMPARED[c.columns.op](*_paired(one, two))
    raise Uncomputed("condition")


def _condition(c: Condition, held: Value) -> bool:
    if c.op == "is null":
        return held is None
    if c.op == "is not null":
        return held is not None
    if c.code_set is not None:
        raise Uncomputed(c.op)
    if held is None:  # in no comparison's rows, in a complement's
        return c.op in ("!=", "not in", "not like")
    values = c.value if isinstance(c.value, list) else [c.value]
    if c.op in ("like", "not like"):
        return any(_like(v, str(held)) for v in values) == (c.op == "like")
    pairs = [_paired(held, v) for v in values]
    if c.op == "in":
        return any(a == b for a, b in pairs)
    if c.op == "not in":
        return all(a != b for a, b in pairs)
    if c.op == "between":
        return pairs[0][0] >= pairs[0][1] and pairs[1][0] <= pairs[1][1]
    return _COMPARED[c.op](*pairs[0])


def _like(pattern: str, held: str) -> bool:
    """SQL's LIKE: % any run of characters, _ any one."""
    each = {"%": ".*", "_": "."}
    shape = "".join(each.get(c) or re.escape(c) for c in pattern)
    return re.fullmatch(shape, held, re.DOTALL) is not None


def _around(pattern: str) -> set[str]:
    """Texts that tell a pattern from another: what it says with nothing where any run of
    characters may stand, with something there, and with something before it and after it."""
    said = pattern.replace("%", "").replace("_", "o")
    apart = pattern.replace("%", "o").replace("_", "o")
    return {x for x in (said, apart, f"o{said}", f"{said}o", f"o{said}o") if x}


def _paired(held: Value, value: Value) -> tuple[Any, Any]:
    a, b = _as_number(held), _as_number(value)
    return (a, b) if a is not None and b is not None else (str(held), str(value))


def _computed(e: FigureFormula, figure: Callable[[int], float | None]) -> float | None:
    """Definition table derive.formula, on the figures of one group."""
    if e.measure is not None:
        return figure(e.measure)
    if e.number is not None:
        return e.number
    assert e.left is not None and e.right is not None
    a, b = _computed(e.left, figure), _computed(e.right, figure)
    if a is None or b is None:
        return None
    if e.op == "/":
        return None if b == 0 else a / b
    return a * b if e.op == "*" else a + b if e.op == "+" else a - b


def _figure(measures: Sequence[Measure], at: int, rows: _Rows) -> float | None:
    m = measures[at]
    if m.derive is not None:
        d = m.derive
        if d.formula is not None:
            if not all(i < at for i in d.reads()):
                raise Uncomputed("order")
            return _computed(d.formula, lambda i: _figure(measures, i, rows))
        if d.op not in ("ratio", "sum", "difference") or d.other is None:
            raise Uncomputed(d.op)
        if not (0 <= d.of < at and 0 <= d.other < at):
            raise Uncomputed("order")
        a, b = _figure(measures, d.of, rows), _figure(measures, d.other, rows)
        if a is None or b is None:
            return None
        if d.op == "ratio":
            return None if b == 0 else a / b
        return a + b if d.op == "sum" else a - b
    if m.table is None or m.aggregation is None:
        raise Uncomputed("measure")
    kept = [r for r in rows.of(m.table) if all(_holds(f, r) for f in m.filters)]
    if m.aggregation in ("first", "last"):
        if m.by is None or m.column is None or not kept:
            raise Uncomputed(m.aggregation)
        order = sorted(kept, key=lambda r: str(r[m.table or "", m.by or ""]))
        return _as_number(order[0 if m.aggregation == "first" else -1][m.table, m.column])
    if m.aggregation == "count" and m.column is None and m.expression is None and not m.between:
        return float(len(kept))
    if m.aggregation == "count_distinct" and m.column is not None:
        return float(len({r[m.table, m.column] for r in kept} - {None}))
    if m.between is not None:
        values = [_lasted(m.between, r) for r in kept]
    elif m.expression is not None:
        values = [_number(m.expression, r) for r in kept]
    elif m.column is not None:
        values = [_as_number(r[m.table, m.column]) for r in kept]
    else:
        raise Uncomputed(m.aggregation)
    held = [v for v in values if v is not None]
    if m.when_missing is not None and len(held) < len(kept):
        return None
    whole = len(kept) if m.denominator_scope == "all_rows" else len(held)
    if m.aggregation == "count":
        return float(len(held))
    if not held:
        return None
    if m.aggregation == "avg":
        return math.fsum(held) / whole
    if m.aggregation == "sum":
        return math.fsum(held)
    if m.aggregation in ("min", "max"):
        return min(held) if m.aggregation == "min" else max(held)
    raise Uncomputed(m.aggregation)
