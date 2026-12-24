"""(decided) What is said beside a document's calculation of its rows, by the definitions
(docs/engineering/query-compiler.md, the calculation's own conditions): the condition that
makes the calculation a share, said again, is left out; any other is every figure's; one that
asks for either of two numbers, or leaves the calculation one whatever the data hold, is
refused. A term that is a word of the calculation's name is first read by the rows the
calculation counts, and by where the question says it (`said_as_named`).

Read on the rows there may be, each written out: every value a column may hold with every
other's, each condition held to each by the interpreter's own reading of it (`holds`), a set
of rows a whole number with a bit for each. The product (core/query/restated_rows.py) compares
conditions by their bounds, and writes no row out: nothing is shared but the rule."""

import itertools
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from fractions import Fraction
from typing import Any

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.held import HeldDefinition
from core.query.spec import (
    Condition,
    ConditionTree,
    Derived,
    FigureFormula,
    InnerQuery,
    Measure,
    QuerySpec,
    RowsIn,
)
from core.query.value_probe import SAMPLE_ROWS

type Said = Condition | ConditionTree | RowsIn
# A column as the counted row reaches it (its table, its name, the relationships), or what no
# value of one tells: the rows of another table required (the table, no name, what is asked).
type At = tuple[str, str, Any]

_BOUNDS = {">": (0,), ">=": (0,), "<": (0,), "<=": (0,), "between": (0, 1)}


# Past so many conditions on what a calculation's figures are told apart by, the product tells
# nothing of them: not covered.
_MOST = 4


def asks_all(items: Iterable[Said]) -> Iterator[Said]:
    """Each condition every row kept meets, those of an all_of one by one."""
    for x in items:
        if isinstance(x, ConditionTree) and x.all_of:
            yield from asks_all(x.all_of)
        else:
            yield x


def _bounds_apart(items: Iterable[Said]) -> Iterator[Said]:
    """These, each bound of a range a condition of its own."""
    for x in asks_all(items):
        if isinstance(x, Condition) and x.op == "between":
            low, high = x.value
            yield x.model_copy(update={"op": ">=", "value": low})
            yield x.model_copy(update={"op": "<=", "value": high})
        else:
            yield x


def _leaves(x: Said) -> Iterator[Condition | RowsIn]:
    if isinstance(x, ConditionTree):
        for y in x.items:
            yield from _leaves(y)
    else:
        yield x


def _always(said: Said, x: Condition) -> bool:
    """Whether every row of `said` meets `x`, one of its conditions."""
    if not isinstance(said, ConditionTree):
        return said is x
    if said.none_of:
        return False
    met = [_always(y, x) for y in said.items]
    return any(met) if said.all_of else all(met)


def _written(c: Condition) -> list[str]:
    return c.value if isinstance(c.value, list) else [c.value]


def _numeric(column: ColumnKnowledge) -> bool:
    return column.type.startswith(("double", "bigint", "int", "decimal"))


def _numbers(column: ColumnKnowledge, called: list[Decimal]) -> Iterator[tuple[Decimal, bool]]:
    """A row of every number the conditions may tell apart: a grid of the last place any of
    them is written to, past them both ways, each there; between two of those only where the
    column's numbers may be: not known."""
    written = Decimal(1).scaleb(min(v.as_tuple().exponent for v in called))
    own = {"bigint": Decimal(1), "decimal(10,2)": Decimal("0.01")}.get(column.type)
    unit = max(written, own or written)
    low = (min(called) / unit).to_integral_value(ROUND_FLOOR) - 1
    high = (max(called) / unit).to_integral_value(ROUND_CEILING) + 1
    steps = int(high - low) + 1
    yield from ((unit * (low + i), True) for i in range(steps))
    if own is None or own < unit:
        yield from ((unit * (low + i) + (own or unit / 2), False) for i in range(steps))
        yield from ((unit * (low + i) - (own or unit / 2), False) for i in range(steps))


def _values(table: TableKnowledge, column: ColumnKnowledge, said: list[Condition]) -> dict:
    """The values a row may have of the column, each with whether the knowledge says a row of
    it is there: one listed is; none, never; of a column of more than are listed, any."""
    listed = list(column.values)
    whole = bool(listed) and table.rows is not None and table.rows <= SAMPLE_ROWS
    many = not listed and (table.rows is not None or column.role == "measure")
    found: dict[Any, bool] = {None: False}
    if _numeric(column):
        called = [Decimal(v) for c in said if "null" not in c.op for v in _written(c)]
        for value, there in _numbers(column, called or [Decimal(0)]):
            found[value] = found.get(value, False) or (many and there)
        return found
    texts = [v for c in said if "like" not in c.op and "null" not in c.op for v in _written(c)]
    texts = [*texts, *listed]
    patterns = {v: v.replace("%", "") for c in said if "like" in c.op for v in _written(c)}
    # What a pattern writes is a value called too, where no other text is of the pattern.
    own = [
        text
        for pattern, text in patterns.items()
        if text not in texts
        and not any(x != text and _is_of(column, x, pattern) for x in (*texts, *patterns.values()))
    ]
    found |= dict.fromkeys([*texts, *own], many)
    if not whole:
        # Every text of up to four of what the patterns write, and of any other: words looked
        # for anywhere in a text are there together, how one begins or ends is not known.
        parts = ["~", *dict.fromkeys(patterns.values())]
        anywhere = all(len(p) > 1 and p[0] == p[-1] == "%" for p in patterns)
        for n, glue in itertools.product((1, 2, 3, 4), ("", " ")):
            for some in itertools.product(parts, repeat=n if patterns else 1):
                text = glue.join(some)
                there = some == ("~",) or (anywhere and glue == " " and {*some} <= {*own})
                found[text] = found.get(text, False) or (many and there)
    return _apart(column, said, found | dict.fromkeys(listed, True))


def _is_of(column: ColumnKnowledge, text: str, pattern: str) -> bool:
    from oracle.interpreter import holds

    return holds("like", column, text, pattern)


def _apart(column: ColumnKnowledge, said: list[Condition], found: dict[Any, bool]) -> dict:
    """One value of each kind the conditions tell apart: there, where one of the kind is."""
    from oracle.interpreter import holds

    kinds: dict[tuple[bool, ...], Any] = {}
    for value, there in found.items():
        kind = tuple(holds(c.op, column, value, c.value) for c in said)
        if kind not in kinds or (there and not found[kinds[kind]]):
            kinds[kind] = value
    return {value: found[value] for value in kinds.values()}


@dataclass(frozen=True)
class Kept:
    """The rows a condition keeps, of those there may be, the columns it reads, and the
    numbers it compares one with."""

    rows: int
    reads: frozenset[At]
    bounds: frozenset[tuple[At, Decimal]]


class Rows:
    """The rows of `start` there may be, by what the conditions `own` (a calculation's) and
    `said` (beside it) read of them."""

    def __init__(self, snapshot: KnowledgeSnapshot, start: str, own: list[Said], said: list[Said]):
        self.snapshot, self.start = snapshot, start
        leaves = [x for c in (*own, *said) for x in _leaves(c)]
        self.values: dict[At, dict[Any, bool]] = {}
        for at in dict.fromkeys(map(self.at, leaves)):
            if not at[1]:
                self.values[at] = {True: False, False: False}
                continue
            table = snapshot.table(at[0])
            column = next(c for c in table.columns if c.name == at[1])
            of = [x for x in leaves if self.at(x) == at]
            self.values[at] = _values(table, column, of)
        self.count = 1
        self._place: dict[At, int] = {}
        for at, values in self.values.items():
            self._place[at] = self.count
            self.count *= len(values)
        self.every = (1 << self.count) - 1

    def known(self, kept: Sequence[Kept]) -> bool:
        """Whether a row the knowledge says is there is of all of these."""
        rows = _and([x.rows for x in kept], self.every)
        return bool(kept) and self.nowhere(rows, (), kept) is False

    def _bounds(self, c: Said) -> frozenset[tuple[At, Decimal]]:
        return frozenset(
            (self.at(x), Decimal(_written(x)[i]))
            for x in _leaves(c)
            if isinstance(x, Condition) and _numeric(self._column(x))
            for i in _BOUNDS.get(x.op, ())
        )

    def _column(self, c: Condition) -> ColumnKnowledge:
        return next(x for x in self.snapshot.table(c.table).columns if x.name == c.column)

    def at(self, x: Condition | RowsIn) -> At:
        if isinstance(x, RowsIn):
            return x.table, "", x.model_copy(update={"present": True}).model_dump_json()
        if x.table == self.start or x.via:
            return x.table, x.column, tuple(x.via)
        ways = [
            j.id
            for j in self.snapshot.joins
            if (j.child_table, j.parent_table) == (self.start, x.table)
        ]
        if len(ways) != 1:
            return x.table, "", x.model_dump_json()  # reached by no way, or by one not said
        return x.table, x.column, (ways[0],)

    def _of(self, at: At, values: Iterable[Any]) -> int:
        """The rows whose value there is one of these."""
        size, place = len(self.values[at]), self._place[at]
        block = sum(
            ((1 << place) - 1) << (i * place)
            for i, value in enumerate(self.values[at])
            if value in values
        )
        return block * (self.every // ((1 << (place * size)) - 1))

    def kept(self, x: Said) -> Kept:
        return Kept(self._kept(x), frozenset(map(self.at, _leaves(x))), self._bounds(x))

    def _kept(self, x: Said) -> int:
        from oracle.interpreter import holds

        if isinstance(x, ConditionTree):
            parts = [self._kept(y) for y in x.items]
            if x.all_of:
                return _and(parts, self.every)
            some = 0
            for rows in parts:
                some |= rows
            return some if x.any_of else self.every & ~some
        at = self.at(x)
        if isinstance(x, RowsIn) or not at[1]:
            return self._of(at, [getattr(x, "present", True)])
        column = self._column(x)
        number = column.type.startswith("double")
        kept = [
            v
            for v in self.values[at]
            if holds(x.op, column, float(v) if number and v is not None else v, x.value)
        ]
        return self._of(at, kept)

    def nowhere(self, rows: int, own: Iterable[Kept], said: Iterable[Kept]) -> bool | None:
        """Whether none of `rows`, told by a calculation's conditions and what is said beside
        it, can be: False where one the knowledge says is there is of them, None where only
        ones it does not say. Nor is a number both compare one with told of either."""
        if not rows:
            return True
        own, said = list(own), list(said)
        shared = {x for c in own for x in c.bounds} & {x for c in said for x in c.bounds}
        there = self.every
        for at in {at for x in (*own, *said) for at in x.reads}:
            known = [v for v, is_there in self.values[at].items() if is_there]
            there &= self._of(at, [v for v in known if (at, v) not in shared])
        return False if rows & there else None


def _and(parts: Iterable[int], every: int) -> int:
    for rows in parts:
        every &= rows
    return every


def _meets(a: At, b: At) -> bool:
    return a[:2] == b[:2] and (not a[1] or a[2] == b[2])


def _read_with(some: Iterable[Kept], others: Iterable[Kept]) -> bool:
    return any(_meets(a, b) for x in some for y in others for a in x.reads for b in y.reads)


def _about(on: Sequence[Kept], others: Iterable[Kept]) -> list[Kept]:
    """Those of `others` that say anything of the rows `on` tells apart: of a column of
    theirs, or of one read with it."""
    found: list[Kept] = []
    left = list(others)
    while near := [x for x in left if _read_with([x], [*on, *found])]:
        found += near
        left = [x for x in left if x not in near]
    return found


@dataclass
class _Figure:
    rows: Rows
    counts: str
    own: list[Kept]
    said: list[Kept]
    apart: list[Kept]

    def left(self, kept: Iterable[Kept]) -> int:
        return _and([x.rows for x in kept], self.rows.every)


def _parts(of: Sequence[Any]) -> Iterator[tuple[Any, ...]]:
    return itertools.chain.from_iterable(
        itertools.combinations(of, n) for n in range(1, len(of) + 1)
    )


def formula_of(f: FigureFormula, of: Sequence[Fraction]) -> Fraction:
    """The number a formula gives where its figures are these."""
    if f.measure is not None:
        return of[f.measure]
    if f.number is not None:
        return Fraction(str(f.number))
    a, b = (formula_of(x, of) for x in (f.left, f.right) if x is not None)
    return a + b if f.op == "+" else a - b if f.op == "-" else a * b if f.op == "*" else a / b


def _made_by(derive: Derived | None) -> str:
    """What a calculation's number is of its figures: the operation it says; of a formula, the
    one whose number it gives so many times over, tried on a few pairs of numbers: none, of
    one figure's own."""
    if derive is None or derive.formula is None:
        return derive.op if derive else ""
    tried = [(Fraction(a), Fraction(b)) for a, b in ((7, 3), (2, 5), (11, 13), (1, 4))]
    as_one = {"": lambda a, b: a, "ratio": lambda a, b: a / b, "difference": lambda a, b: a - b}
    for op, made in as_one.items():
        if len({formula_of(derive.formula, of) / made(*of) for of in tried}) == 1:
            return op
    from oracle.interpreter import uncovered

    raise uncovered("measures.formula", "no one operation of two figures")


class Calculation:
    """A document's calculation and what is said beside it, by place in `said`."""

    def __init__(self, snapshot: KnowledgeSnapshot, d: HeldDefinition, said: list[Said]) -> None:
        self.said = range(len(said))
        counted = [m for m in d.measures if m.derive is None]
        own = [list(_bounds_apart([*m.filters, *m.rows_in])) for m in counted]
        written = [x for conditions in own for x in conditions]
        rows = {m.table: Rows(snapshot, m.table, written, said) for m in counted}
        self.figures = []
        for m, conditions in zip(counted, own, strict=True):
            of = rows[m.table]
            counts = m.model_dump(exclude={"label", "filters", "rows_in"})
            kept = list(map(of.kept, conditions))
            self.figures.append(_Figure(of, str(counts), kept, list(map(of.kept, said)), []))
        for f, conditions in zip(self.figures, own, strict=True):
            f.apart = [
                x
                for x, asked in zip(f.own, conditions, strict=True)
                if not all(
                    any((x.rows, x.reads) == (y.rows, y.reads) for y in g.own)
                    if f.rows is g.rows
                    else asked in others
                    for g, others in zip(self.figures, own, strict=True)
                )
            ]
        self.op = _made_by(d.measures[-1].derive)
        self._asked = [Rows(snapshot, m.table, [], said) for m in counted]
        self._kept = [list(map(of.kept, said)) for of in self._asked]
        # Held to one number by its own conditions, it is not what is said that makes it one.
        self._of_one = [
            self._one_of(snapshot, m, said) if self._one_of(snapshot, m, x) is None else None
            for m, x in zip(counted, own, strict=True)
        ]
        rows_of = [m.model_copy(update={"aggregation": "count", "column": None}) for m in counted]
        self._rows_of = [
            str(m.model_dump(exclude={"label", "filters", "rows_in"})) for m in rows_of
        ]
        self._sums = [m.aggregation == "sum" for m in counted]

    @staticmethod
    def _one_of(snapshot: KnowledgeSnapshot, m: Measure, said: list[Said]) -> int | None:
        """Which condition said holds the column a figure adds up, or takes the average or the
        most of, to one number, where the knowledge lists none of its own but 0."""
        if m.aggregation in ("count", "count_distinct") or m.column is None:
            return None
        column = next(c for c in snapshot.table(m.table).columns if c.name == m.column)
        if any(Decimal(v) for v in column.values):
            return None
        return next(
            (
                i
                for i, one in enumerate(said)
                for x in _leaves(one)
                if isinstance(x, Condition)
                and (x.table, x.column, x.op in ("=", "in")) == (m.table, m.column, True)
                and len(_written(x)) == 1
                and Decimal(_written(x)[0])
                and _always(one, x)
            ),
            None,
        )

    @property
    def share(self) -> bool:
        return self.op == "ratio" and self._alike

    @property
    def _alike(self) -> bool:
        return len(self.figures) == 2 and self.figures[0].counts == self.figures[1].counts

    def no_row(self) -> bool:
        """Whether no row there may be is all that is said, by the values the knowledge and it
        name, not those the calculation does alone: a question of nothing."""
        return any(
            not _and([y.rows for y in (x, *_about([x], kept))], of.every)
            for of, kept in zip(self._asked, self._kept, strict=True)
            for x in kept
        )

    def of_the_figures(self, i: int) -> bool:
        """Whether what is said reads what the figures are told apart by."""
        return any(_read_with([f.said[i]], f.apart) for f in self.figures)

    # The number left.

    def _none(self, f: _Figure, said: Sequence[int]) -> tuple[bool | None, list[int]]:
        near = _about(f.own, [f.said[i] for i in said])
        by = [i for i in said if f.said[i] in near]
        if not f.left(f.own) & ~f.left(near):
            return False, []  # it takes none of its rows
        found = f.rows.nowhere(f.left([*f.own, *near]), f.own, near)
        return found, [] if found is False else by

    def _same(self, said: Sequence[int]) -> tuple[bool | None, list[int]]:
        if not self._alike:
            return False, []
        f, g = self.figures
        apart = f.left(f.own) ^ g.left(g.own)
        near = _about([*f.own, *g.own], [f.said[i] for i in said])
        by = [i for i in said if f.said[i] in near]
        if not apart & ~f.left(near):
            return False, []  # nor of those the two are told apart by
        found = f.rows.nowhere(apart & f.left(near), [*f.own, *g.own], near)
        return found, [] if found is False else by

    def _one_value(self, said: Sequence[int]) -> tuple[bool | None, list[int]]:
        """Whether a column held to one number leaves the calculation one: every figure is it,
        or a sum of it is the rows it is over, so many times."""
        by = [
            i if i in said and f.left(f.own) & ~f.said[i].rows else None
            for i, f in zip(self._of_one, self.figures, strict=True)
        ]
        sums = [i is not None and its_sum for i, its_sum in zip(by, self._sums, strict=True)]
        if not any(sums) and None not in by:
            return True, [i for i in by if i is not None]
        if self.op != "ratio" or not any(sums):
            return False, []
        counts = [
            rows if its_sum else f.counts
            for f, rows, its_sum in zip(self.figures, self._rows_of, sums, strict=True)
        ]
        left = [f.left([*f.own, *(f.said[i] for i in said)]) for f in self.figures]
        alike = counts[0] == counts[1] and left[0] == left[1]
        return alike, [i for i in by if i is not None] if alike else []

    def one_number(self, said: Sequence[int]) -> tuple[bool | None, list[int]]:
        """Whether the number is one whatever the data hold, on the rows said, and by which."""
        if (one := self._one_value(said))[0]:
            return one
        none = [self._none(f, said) for f in self.figures]
        same = self._same(said)
        if self.op == "difference":
            each = [holds for holds, _ in none]
            both = False if False in each else None if None in each else True
            by = [i for _, of in none for i in of] if both is not False else []
            return _either([(both, by), same])
        return _either([*none, same])

    def one_left(self, said: Sequence[int]) -> list[int]:
        """What is said that leaves, or may leave, one of the figures no row."""
        return _either([self._none(f, said) for f in self.figures])[1]

    # What is said again.

    def one_figures(self, said: Sequence[int], beside: Sequence[int]) -> bool:
        """Whether some of `said` is, or may be, what one figure alone is counted on."""
        for f, some in itertools.product(self.figures, _parts(said)):
            asked = [f.said[i] for i in some]
            others = [f.said[i] for i in (*beside, *(i for i in said if i not in some))]
            near = _about(asked, others)
            if f.rows.nowhere(f.left(near) & ~f.left(asked), (), [*asked, *near]):
                continue  # it says nothing more than the rest does
            both = [*others, *(x for x in f.own if x not in f.apart)]
            for own in _parts(f.apart):
                near = _about([*asked, *own], both)
                differ = (f.left(asked) ^ f.left(own)) & f.left(near)
                its = [*own, *(x for x in near if x in f.own)]
                more = [*asked, *(x for x in near if x not in f.own)]
                if f.rows.nowhere(differ, its, more) is not False:
                    return True
        return False

    def said_again(self, some: Sequence[int], beside: Sequence[int]) -> bool:
        """Whether `some` makes of the one set of a share's rows exactly the other."""
        f, g = self.figures
        asked = [f.said[i] for i in some]
        near = _about([*f.own, *g.own, *asked], [f.said[i] for i in beside])
        own, given = [*f.own, *g.own], f.left(near)
        # A figure of no row there may be is made so by the calculation, not by what is said.
        return any(
            f.rows.nowhere(
                (f.left([*wide.own, *asked]) ^ f.left(narrow.own)) & given, own, [*asked, *near]
            )
            for narrow, wide in ((f, g), (g, f))
            if f.left(narrow.own)
        )


def _either(found: list[tuple[bool | None, list[int]]]) -> tuple[bool | None, list[int]]:
    for holds in (True, None):
        if by := [i for one, of in found if one is holds for i in of]:
            return holds, by
    return False, []


def _said_again(
    snapshot: KnowledgeSnapshot, d: HeldDefinition, beside: list[Said], wide: list[Said]
) -> list[int]:
    """The places, in `beside` and then `wide`, of what is the calculation's own said again:
    or Undefined where what is said is neither that nor a narrowing."""
    from oracle.interpreter import Undefined, uncovered

    if not beside and not wide:
        return []
    it = Calculation(snapshot, d, [*beside, *wide])
    if it.no_row():
        return []
    apart = [i for i in it.said if it.of_the_figures(i)]
    rest = [i for i in it.said if i not in apart]
    if len(apart) > _MOST:
        raise uncovered("held.rows", "conditions past those told")

    def why(said: list[int], own: list[int]) -> str:
        """Why the calculation of the rows `said` is not told: "" where it is one number of
        theirs. `own`: what no figure of it may be counted on already."""
        if own and it.one_figures(own, [*rest, *(i for i in said if i not in own)]):
            return "held.rows_unsettled"
        one, by = it.one_number([*said, *rest])
        if one:
            return "held.rows_constant"
        # Of the whole question, on a column nothing is known of, it is as it is written.
        settled = min(by, default=0) >= len(beside) and not any(
            f.rows.known([f.said[i] for i in by]) for f in it.figures
        )
        if one is None and set(by) & set(said) and not settled:
            return "held.rows_unsettled"
        return "held.rows_unsettled" if set(it.one_left([*said, *rest])) & set(own) else ""

    told = why([], []) or why(apart, [i for i in apart if i < len(beside)])
    if not told:
        return []
    if it.share:
        for n in range(1, len(apart) + 1):
            found = [
                some
                for some in itertools.combinations(apart, n)
                if it.said_again(some, [i for i in it.said if i not in some])
                and not why(left := [i for i in apart if i not in some], left)
            ]
            if len(found) == 1:
                return list(found[0])
            if found:
                break
    raise Undefined(told, d.term)


def said_read[Q: (QuerySpec, InnerQuery)](
    snapshot: KnowledgeSnapshot, query: Q, held: dict[str, HeldDefinition]
) -> Q:
    """`query` with what it says of the rows of each calculation it refers to read: what is
    the calculation's own left out, of the whole question's kept by its other figures."""
    from oracle.interpreter import Undefined

    asked = {
        i: held[m.definition]
        for i, m in enumerate(query.measures)
        if m.definition in held and held[m.definition].kind == "measures"
    }
    wide = list(asks_all([*query.filters, *getattr(query, "rows_in", [])]))
    beside = {i: list(asks_all([*m.filters, *m.rows_in])) for i, m in enumerate(query.measures)}
    own: dict[int, list[int]] = {}
    changed = set()
    for i, d in asked.items():
        again = _said_again(snapshot, d, beside[i], wide)
        own[i] = [x - len(beside[i]) for x in again if x >= len(beside[i])]
        if own[i] and isinstance(query, InnerQuery):
            raise Undefined("held.rows_constant", "of the groups there are too")
        if any(x < len(beside[i]) for x in again):
            beside[i] = [x for k, x in enumerate(beside[i]) if k not in again]
            changed.add(i)
    moved = sorted({x for places in own.values() for x in places})
    for i, m in enumerate(query.measures):
        if m.derive is None and (more := [wide[x] for x in moved if x not in own.get(i, [])]):
            beside[i] += more
            changed.add(i)
    measures = [_saying(m, beside[i]) if i in changed else m for i, m in enumerate(query.measures)]
    if moved:
        query = _saying(query, [x for k, x in enumerate(wide) if k not in moved])
    return query.model_copy(update={"measures": measures})


@dataclass(frozen=True)
class Named:
    """A concept people defined, by its word, the table `of` whose rows it is some of, and
    which; whether the question says it outside of the names of the calculations it asks, and
    which of these it names; each of them with the conditions of its figures beside them
    (`beside`), wherever it writes them; and what the knowledge calls by the word: the tables a
    row of which is one, and the columns that name one (`rows`, `keys`)."""

    word: str
    of: str
    said: tuple[Condition, ...]
    outside: bool
    asked: frozenset[str]
    beside: Mapping[str, HeldDefinition]
    rows: frozenset[str] = frozenset()
    keys: frozenset[tuple[str, str]] = frozenset()


def _counted(label: str) -> str:
    """A label without the count it ends with."""
    return label.strip().removesuffix("건수").strip()


def said_as_named(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, held: dict[str, HeldDefinition], named: Named
) -> QuerySpec:
    """`spec`, counting within the one term of `named`, with the term's conditions in its place
    wherever they are to hold: none of a calculation called by its word that counts some of its
    rows by it; or Undefined where the word says neither."""
    from oracle.interpreter import Undefined

    # All of its conditions one thing said, never a part of them alone.
    every = ConditionTree(all_of=[*named.said])
    term = ConditionTree(any_of=[every, every])
    measures = list(spec.measures)
    calculated = {i: held[m.definition] for i, m in enumerate(measures) if m.definition}
    names = [d.term for d in calculated.values()]

    def says(label: str, *names: str) -> bool:
        """Whether a label says the word, once the names it holds are taken out."""
        for name in sorted(names, key=len, reverse=True):
            label = label.replace(name, "|")
        return named.word in label

    def rows_of(i: int) -> str:
        """The calculation's rows that are the term's: "all", "some", none ("no"), or none and
        whether they are to be not said ("which"), by no condition beside it either."""
        d = calculated[i]
        it = Calculation(snapshot, named.beside[d.id], [term, *spec.filters, *measures[i].filters])
        within = [not f.left(f.own) & ~f.said[0].rows for f in it.figures]
        if any(within):
            return "all" if all(within) else "some"
        if all(not f.left([*f.own, *f.said[1:]]) & ~f.said[0].rows for f in it.figures):
            return "no"
        parts = [m for m in named.beside[d.id].measures if m.derive is None]
        # The person's own number: a count, or what is counted by a condition, of that table's
        # rows, all on one, where the term's are some of them.
        if not any(f.apart for f in it.figures) and all(
            m.table == named.of
            and (f.own or m.aggregation in ("count", "count_distinct"))
            and not f.said[0].rows & ~f.left(f.own)
            for f, m in zip(it.figures, parts, strict=True)
        ):
            return "no"
        # What the document calls each figure; one number of two sets of rows calls neither.
        labels = [m.label for m in d.measures if m.derive is None]
        if len(labels) != len(it.figures):
            labels = [""] * len(it.figures)
        if any(
            f.own and _counted(x) == named.word for f, x in zip(it.figures, labels, strict=True)
        ):
            return "which"
        names_ = [d.term] if len(it.figures) == 1 else []

        def all_there_are(f: _Figure, m: Measure, label: str) -> bool:
            """Whether a figure is of all there are, by no condition, of what the word calls."""
            if f.own:
                return False
            once = m.aggregation == "count_distinct"
            if named.of in named.rows and (
                m.table in named.rows or (once and (m.table, m.column) in named.keys)
            ):
                return True
            leads = any(
                (j.child_table, j.pairs[0][0], j.parent_table) == (m.table, m.column, named.of)
                for j in snapshot.joins
            )
            if not ((once and leads) or (m.aggregation == "count" and m.table == named.of)):
                return False
            pieces = [*label.replace(d.term, "|").split("|"), *names_]
            return any(_counted(x.partition("(")[0]).endswith(named.word) for x in pieces)

        over = [*zip(it.figures, parts, labels, strict=True)][1 if it.op == "ratio" else 0 :]
        return "no" if all(all_there_are(*x) for x in over) else "which"

    def of_it(i: int, whole: Sequence[Said] = ()) -> bool:
        """Whether a figure's rows are the term's by what is written of them, and of the whole
        question."""
        m = measures[i]
        if m.used_terms:
            return True
        if i not in calculated:
            of = Rows(snapshot, m.table, [*m.filters, *whole], [term])
            rows = [of.kept(x).rows for x in (*m.filters, *whole)]
            return not _and(rows, of.every) & ~of.kept(term).rows
        beside = named.beside[calculated[i].id]
        it = Calculation(snapshot, beside, [term, *whole, *m.filters])
        return all(not f.left([*f.own, *f.said[1:]]) & ~f.said[0].rows for f in it.figures)

    def part(i: int) -> str:
        """What the word is of the calculation as a word of its name; "" where it is said of
        the rows as any condition is."""
        others = [j for j, m in enumerate(measures) if j != i and m.derive is None]
        if named.word not in calculated[i].term:
            return ""
        found, by_name = rows_of(i), calculated[i].id in named.asked
        # Said outside of the name, it is what the calculation counts by where nothing names it.
        if found == "which" or (found == "some" and named.outside and not by_name):
            return found
        # Said so of a figure beside that is of it, it is said of that one.
        of_another = any(says(measures[j].label, *names) or of_it(j) for j in others)
        return found if by_name and (not named.outside or of_another) else ""

    alone = {i: found for i in calculated if (found := part(i))}

    def hold(i: int, *, held_to: bool = True) -> None:
        more = [term] if held_to else []
        measures[i] = measures[i].model_copy(
            update={"used_terms": [], "filters": [*measures[i].filters, *more]}
        )

    for i, m in enumerate(measures):
        if m.used_terms and alone.get(i) == "which":
            raise Undefined("held.name_unsettled", named.word)
        if m.used_terms:
            hold(i, held_to=alone.get(i) != "some")
    if not spec.used_terms:
        return spec.model_copy(update={"measures": measures})
    if "which" in alone.values():
        raise Undefined("held.name_unsettled", named.word)
    if "some" not in alone.values():
        filters = [*spec.filters, term]
        return spec.model_copy(update={"measures": measures, "filters": filters, "used_terms": []})
    for i, m in enumerate(measures):
        if alone.get(i) == "some":
            continue
        if says(m.label, *names) or alone.get(i) == "no":
            hold(i)
        elif not of_it(i, spec.filters):
            raise Undefined("held.beside_unsettled", m.label)
    return spec.model_copy(update={"measures": measures, "used_terms": []})


def twice_asked(measures: Iterable[Measure]) -> bool:
    """Whether two of these are one figure, but for their labels and an all_of written out."""
    seen = [m.model_copy(update={"label": "", "filters": [*asks_all(m.filters)]}) for m in measures]
    return any(m in seen[:i] for i, m in enumerate(seen))


def _saying[S: (QuerySpec, InnerQuery, Measure)](of: S, said: list[Said]) -> S:
    rows = [x for x in said if isinstance(x, RowsIn)]
    update: dict[str, Any] = {"filters": [x for x in said if not isinstance(x, RowsIn)]}
    if rows or getattr(of, "rows_in", None):
        update["rows_in"] = rows
    return of.model_copy(update=update)
