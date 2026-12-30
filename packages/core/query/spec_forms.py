"""A spec's parts in one form: what each of them is, whichever way its writer wrote it and
wherever in the spec it stands. A follow-up's edit is compared with the spec before it by these
(spec_edit): read for how it was written, one that lost nothing was sent back.

One form is given to

- a condition or a number of the row a person or a document defined: referred to by its id, or
  written out as what it says (`written_out`);
- a metric that is one figure of a table's rows and no more, or that figure (`as_measured`);
- one number computed on each row, whatever steps it is computed in (`as_there`);
- the columns of an inner question's rows, named by their places in it (d0, m0), which one added
  before them moves (`_read_through`, `_places`);
- a column read by the one relationship there is, named or not (`_by_one_way`);
- a figure made of others, and the groups it is of: what those are, wherever they stand
  (`measure_of`);
- the days a column is held to: by a period, by conditions, or by both (`days_on`).
"""

import json
from collections.abc import Callable, Hashable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from typing import Any, NamedTuple, cast

from pydantic import BaseModel

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.knowledge.sql import is_time
from core.query.counted_days import day_written
from core.query.held import split_tag
from core.query.over_columns import as_inner_columns
from core.query.plan.held import (
    Node,
    _columns_in,
    _rewritten,
    _routes_in,
    _walk,
    canonical,
    collapsed,
    one_thing,
)
from core.query.plan.periods import EVERY_DAY, Days, days_kept, meet_days
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Dimension,
    Expression,
    InnerQuery,
    Labels,
    Mapped,
    Measure,
    Narrowed,
    Period,
    QuerySpec,
    of_measures_at,
    with_columns,
)

# What a held definition of one row is written out as, and what keeps rows.
Form = Expression | ConditionTree
Filter = Condition | ConditionTree
# A column: its table, its name and the joins named to it.
type Place = tuple[str, str, tuple[str, ...]]

# The rows of an inner question, as the one asked of them names them (over_columns).
INNER = "over"
# The figures that are the same over a thing's rows and over the things.
_OF_THINGS = frozenset({"count_distinct", "min", "max"})
# Of a measure, what is not what it computes: its label and digits, its own conditions and what
# it says it reads.
_ASIDE = {"label", "decimals", "stated", "filters", "rows_in", "used_terms", "excluded_terms"}
# How far a measure made of others that are made of others is followed.
_STEPS = 8


class Forms[T](NamedTuple):
    """A part of a spec in three forms."""

    # As its writer wrote it, its held definitions as their references.
    written: T
    # With what it reads of an inner question as that is called: what its writer is told of.
    said: T
    # As what it is.
    meant: T


@dataclass(frozen=True)
class Question:
    """One of a spec's two questions, the one asked or the inner one whose rows that is of: each
    of its parts in the same place of every form."""

    forms: Forms[QuerySpec | InnerQuery]
    # As its writer wrote it. (In `forms`, an edit names the places of its inner question as the
    # spec before it does.)
    as_is: QuerySpec | InnerQuery

    @property
    def said(self) -> QuerySpec | InnerQuery:
        return self.forms.said

    @property
    def meant(self) -> QuerySpec | InnerQuery:
        return self.forms.meant

    @cached_property
    def figures(self) -> list[frozenset[Hashable]]:
        """What each of its measures computes, in every form: two are the same by any of them."""
        each = zip(*([measure_of(f, m) for m in f.measures] for f in self.forms), strict=True)
        return [frozenset(keys) for keys in each]

    @cached_property
    def grain(self) -> list[frozenset[Hashable]]:
        """What each of its dimensions breaks the rows down by, in every form."""
        each = zip(*([grain_of(d) for d in f.dimensions] for f in self.forms), strict=True)
        return [frozenset(keys) for keys in each]


def compared(
    previous: QuerySpec,
    spec: QuerySpec,
    forms: Mapping[str, Form],
    metrics: Mapping[str, MetricKnowledge],
) -> tuple[list[Question], list[Question]]:
    """The questions of a spec and of its edit, the one asked first (`forms`: definitions_in)."""
    was, now = _by_one_way(*(as_inner_columns(collapsed(s)) for s in (previous, spec)))
    edited = written_out(now, forms)
    before = _questions(was, as_there(written_out(was, forms), edited), metrics)
    after = _questions(now, edited, metrics)
    if len(before) == len(after) == 2:
        after[0] = _placed_as(after[0], _places(before[1], after[1]))
    return before, after


def _places(was: Question, now: Question) -> dict[str, str]:
    """What the places of an edit's inner question were called in the one before it (d0, m0): that
    of what stands there, or the same one where what stood there is in none any more, changed. One
    where another stands beside what stood there is none of those."""
    found: dict[str, str] = {}
    for kind, had, has in (("d", was.grain, now.grain), ("m", was.figures, now.figures)):
        stands: dict[int, int] = {}
        for j, keys in enumerate(has):
            for i in (j, *range(len(had))):
                if i < len(had) and had[i] & keys:
                    stands.setdefault(j, i)
        for j in range(len(has)):
            own = j if j not in stands.values() else None
            at = stands.get(j, own)
            found[f"{kind}{j}"] = f"{kind}{j} of its own" if at is None else f"{kind}{at}"
    return found


def _placed_as(asked: Question, places: Mapping[str, str]) -> Question:
    """The question asked of an inner one's rows, as written, with their places as named there."""
    written = cast(QuerySpec, asked.as_is)

    def read(table: str, column: str, via: list[str]) -> tuple[str, str, Sequence[str]]:
        return table, places.get(column, column) if table == INNER else column, via

    placed = _of_the_rows(written, read, lambda at: places.get(at, at))
    return replace(asked, forms=asked.forms._replace(written=placed))


def _questions(
    written: QuerySpec, meant: QuerySpec, metrics: Mapping[str, MetricKnowledge]
) -> list[Question]:
    meant = as_measured(meant, metrics)
    if written.over is None or meant.over is None:
        return [Question(Forms(written, written, meant), written)]
    inner = as_measured(meant.over, metrics)
    asked = _read_through(meant.model_copy(update={"over": inner}))
    said = _read_through(written, said=True)
    within = Forms[QuerySpec | InnerQuery](written.over, written.over, inner)
    return [Question(Forms(written, said, asked), written), Question(within, written.over)]


def _by_one_way(was: QuerySpec, now: QuerySpec) -> tuple[QuerySpec, QuerySpec]:
    """Two specs with each column that both read in one way alone, and one of them by a
    relationship it names, read by that in both. To name the one its rows are read by says no
    more, and of one left out where there are several `paths_apart` tells."""
    ways: list[dict[tuple[str, str], set[tuple[str, ...]]]] = [{}, {}]
    for found, spec in zip(ways, (was, now), strict=True):
        for table, column, via in _columns_read(spec):
            found.setdefault((table, column), set()).add(via)
    named: dict[tuple[str, str], list[str]] = {}
    for at in ways[0].keys() & ways[1].keys():
        [*said] = {way for found in ways for way in found[at] if way}
        if len(said) == 1 and all(len(found[at]) == 1 for found in ways):
            named[at] = list(said[0])

    def read(table: str, column: str, via: list[str]) -> tuple[str, str, Sequence[str]]:
        return table, column, via or named.get((table, column), via)

    def broken[S: (QuerySpec, InnerQuery)](q: S) -> S:
        by = [d.model_copy(update={"via": read(d.table, d.column, d.via)[2]}) for d in q.dimensions]
        return q.model_copy(update={"dimensions": by})

    def told(spec: QuerySpec) -> QuerySpec:
        spec = broken(with_columns(spec, read))
        return spec.model_copy(update={"over": broken(spec.over)}) if spec.over else spec

    return (told(was), told(now)) if named else (was, now)


def _columns_read(part: BaseModel) -> Iterator[Place]:
    """Each column a part of a spec names with the relationship it is read by."""
    if isinstance(part, Condition | ColumnRef | Mapped | Dimension):
        yield part.table, part.column, tuple(part.via)
    for name in type(part).model_fields:
        value = getattr(part, name)
        for x in value if isinstance(value, list) else [value]:
            if isinstance(x, BaseModel):
                yield from _columns_read(x)


def definitions_in(*specs: QuerySpec) -> dict[str, Form]:
    """What each held definition of one row is, by its id, as the code wrote it out in these specs,
    the first that has it. One that many rows decide stands in no one place of a spec (Narrowed):
    it is its reference and no more."""
    parts = [part for spec in specs for _, part in _walk(spec)]
    apart = {split_tag(part.tag)[0] for part in parts if isinstance(part, Narrowed)}
    found: dict[str, Form] = {}
    for part in parts:
        if isinstance(part, Expression | ConditionTree) and part.held is not None:
            found.setdefault(split_tag(part.held)[0], part)
    return {i: form for i, form in found.items() if i not in apart}


def written_out(spec: QuerySpec, forms: Mapping[str, Form]) -> QuerySpec:
    """A spec with each held definition it refers to as what that is. One writer refers to it and
    another writes out what it says, as the question before did when none of its words reached
    the definition yet."""

    def out(at: str, node: Node, tree: bool) -> Node | None:
        if isinstance(node, Condition) or node.definition is None:
            return None
        plain = isinstance(node, Expression) or node.within is None
        return forms.get(node.definition) if plain else None

    return cast(QuerySpec, _rewritten(spec, out))


def as_there[T: BaseModel](part: T, spec: QuerySpec) -> T:
    """A part of a spec with each number and each condition computed of columns that is one of
    another spec's, written another way (a / b, and a * (1 / b)), as that spec writes it. One read
    by another relationship is not: by none on one side, `paths_apart` tells of it."""

    def reads(node: Node) -> Hashable:
        return isinstance(node, Expression), frozenset(_columns_in(node))

    def one(a: Node, b: Node) -> bool:
        ways: dict[tuple[str, str], set[tuple[str, ...]]] = {}
        for table, column, via in _routes_in(a) | _routes_in(b):
            ways.setdefault((table, column), set()).add(via)
        return canonical(a) == canonical(b) or (
            all(len(named) == 1 for named in ways.values()) and one_thing(a, b)
        )

    there: dict[Hashable, list[Node]] = {}
    for _, node in _walk(spec):
        if isinstance(node, Form):
            there.setdefault(reads(node), []).append(node)

    def as_it_is_there(at: str, node: Node, tree: bool) -> Node | None:
        if isinstance(node, Condition) or not _columns_in(node):
            return None
        return next((x for x in there.get(reads(node), ()) if one(node, x)), None)

    return cast(T, _rewritten(part, as_it_is_there))


def as_measured[S: (QuerySpec, InnerQuery)](spec: S, metrics: Mapping[str, MetricKnowledge]) -> S:
    """A spec with each metric that is one figure of a table's rows, and no more, as that
    figure: a writer names the metric or writes what it computes."""

    def measured(m: Measure) -> Measure:
        metric = metrics.get(m.metric or "")
        if metric is None or metric.filters or metric.divide_by:
            return m
        own = {"table": metric.table, "aggregation": metric.aggregation}
        return m.model_copy(update={**own, "column": metric.target_column, "metric": None})

    return spec.model_copy(update={"measures": [measured(m) for m in spec.measures]})


def _read_through(spec: QuerySpec, *, said: bool = False) -> QuerySpec:
    """A spec asked of an inner question's rows with each of their columns (d3, m0) as what stands
    at that place: the column those rows are broken down by as it is, else what is computed there
    or what that is called (`said`)."""
    over = spec.over
    if over is None:
        return spec
    aside = {"table", "column", "via", "label", "fill", "blank", "unlisted"}
    plain = {
        f"d{i}": d
        for i, d in enumerate(over.dimensions)
        if d.column and key_of(d, leave=aside) == "{}"
    }
    stands = {
        **{f"d{i}": d.label for i, d in enumerate(over.dimensions)},
        **{f"m{i}": m.label for i, m in enumerate(over.measures)},
    }
    if not said:
        stands |= {f"d{i}": str(dimension_of(over, i)) for i in range(len(over.dimensions))}
        stands |= {f"m{i}": str(_of_its_rows(over, m)) for i, m in enumerate(over.measures)}

    def read(table: str, column: str, via: list[str]) -> tuple[str, str, Sequence[str]]:
        if table != INNER:
            return table, column, via
        if (own := plain.get(column)) is not None:
            return own.table, own.column, own.via
        return table, stands.get(column, column), via

    def of_things(m: Measure) -> Measure:
        # A number each thing has once is counted once a thing here, and once a row there.
        own = plain.get(m.column or "") if m.table == INNER else None
        if own is None or own.via or m.aggregation not in _OF_THINGS:
            return m
        return m.model_copy(update={"table": own.table, "column": own.column})

    counted = spec.model_copy(update={"measures": [of_things(m) for m in spec.measures]})
    return _of_the_rows(counted, read, lambda at: stands.get(at, at))


def _of_the_rows(
    spec: QuerySpec,
    read: Callable[[str, str, list[str]], tuple[str, str, Sequence[str]]],
    called: Callable[[str], str],
) -> QuerySpec:
    """A spec asked of an inner question's rows, that aside, with each column it reads as `read`
    has it, and each it names by its place alone as `called` does."""

    def counted(m: Measure) -> Measure:
        named = {name: called(at) for name in ("by", "ranked_by") if (at := getattr(m, name))}
        if m.table == INNER and m.column is not None:
            named["column"] = called(m.column)
        return m.model_copy(update=named)

    def broken(d: Dimension) -> Dimension:
        table, column, via = read(d.table, d.column, d.via)
        return d.model_copy(update={"table": table, "column": column, "via": list(via)})

    outer = with_columns(spec.model_copy(update={"over": None}), read)
    of_these = {
        "measures": [counted(m) for m in outer.measures],
        "dimensions": [broken(d) for d in outer.dimensions],
    }
    return outer.model_copy(update={"over": spec.over, **of_these})


# What a part is.


def key_of(value: BaseModel, *, leave: set[str]) -> str:
    return json.dumps(
        value.model_dump(mode="json", exclude_defaults=True, exclude=leave), sort_keys=True
    )


def _labelled(labels: Labels | None) -> Hashable:
    """What each label is given for."""
    if labels is None:
        return None
    return (tuple((canonical(b.when), b.label) for b in labels.branches), labels.otherwise)


def measure_of(spec: QuerySpec | InnerQuery, m: Measure, steps: int = 0) -> Hashable:
    """What a measure of a spec computes: one made of others, of what those compute, wherever
    among the spec's they stand (a measure added before them moves their places)."""
    read: list[int] = []

    def at(place: int) -> int:
        if place not in read:
            read.append(place)
        return read.index(place)

    def computed(place: int) -> Hashable:
        if not 0 <= place < len(spec.measures) or steps == _STEPS:
            return place
        return measure_of(spec, spec.measures[place], steps + 1)

    figure = canonical(m.expression) if m.expression is not None else None
    whole = [m.overall.within] if m.overall is not None else []
    groups = tuple(dimension_of(spec, i) for within in whole for i in within)
    if m.derive is not None and m.derive.within is not None:
        groups = (dimension_of(spec, m.derive.within),)
    placed = of_measures_at(m, at)
    # (Its groups and its labels are told as what they are.)
    leave: dict[str, Any] = {name: True for name in (*_ASIDE, "expression", "labels")}
    leave |= {name: {"within"} for name in ("overall", "derive")}
    key = json.dumps(
        placed.model_dump(mode="json", exclude_defaults=True, exclude=leave), sort_keys=True
    )
    return (key, figure, _labelled(placed.labels), groups, tuple(computed(i) for i in read))


def _of_its_rows(spec: QuerySpec | InnerQuery, m: Measure) -> Hashable:
    """What a measure of a spec computes, and of which of its rows alone."""
    rows = [key_of(r, leave=set()) for r in m.rows_in]
    return measure_of(spec, m), canonical(m.filters) if m.filters else None, tuple(rows)


def ranked_of(spec: QuerySpec | InnerQuery, index: int) -> Hashable:
    """What the measure at a place of a spec computes."""
    return measure_of(spec, spec.measures[index]) if 0 <= index < len(spec.measures) else index


def dimension_of(spec: QuerySpec | InnerQuery, index: int) -> Hashable:
    """What the breakdown at a place of a spec is, and how it is shown (which of the registered
    things have no row of it is the code's to say of one answer: Dimension.unlisted)."""
    if index >= len(spec.dimensions):
        return ("dimension", index)
    return ("dimension", _broken_by(spec.dimensions[index], leave={"label", "unlisted"}))


def grain_of(d: Dimension) -> Hashable:
    """What rows are broken down by, however it is shown."""
    return _broken_by(d, leave={"label", "fill", "blank", "unlisted"})


def _broken_by(d: Dimension, *, leave: set[str]) -> Hashable:
    return (key_of(d, leave={*leave, "labels"}), _labelled(d.labels))


def each_of(filters: Forms[Sequence[Filter]]) -> Iterator[Forms[Filter]]:
    """Each condition rows are held to by itself, those of an all_of one by one. A held definition
    is none of these where it is written as its reference."""
    for each in map(Forms[Filter]._make, zip(*filters, strict=True)):
        written, said, meant = each
        if not isinstance(written, ConditionTree):
            yield each
        elif (
            isinstance(said, ConditionTree) and isinstance(meant, ConditionTree) and written.all_of
        ):
            # (As another spec writes the same (`as_there`), it may be in other groups.)
            alike = len(written.all_of) == len(meant.all_of)
            every = (written, said, meant) if alike else (meant, meant, meant)
            yield from each_of(Forms(*(tree.all_of for tree in every)))
        elif written.definition is None:
            yield each


def said_by(form: Form) -> list[Hashable]:
    """What a held definition written out says: its number, or each of its conditions."""
    if isinstance(form, Expression):
        return [canonical(form)]
    return [canonical(c.meant) for c in each_of(Forms([form], [form], [form]))]


# The days of its columns.


def place_of(c: Condition) -> Place:
    return (c.table, c.column, tuple(c.via))


def days_of(c: Condition) -> Days | None:
    """The days a condition keeps rows of. None: it writes no day."""
    values = c.value if isinstance(c.value, list) else [c.value]
    written = [day for value in values if (day := day_written(value)) is not None]
    return days_kept(c.op, written) if written and len(written) == len(values) else None


def days_on(
    periods: Iterable[tuple[Place, Period]], conditions: Iterable[Condition]
) -> dict[Place, Days]:
    """The days each column keeps rows of, by the periods read on it and the conditions on it."""
    held: list[tuple[Place, Days]] = [(at, ((p.start, p.end),)) for at, p in periods]
    held += [(place_of(c), days) for c in conditions if (days := days_of(c)) is not None]
    found: dict[Place, Days] = {}
    for at, days in held:
        found[at] = meet_days(found.get(at, EVERY_DAY), days)
    return found


def read_on(
    period: Period, measures: Iterable[Measure], snapshot: KnowledgeSnapshot | None
) -> list[Place]:
    """The columns a period is read on: the one it names, else the date of the rows of each figure
    it is of (its metric's, or the only one their table has)."""
    if period.column is not None:
        return [(period.column.table, period.column.column, tuple(period.column.via))]
    if snapshot is None:
        return []
    metrics = {m.id: m for m in snapshot.metrics}
    dated = {t.id: [c.name for c in t.columns if is_time(c)] for t in snapshot.tables}
    found: list[Place] = []
    for m in measures:
        if (metric := metrics.get(m.metric or "")) is not None:
            on = [metric.time_column] if metric.time_column else []
            found += [(metric.table, name, ()) for name in on]
        elif len(on := dated.get(m.table or "", [])) == 1:
            found.append((m.table or "", on[0], ()))
    return found
