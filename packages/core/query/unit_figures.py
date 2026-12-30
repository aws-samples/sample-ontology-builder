"""What the numbers of a spec are made of, as far as the unit they are in goes: which of its figures
and breakdowns are amounts kept in a unit a document says, and which of those can be given in the
other unit it says (core.query.kept_units turns them).

A number is followed through all that makes it (`Number`): an amount added to one of its unit is in
that unit, one divided by another in none, one times how many there were in its own; a number the
spec writes that multiplies one, or stands beside it, makes it its writer's to say what it is in,
and is known for what turns the unit where it is just that. A figure made of others, or of an inner
query's, is made of what those are (`Figures`).
"""

from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from fractions import Fraction
from typing import Any, Literal

from core.knowledge.model import MetricKnowledge
from core.query.document_units import Turn
from core.query.plan.expression import exact
from core.query.plan.held import _walk
from core.query.rows_counted import At
from core.query.spec import (
    RANK_OPS,
    Condition,
    ConditionTree,
    Derived,
    Dimension,
    Expression,
    FigureFormula,
    InnerQuery,
    Measure,
    MeasureCompare,
    NumbersCompared,
    QuerySpec,
)

type Column = tuple[str, str]
# One unit as another gives it: what turns a value of the one into one of the other.
type Way = tuple[Turn, int]
# What a figure or a breakdown is in: the unit it is given in, by its writer's own turning or by
# the code's to come (`open`); the one it is kept in; or neither for certain.
type State = Literal["given", "open", "kept", "unsure"]
type Level = QuerySpec | InnerQuery

COUNTS = frozenset({"count", "count_distinct"})
_SQUARED = frozenset({"var_pop", "var_samp"})


@dataclass(frozen=True)
class Number:
    """A number of a spec, as far as its unit goes."""

    # The units it is of, each by what turns it, and to which power.
    of: Mapping[Way, int] = field(default_factory=dict)
    # What it is multiplied by that the spec writes; None: by no one number.
    times: Fraction | None = Fraction(1)
    # Whether it is a number the spec writes and nothing else.
    written: bool = False
    # Whether a number the spec writes multiplies an amount of a unit, or stands beside one, and
    # whether that is just what turns the unit.
    own: bool = False
    turned: bool = False
    # Whether it is in no unit a reader would name: one added to another, the logarithm of one.
    mixed: bool = False
    # The figures and breakdowns of the data it is made of, where those have a unit.
    reads: frozenset[At] = frozenset()

    @property
    def nothing(self) -> bool:
        """0, which is so much in every unit."""
        return self.written and self.times == 0

    @property
    def plain(self) -> bool:
        """An amount of a unit, with nothing of its writer's own to it."""
        return bool(self.of) and not (self.own or self.mixed)

    @property
    def share(self) -> Fraction:
        """What it is multiplied by to be in the units it is given in."""
        share = Fraction(1)
        for way, power in self.of.items():
            share *= share_of(way) ** power
        return share


_NO_UNIT = Number()


def share_of(way: Way) -> Fraction:
    """What a value kept in a unit is multiplied by to be in the one it is given in."""
    op, by = way
    return Fraction(1, by) if op == "/" else Fraction(by)


def _written(number: float) -> Number:
    return Number(times=Fraction(exact(number)), written=True)


def _of_any(*among: Number) -> dict[str, Any]:
    """What is so of numbers together where it is of one of them."""
    said = {name: any(getattr(x, name) for x in among) for name in ("own", "turned", "mixed")}
    return {**said, "reads": frozenset().union(*(x.reads for x in among))}


def _product(a: Number, b: Number, power: Literal[1, -1] = 1) -> Number:
    """One number multiplied by another, or divided by it."""
    powers = Counter(dict(a.of))
    for way, n in b.of.items():
        powers[way] += n * power
    of = {way: n for way, n in powers.items() if n}
    times = None
    if a.times is not None and b.times is not None and (power == 1 or b.times):
        times = a.times * b.times**power
    said = _of_any(a, b)
    for amount, number, by in ((a, b, power), (b, a, 1)):
        size = None if number.times is None else abs(number.times)
        if amount.of and not number.of and size != 1:
            said["own"] = True
            said["turned"] |= bool(size) and size**by in {share_of(way) for way in amount.of}
    made = Number(of, times, written=a.written and b.written, **said)
    if made.own and made.of and times is not None and abs(times) == made.share:
        return replace(made, turned=True)
    return made


def _sum(a: Number, b: Number, sign: Literal[1, -1] = 1) -> Number:
    """One number added to another, or taken from it."""
    if a.written and b.written:
        times = None if a.times is None or b.times is None else a.times + sign * b.times
        return Number(times=times, written=True)
    return _alike(a, b)


def _alike(*among: Number) -> Number:
    """Numbers added, or one of which is taken: in one unit where each of them is in it."""
    said = _of_any(*among)
    kept = [x for x in among if not x.nothing] or [*among[:1]]
    sizes = {None if x.times is None else abs(x.times) for x in kept}
    one = next(iter(sizes)) if len(sizes) == 1 else None
    of = next((x.of for x in kept if x.of), {})
    if not of:
        # (Of numbers written, one or another taken of each row: a mark of it, or its weight.)
        return Number(times=one if all(x.written for x in kept) else Fraction(1), **said)
    if any(x.of != of for x in kept):
        return Number(of, None, **{**said, "own": True, "mixed": True})
    return Number(of, one, **said)


def _function(name: str, *of: Number) -> Number:
    """A function of numbers: without its sign an amount is in the unit it was, and any other of
    an amount is in none."""
    if name == "abs":
        return of[0]
    said, amount = _of_any(*of), next((x.of for x in of if x.of), {})
    if amount:
        return Number(amount, None, **{**said, "own": True, "mixed": True})
    return Number(times=None if all(x.written for x in of) else Fraction(1), **said)


def _combined(op: str | None, a: Number, b: Number) -> Number:
    if op in ("+", "-"):
        return _sum(a, b, 1 if op == "+" else -1)
    return _product(a, b, 1 if op == "*" else -1)


class Figures:
    """The figures and breakdowns of a spec, and those of them to be turned (`open`).

    `spec` is as it is written, `whole` as its definitions compute it, the figures as written first
    among those. `ways`: what turns the values of each column of a unit; `asked`: whether a figure
    or a breakdown of such columns is asked for as they are kept. `before`: the spec is one kept
    from before, whose writer was told nothing of units; `told`: whether the question says in which
    unit a number was written that is compared with an amount given such a share."""

    def __init__(
        self,
        spec: QuerySpec,
        whole: QuerySpec,
        metrics: Iterable[MetricKnowledge],
        ways: Mapping[Column, Way],
        *,
        asked: Callable[[Measure | Dimension, Collection[Column]], bool] = lambda *_: False,
        before: bool = False,
        told: Callable[[object, Fraction], bool] = lambda *_: True,
    ) -> None:
        self.spec, self.whole, self.ways = spec, whole, ways
        self.asked, self.before, self.told = asked, before, told
        self.metrics = {m.id: m for m in metrics}
        self._found: dict[At, Number] = {}
        self.open = {at for at in self.places() if self._state(at) == "open"}
        self._leave_apart()

    # What stands where.

    def places(self) -> Iterator[At]:
        """The figures and breakdowns the spec's writer wrote."""
        for level, inside in levels(self.spec):
            for name in ("measures", "dimensions"):
                yield from ((*inside, name, i) for i in range(len(getattr(level, name))))

    def part(self, at: At) -> Measure | Dimension:
        found: Any = self.whole
        for name in at:
            found = found[name] if isinstance(name, int) else getattr(found, name)
        assert isinstance(found, Measure | Dimension)
        return found

    def of_data(self, at: At) -> bool:
        """Whether a figure is of rows of the data: made of no others, nor of an inner query's."""
        part = self.part(at)
        made = isinstance(part, Measure) and (part.derive or part.labels)
        return not made and part.table != "over"

    def columns(self, at: At) -> list[Column]:
        """The columns of a unit that a figure or a breakdown is made of the values of."""
        part = self.part(at)
        metric = self.metrics.get(part.metric or "") if isinstance(part, Measure) else None
        if isinstance(part, Measure) and part.expression is not None:
            read = [*values_of(part.expression)]
        elif metric is not None:
            read = [(metric.table, metric.target_column or "")]
        else:
            read = [(part.table or "", part.column or "")]
        return [c for c in dict.fromkeys(read) if c in self.ways]

    # What each is made of.

    def number(self, at: At) -> Number:
        """What a figure or a breakdown is to what reads it: one of the data an amount of its
        unit, whatever it is made of; else as it is made."""
        own = self.own(at)
        if not self.of_data(at):
            return own
        return Number(own.of, reads=frozenset({at})) if own.of else _NO_UNIT

    def own(self, at: At) -> Number:
        """The same, as its fields write it."""
        if at not in self._found:
            self._found[at] = _NO_UNIT  # (one made of itself is no plan's)
            part = self.part(at)
            self._found[at] = (
                self._broken(part) if isinstance(part, Dimension) else self._figure(at, part)
            )
        return self._found[at]

    def _broken(self, d: Dimension) -> Number:
        made = d.labels or d.rows_in or d.time_grain or d.membership
        return _NO_UNIT if made else self.column(d.table, d.column)

    def _figure(self, at: At, m: Measure) -> Number:
        if m.derive is not None:
            return self._derived(at, m.derive)
        if m.labels is not None or m.gap is not None or m.between is not None:
            return _NO_UNIT
        metric = self.metrics.get(m.metric or "")
        how = metric.aggregation if metric else m.aggregation
        table, column = (metric.table, metric.target_column) if metric else (m.table, m.column)
        if how in COUNTS:
            made = _NO_UNIT
        elif m.expression is not None:
            made = self.value(m.expression)
        else:
            made = self.column(table, column)
        if how in _SQUARED:
            made = replace(made, of={way: 2 * n for way, n in made.of.items()})
        below = self.metrics.get(m.divide_by or (metric.divide_by if metric else None) or "")
        if below is None or below.aggregation in COUNTS:
            return made
        by = self.column(below.table, below.target_column)
        divided = _product(made, by, -1)
        # (What a ratio is divided by is its metric's: the spec has no place to turn that.)
        return replace(divided, mixed=divided.mixed or bool(by.of and divided.of))

    def _derived(self, at: At, d: Derived) -> Number:
        def of(place: int) -> Number:
            return self.number((*at[:-1], place))

        if d.formula is not None:
            return _computed(d.formula, of)
        one = of(d.of)
        if d.op in RANK_OPS or (d.op in ("share", "change_rate") and d.other is None):
            return Number(reads=one.reads)
        if d.other is None:
            return one  # added up, or read again, along time
        other = of(d.other)
        if d.op == "ratio":
            return _product(one, other, -1)
        apart = _sum(one, other, 1 if d.op == "sum" else -1)
        return _product(apart, other, -1) if d.op == "change_rate" else apart

    def column(self, table: str | None, column: str | None) -> Number:
        if table == "over" and self.whole.over is not None and column:
            name = {"m": "measures", "d": "dimensions"}.get(column[0], "")
            place = int(column[1:]) if column[1:].isdigit() else -1
            within = getattr(self.whole.over, name, ())
            return self.number(("over", name, place)) if 0 <= place < len(within) else _NO_UNIT
        way = self.ways.get((table or "", column or ""))
        return Number({way: 1}) if way is not None else _NO_UNIT

    def value(self, e: Expression) -> Number:
        """A number computed on each row."""
        if e.column is not None:
            return self.column(e.column.table, e.column.column)
        if e.number is not None:
            return _written(e.number)
        if e.left is not None and e.right is not None:
            return _combined(e.op, self.value(e.left), self.value(e.right))
        if e.case is not None:
            otherwise = [e.case.otherwise] if e.case.otherwise is not None else []
            return _alike(*(self.value(x) for x in [b.then for b in e.case.branches] + otherwise))
        if e.mapped is not None:
            # A column's values as numbers its writer gives them: marks of the rows, or weights.
            read = {abs(x.number) for x in e.mapped.numbers} | {abs(e.mapped.otherwise or 0)}
            return Number(times=Fraction(1) if read <= {0, 1} else None)
        if e.rounded is not None:
            of = self.value(e.rounded.of)
            return replace(of, own=True) if of.of else _NO_UNIT
        if e.applied is not None:
            return _function(e.applied.name, *(self.value(x) for x in e.applied.numbers()))
        if e.sqrt is not None:
            return _function("sqrt", self.value(e.sqrt))
        return _NO_UNIT if e.elapsed is not None else Number(mixed=True)

    # Which are to be turned.

    def _state(self, at: At) -> State | None:
        """What a figure or a breakdown of the data is in; None: in no unit a document says."""
        own, part = self.own(at), self.part(at)
        if not own.of or not self.of_data(at):
            return None
        if not own.plain:
            return "given" if own.turned and not own.mixed else "unsure"
        defined = part.definition is not None or part.held is not None
        listed = isinstance(part, Measure) and part.aggregation == "list"
        untold = not self._told(_edges(part), own)
        stays = defined or listed or untold or self.asked(part, self.columns(at))
        return "kept" if stays else "open"

    def _told(self, compared: Iterable[object], amount: Number) -> bool:
        """Whether it is known in which unit the numbers were written that an amount is compared
        with: by what its writer was told, or else by the question's own."""
        return not self.before or all(self.told(x, amount.share) for x in compared)

    def state(self, at: At) -> State | None:
        """The same once it is known which are turned."""
        state = self._state(at)
        return state if state != "open" else "given" if at in self.open else "kept"

    def states(self, number: Number) -> set[State]:
        """What the figures a number is made of are in."""
        return {state for at in number.reads if (state := self.state(at)) is not None}

    def given(self, number: Number) -> bool:
        """Whether a number made of figures is in the unit they are given in, and in no other of
        its writer's."""
        return number.plain and self.states(number) == {"given"}

    def _leave_apart(self) -> None:
        """Leaves as they are kept the figures that would be turned beside others that are not."""
        made, more = [*self._made()], True
        while more:
            more = False
            for one in made:
                stays = one.mixed or one.turned or (one.own and self.before)
                among = self.states(one)
                if (stays or len(among) > 1 or "unsure" in among) and self.open & one.reads:
                    self.open -= one.reads
                    more = True

    def _made(self) -> Iterator[Number]:
        """What is made of the data's figures: others, and what two of them are compared as."""
        for level, inside in levels(self.whole):
            for i in range(len(level.measures)):
                at: At = (*inside, "measures", i)
                if not self.of_data(at):
                    yield self.own(at)
            for c in _figures_compared(level):
                one = self.number((*inside, "measures", c.measure))
                if c.other is not None:
                    yield _sum(one, self.number((*inside, "measures", c.other)), -1)
                elif not self._told([c.value], one):
                    yield replace(one, mixed=True)
        for one, numbers in self._read_again():
            if one.reads and not self._told(numbers, one):
                yield replace(one, mixed=True)

    def _read_again(self) -> Iterator[tuple[Number, Iterable[object]]]:
        """What the question over an inner one keeps rows by, or breaks them down by, with the
        numbers it compares each with."""
        if self.whole.over is None:
            return
        for d in self.whole.dimensions:
            yield self.column(d.table, d.column), _edges(d)
        for _, node in _walk(self.whole.model_copy(update={"over": None})):
            if isinstance(node, Condition):
                among = node.value if isinstance(node.value, list) else [node.value]
                yield self.column(node.table, node.column), among
            elif isinstance(node, NumbersCompared) and node.value is not None:
                yield self.value(node.expression), [node.value]

    def shown(self, at: At) -> State | None:
        """What a figure or a breakdown the answer shows is in."""
        if self.of_data(at):
            return self.state(at)
        own = self.own(at)
        among = self.states(own)
        return next(iter(among)) if own.plain and len(among) == 1 else None


def _edges(part: Measure | Dimension) -> list[float]:
    """The numbers the ranges of a breakdown begin and end at."""
    return (part.bins or []) if isinstance(part, Dimension) else []


def levels(spec: QuerySpec) -> list[tuple[Level, At]]:
    """The question and the query inside it, each with where it stands."""
    return [(spec, ()), *([(spec.over, ("over",))] if spec.over is not None else [])]


def _computed(f: FigureFormula, of: Callable[[int], Number]) -> Number:
    if f.measure is not None:
        return of(f.measure)
    if f.number is not None:
        return _written(f.number)
    assert f.left is not None and f.right is not None
    return _combined(f.op, _computed(f.left, of), _computed(f.right, of))


def values_of(e: Expression) -> Iterator[Column]:
    """The columns whose own values a number of the row is made of."""
    if e.column is not None:
        yield e.column.table, e.column.column
    parts = [e.left, e.right, e.sqrt]
    parts += [e.rounded.of] if e.rounded is not None else []
    parts += [e.applied.of] if e.applied is not None else []
    if e.case is not None:
        parts += [*(b.then for b in e.case.branches), e.case.otherwise]
    for part in parts:
        if part is not None:
            yield from values_of(part)


def _figures_compared(level: Level) -> Iterator[MeasureCompare]:
    """Each figure of a level compared with a number or another: by the groups kept, and by the
    labels a group's figures give it."""

    def within(tree: Condition | ConditionTree) -> Iterator[MeasureCompare]:
        if isinstance(tree, ConditionTree):
            if tree.figure is not None:
                yield tree.figure
            for inner in tree.items:
                yield from within(inner)

    yield from level.compare
    for m in level.measures:
        for branch in m.labels.branches if m.labels is not None else ():
            yield from within(branch.when)
