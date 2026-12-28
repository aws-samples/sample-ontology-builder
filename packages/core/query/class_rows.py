"""The rows of each class a definition names (query/held.py, kind `classes`), each a condition
held by an id of its own: what a question asking of one class filters by ("how many are high
risk", "the share of Good"), while the definition itself is what its rows are divided by.

A row is of the first class whose condition holds. A class's rows are so those of its
condition that no class before it holds, and those of a class named for all that is left, the
rows none holds: the very rows the definition's labels call by its name (a CASE), whatever a
row lacks. Said as a person reads them where they can be:

- limits of one number ("below 6" after "below 3") are the limits left (3 or more, below 6);
- a class before it that shares no row with it (another range of the number, another code)
  is not said;
- any other stands in a `none_of`.

A number is one the catalog holds as numbers (number_places), one computed on the row, or what
the rows of its thing come to (ConditionTree.thing_rows): a column of text is compared as text,
where 10 comes before 9, and is said in a `none_of`.
A class nobody can be of, and one whose rows take more conditions than a spec holds, has none
of its own: the definition divides by it all the same.

That a row is of the first class it fits is what words mean that go down a scale. Of names that
only tell different things of a row ("a long stay: 10 nights or more; a family's: one with
children") it is an order nobody said, and the later one is counted without the rows both fit:
which classes those are is told of a definition before it is held (`of_two`).
"""

from collections.abc import Callable, Container, Hashable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from itertools import combinations
from typing import Any

from core.knowledge.concept_inference import numeric_columns
from core.knowledge.json_columns import field_columns
from core.knowledge.model import KnowledgeSnapshot
from core.query.held import HeldDefinition, class_id
from core.query.plan.expression import exact
from core.query.plan.held import canonical, compared_with, decimal_of
from core.query.spec import (
    CONDITION_DEPTH,
    CONDITION_NODES,
    Condition,
    ConditionTree,
    Labels,
    RowsHaving,
    tree_shape,
)

type Rows = Condition | ConditionTree
# What some conditions limit: each number of a row with the range all of them keep, and those
# of them that limit none.
type _Limits = tuple[dict[Hashable, _Range], list[Rows]]


def number_places(snapshot: KnowledgeSnapshot) -> frozenset[tuple[str, str]]:
    """The columns of the catalog holding numbers, and the fields of its JSON columns that
    are read as one, each as the column a spec names it by (json_columns.field_columns)."""
    fields = {
        (t.id, name)
        for t in snapshot.tables
        for name, (_, field) in field_columns(t).items()
        if field.reads_number
    }
    return numeric_columns(snapshot) | fields


def each_class(held: HeldDefinition, numbers: Container[tuple[str, str]]) -> list[HeldDefinition]:
    """The rows of each class `held` names, in its order; none of another definition's. One
    named twice ("low" below 20 and above 80) is of the rows of either."""
    if held.labels is None:
        return []
    named: dict[str, str] = {}
    rows: dict[str, list[Rows]] = {}
    before: list[tuple[str, Rows]] = []

    def others(own: str) -> list[Rows]:
        return [when for i, when in before if i != own]

    for branch in held.labels.branches:
        own = class_id(held.id, branch.label)
        named.setdefault(own, branch.label)
        if (kept := _but(branch.when, others(own), numbers)) is not None:
            rows.setdefault(own, []).append(kept)
        before.append((own, branch.when))
    if (rest := held.labels.otherwise) is not None:
        own = class_id(held.id, rest)
        named.setdefault(own, rest)
        if left := others(own):
            rows.setdefault(own, []).append(ConditionTree(none_of=left))
        else:  # every class is called so: of every row, and no condition says that
            rows.pop(own, None)
    found = []
    for own, each in rows.items():
        condition = each[0] if len(each) == 1 else ConditionTree(any_of=each)
        nodes, depth = tree_shape(condition)
        if nodes > CONDITION_NODES or depth > CONDITION_DEPTH:
            continue
        one = HeldDefinition(
            id=own,
            term=f"{held.term}: {named[own]}",
            kind="condition",
            table=held.table,
            condition=condition,
            since=held.since,
            words=held.words,
            whole=held.whole,
        )
        one._named_by = held.digest()
        found.append(one)
    return found


def told_by_one(
    labels: Labels, numbers: Container[tuple[str, str]]
) -> Callable[[Decimal], bool] | None:
    """Whether a row of a number is of one of the classes, where all of them are told by limits
    of that one number; None where one is told by another number, or by more than limits."""
    each = [_limits(_all_of(branch.when), numbers) for branch in labels.branches]
    if any(rest for _, rest in each) or len({at for ranges, _ in each for at in ranges}) != 1:
        return None
    held = [one for ranges, _ in each for one in ranges.values()]

    def of_one(number: Decimal) -> bool:
        at = _Limit(number, True, labels.branches[0].when)
        return not all(_apart(one, _Range(at, at)) for one in held)

    return of_one


def of_two(labels: Labels, numbers: Container[tuple[str, str]]) -> list[tuple[str, str]]:
    """The classes a row may be two of, each pair as the definition lists them, where nothing
    they are told by says which of the two it is. Two bands of one number that share an end do: it
    is of the one written first. And so does a class whose rows are all of the later one as well
    ("over 80" before "over 40"), which is then what that one is of the others. A class of which
    every row is an earlier one's is of no row: it is told as such a pair."""
    found = []
    for first, later in combinations(labels.branches, 2):
        one, other = _ways(first.when), _ways(later.when)
        if first.label == later.label or not one or not other:
            continue
        if all(_never(a, b, numbers) for a in one for b in other):
            continue
        none_left = _all_within(other, one, numbers)
        told = _all_within(one, other, numbers) or all(
            _never(a, b, numbers) or _share_an_end(a, b, numbers) for a in one for b in other
        )
        if none_left or not told:
            found.append((first.label, later.label))
    return [*dict.fromkeys(found)]  # a class of two branches is one class


# The conditions of one way for a row to be of a class, all of which it holds.
type _Way = list[Rows]
# The ways a condition is looked at by, at most: what is told in more is left as it is.
_MOST_WAYS = 64


def _ways(c: Rows) -> list[_Way]:
    """The ways for a row to hold a condition, one for each part of an OR; none where they are
    too many to look at."""
    if isinstance(c, ConditionTree) and c.any_of:
        each = [_ways(x) for x in c.any_of]
        found = [way for ways in each for way in ways]
        return found if all(each) and len(found) <= _MOST_WAYS else []
    if isinstance(c, ConditionTree) and c.all_of:
        found = [[]]
        for ways in map(_ways, c.all_of):
            found = [[*way, *more] for way in found for more in ways]
            if len(found) > _MOST_WAYS:
                return []
        return found
    if isinstance(c, ConditionTree) and c.thing_rows is not None and not c.thing_rows.present:
        # Of a thing whose rows do not come to it ("fewer than ten"): what is left of those whose
        # rows do.
        do = c.thing_rows.model_copy(update={"present": True})
        return [[ConditionTree(none_of=[c.model_copy(update={"thing_rows": do})])]]
    return [[c]]


def _all_within(
    one: Sequence[_Way], other: Sequence[_Way], numbers: Container[tuple[str, str]]
) -> bool:
    """Whether every row of the one is one of the other: each way for it is within one of those."""
    return all(any(_within(a, b, numbers) for b in other) for a in one)


def _never(a: _Way, b: _Way, numbers: Container[tuple[str, str]]) -> bool:
    """Whether no row holds both: by a number, a day or a value it would have two of, or as the
    one leaves out what the other keeps."""
    ours, theirs = _kept(a, numbers), _kept(b, numbers)
    if _never_both(ours, theirs):
        return True
    for (ranges, _), values in ((ours, _values(b)), (theirs, _values(a))):
        both = ranges.keys() & values.keys()
        if any(not any(_held_in(v, ranges[at]) for v in values[at]) for at in both):
            return True
    return _leaves_out(a, b, numbers) or _leaves_out(b, a, numbers)


def _leaves_out(a: _Way, b: _Way, numbers: Container[tuple[str, str]]) -> bool:
    """Whether a condition of `a` keeps none of the rows of `b`."""
    values, empty = _values(b), _empty(b)

    def leaves(c: Rows) -> bool:
        if isinstance(c, ConditionTree):
            return any(_within(b, way, numbers) for x in c.none_of for way in _ways(x))
        if c.op == "is not null":
            return _column(c) in empty
        return _column(c) in values and values[_column(c)] <= _not_kept(c)

    return any(map(leaves, a))


def _within(a: _Way, b: _Way, numbers: Container[tuple[str, str]]) -> bool:
    """Whether every row that holds `a` holds `b`: each condition of it is one of `a`, or says
    less than those do."""
    ranges, values, empty = _kept(a, numbers)[0], _values(a), _empty(a)
    written = {canonical(c) for c in a}

    def held(c: Rows) -> bool:
        if canonical(c) in written:
            return True
        if (limit := _limited(c, numbers) or _dated(c)) is not None:
            at, one = limit
            if at in values:
                return all(isinstance(v, Decimal) and _held_in(v, one) for v in values[at])
            return at in ranges and _inside(ranges[at], one)
        if isinstance(c, ConditionTree):
            left = [_ways(x) for x in c.none_of]
            return bool(left) and all(
                ways and all(_never(a, w, numbers) for w in ways) for ways in left
            )
        at = _column(c)
        if c.op == "is not null":
            return at in ranges.keys() | values.keys()
        if (kept := _values([c]).get(at)) is not None:
            return at in values and values[at] <= kept
        return bool(left_out := _not_kept(c)) and leaves(at, left_out)

    def leaves(at: Hashable, left_out: set[Hashable]) -> bool:
        """Whether `a` keeps none of these values of a column: a row of none is of no value."""
        if at in empty or any(
            left_out <= _not_kept(x) for x in a if isinstance(x, Condition) and _column(x) == at
        ):
            return True
        if at in values:
            return values[at].isdisjoint(left_out)
        return at in ranges and not any(_held_in(v, ranges[at]) for v in left_out)

    return all(map(held, b))


def _share_an_end(a: _Way, b: _Way, numbers: Container[tuple[str, str]]) -> bool:
    """Whether two ways are ranges of one number that have an end in common and no more, all else
    of them being one."""
    (ours, rest), (theirs, others) = _kept(a, numbers), _kept(b, numbers)
    alike = {canonical(c) for c in rest} == {canonical(c) for c in others}
    if not alike or ours.keys() != theirs.keys():
        return False
    apart = [(x, theirs[at]) for at, x in ours.items() if not _one_range(x, theirs[at])]
    if len(apart) != 1:
        return False
    [(x, y)] = apart
    low, high = _inner(x.low, y.low, 1), _inner(x.high, y.high, -1)
    return low is not None and high is not None and low.number == high.number


def _one_range(a: _Range, b: _Range) -> bool:
    return _inside(a, b) and _inside(b, a)


def _kept(parts: Iterable[Rows], numbers: Container[tuple[str, str]]) -> _Limits:
    """What these conditions limit (_limits), the days and times among it."""
    ranges, rest = _limits(parts, numbers)
    left = []
    for c in rest:
        if (found := _dated(c)) is None:
            left.append(c)
            continue
        at, one = found
        held = ranges.get(at, _Range())
        ranges[at] = _Range(_inner(held.low, one.low, 1), _inner(held.high, one.high, -1))
    return ranges, left


def _dated(c: Rows) -> tuple[Hashable, _Range] | None:
    """The column of a comparison with days or times, and those of it that it keeps, each as the
    seconds to it."""
    if not isinstance(c, Condition) or c.code_set is not None or c.reading is not None:
        return None
    written = [c.value] if isinstance(c.value, str) else c.value
    said = [n for n in map(_seconds, written) if n is not None]
    if not said or len(said) != len(written):
        return None
    return _between(c, _column(c), c.op, said)


def _seconds(written: str) -> Decimal | None:
    """The seconds to a day or a time a value writes; None for any other value."""
    try:
        at = datetime.fromisoformat(written.strip()).replace(tzinfo=None)
    except ValueError:
        return None
    since = at - datetime.min
    return Decimal(since.days * 86400 + since.seconds)


def _held_in(value: Hashable, kept: _Range) -> bool:
    """Whether a value may be one of a range: what is no number may."""
    if not isinstance(value, Decimal):
        return True
    low, high = kept.low, kept.high
    under = low is not None and (value, low.kept) < (low.number, True)
    over = high is not None and (-value, high.kept) < (-high.number, True)
    return not (under or over)


def _inside(a: _Range, b: _Range) -> bool:
    """Whether every number of `a` is one of `b`."""
    return _end(a.low, b.low, 1) and _end(a.high, b.high, -1)


def _end(a: _Limit | None, b: _Limit | None, way: int) -> bool:
    """Whether the end `a` leaves out at least what `b` does (`way` 1: of the low ends)."""
    if a is None or b is None:
        return b is None
    return (way * a.number, not a.kept) >= (way * b.number, not b.kept)


def _not_kept(c: Rows) -> set[Hashable]:
    """The values a condition leaves out, all else of its column kept."""
    if not isinstance(c, Condition) or c.op not in ("!=", "not in"):
        return set()
    if c.code_set is not None or c.reading is not None:
        return set()
    return {_value(v) for v in ([c.value] if isinstance(c.value, str) else c.value)}


@dataclass(frozen=True)
class _Limit:
    """An end of the numbers a condition keeps: the number, whether it is kept too, and the
    comparison that says it."""

    number: Decimal
    kept: bool
    said: Rows


@dataclass(frozen=True)
class _Range:
    """The numbers a condition keeps, from its low end to its high one (None: no end)."""

    low: _Limit | None = None
    high: _Limit | None = None


def _but(when: Rows, others: Iterable[Rows], numbers: Container[tuple[str, str]]) -> Rows | None:
    """The rows of `when` that none of `others` holds; None where they hold every one."""
    parts = _all_of(when)
    ranges, rest = _limits(parts, numbers)
    held, left = dict(ranges), []
    for other in others:
        theirs, more = found = _limits(_all_of(other), numbers)
        if _never_both((held, rest), found):
            continue
        at = next(iter(theirs), None)
        if more or len(theirs) != 1 or at not in held:
            left.append(other)
            continue
        cut = _without(held[at], theirs[at])
        if cut is None:
            return None
        if cut is held[at]:
            left.append(other)
        held[at] = cut
    if held != ranges:
        parts = [c for r in held.values() for c in _said(r)] + rest
    if left:
        parts = [*parts, ConditionTree(none_of=left)]
    elif held == ranges:
        return when
    return parts[0] if len(parts) == 1 else ConditionTree(all_of=parts)


def _all_of(c: Rows) -> list[Rows]:
    """The conditions a row of `c` holds, each of them."""
    if isinstance(c, ConditionTree) and c.all_of:
        return [x for item in c.all_of for x in _all_of(item)]
    return [c]


def _limits(parts: Iterable[Rows], numbers: Container[tuple[str, str]]) -> _Limits:
    """The numbers of a row these conditions limit, each with the range all of them keep, and
    the conditions that limit none."""
    ranges: dict[Hashable, _Range] = {}
    rest = []
    for c in parts:
        found = _limited(c, numbers)
        if found is None:
            rest.append(c)
            continue
        at, one = found
        held = ranges.get(at, _Range())
        ranges[at] = _Range(_inner(held.low, one.low, 1), _inner(held.high, one.high, -1))
    return ranges, rest


def _limited(c: Rows, numbers: Container[tuple[str, str]]) -> tuple[Hashable, _Range] | None:
    """The number of a row a comparison is of, and the range of it that it keeps; None for
    any other condition."""
    at: Hashable
    if isinstance(c, Condition):
        if (c.table, c.column) not in numbers or c.code_set is not None or c.reading is not None:
            return None
        at, op = _column(c), c.op
        said = [decimal_of(v) for v in ([c.value] if isinstance(c.value, str) else c.value)]
    elif c.compared is not None and (number := compared_with(c.compared).number) is not None:
        at, op = canonical(c.compared.expression), c.compared.op
        said = [exact(number)]
    elif (limit := _of_things(c)) is not None:
        at, op = canonical(_limited_to(c, "=", 0.0)), limit.op
        said = [exact(limit.value)]
    else:
        return None
    return _between(c, at, op, said)


def _of_things(c: ConditionTree) -> RowsHaving | None:
    """The limit of what the rows of a row's thing come to, where that is what a condition says of
    it. One of no such row is within none (a count of fewer is said as having no more:
    `present` false)."""
    return c.thing_rows.having if c.thing_rows is not None and c.thing_rows.present else None


def _limited_to(c: ConditionTree, op: Any, value: float) -> ConditionTree:
    """The same number of a row's thing, held to another limit."""
    assert c.thing_rows is not None and c.thing_rows.having is not None
    having = c.thing_rows.having.model_copy(update={"op": op, "value": value})
    rows = c.thing_rows.model_copy(update={"having": having})
    return c.model_copy(update={"thing_rows": rows})


def _between(
    c: Rows, at: Hashable, op: str, said: Sequence[Decimal | None]
) -> tuple[Hashable, _Range] | None:
    """The range a comparison with these numbers keeps of what it is of."""
    ends = [_Limit(n, op not in (">", "<"), c) for n in said if n is not None]
    if len(ends) != len(said) or len(ends) != (2 if op == "between" else 1):
        return None
    if op in (">", ">="):
        return at, _Range(low=ends[0])
    if op in ("<", "<="):
        return at, _Range(high=ends[0])
    return (at, _Range(ends[0], ends[-1])) if op in ("=", "between") else None


def _inner(a: _Limit | None, b: _Limit | None, way: int) -> _Limit | None:
    """The stricter of two ends: of the low ones (`way` 1) the higher, of the high ones (-1)
    the lower, of one number the end that leaves it out."""
    if a is None or b is None:
        return a or b
    return max(a, b, key=lambda x: (way * x.number, not x.kept))


def _under(high: _Limit | None, low: _Limit | None) -> bool:
    """Whether what ends at `high` ends before what begins at `low`."""
    if high is None or low is None:
        return False
    return high.number < low.number or (high.number == low.number and not (high.kept and low.kept))


def _apart(a: _Range, b: _Range) -> bool:
    """Whether no number is in both."""
    return _under(a.high, b.low) or _under(b.high, a.low)


def _without(a: _Range, b: _Range) -> _Range | None:
    """The numbers of `a` that are not of `b`: None where there is none, and `a` as it is
    where `b` leaves some on both its sides (they have one in common: _apart)."""
    below = b.low is not None and _inner(a.low, b.low, 1) != a.low
    above = b.high is not None and _inner(a.high, b.high, -1) != a.high
    if below and above:
        return a
    if below:
        assert b.low is not None
        return replace(a, high=replace(b.low, kept=not b.low.kept))
    if above:
        assert b.high is not None
        return replace(a, low=replace(b.high, kept=not b.high.kept))
    return None


def _said(r: _Range) -> list[Rows]:
    """The comparisons that keep a range, each written as the definition writes one."""
    found: list[Rows] = []
    for end, ops in ((r.low, (">", ">=")), (r.high, ("<", "<="))):
        if end is None:
            continue
        op = ops[end.kept]
        if isinstance(end.said, Condition):
            value = f"{end.number:f}"
            found.append(end.said.model_copy(update={"op": op, "value": value}))
        elif end.said.thing_rows is not None:
            found.append(_limited_to(end.said, op, float(end.number)))
        else:
            assert end.said.compared is not None
            found.append(
                ConditionTree(
                    compared=end.said.compared.model_copy(
                        update={"op": op, "value": float(end.number), "other": None}
                    )
                )
            )
    return found


def _never_both(a: _Limits, b: _Limits) -> bool:
    """Whether no row holds the conditions of `a` and those of `b`: a number of it would be in
    two ranges with none in common, a column hold two values, or one and none."""
    (one, more), (other, others) = a, b
    if any(_apart(one[at], other[at]) for at in one.keys() & other.keys()):
        return True
    ours, theirs = _values(more), _values(others)
    if any(ours[at].isdisjoint(theirs[at]) for at in ours.keys() & theirs.keys()):
        return True
    holding, held = one.keys() | ours.keys(), other.keys() | theirs.keys()
    return not (_empty(more).isdisjoint(held) and _empty(others).isdisjoint(holding))


def _column(c: Condition) -> Hashable:
    return ("column", c.table, c.column, tuple(c.via))


def _values(parts: Iterable[Rows]) -> dict[Hashable, set[Hashable]]:
    """The values these conditions name of each column, one of which its rows hold."""
    found: dict[Hashable, set[Hashable]] = {}
    for c in parts:
        if (
            isinstance(c, Condition)
            and c.op in ("=", "in")
            and c.code_set is None
            and c.reading is None
        ):
            each = [c.value] if isinstance(c.value, str) else c.value
            said = {_value(v) for v in each}
            found[_column(c)] = found.get(_column(c), said) & said
    return found


def _value(written: str) -> Hashable:
    """A value as a column may hold it: a number by what it is, a text by its letters."""
    number = decimal_of(written)
    return number if number is not None else " ".join(written.casefold().split())


def _empty(parts: Iterable[Rows]) -> set[Hashable]:
    """The columns of which these rows hold no value."""
    return {_column(c) for c in parts if isinstance(c, Condition) and c.op == "is null"}
