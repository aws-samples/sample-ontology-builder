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

A number is one the catalog holds as numbers (number_places) or one computed on the row: a
column of text is compared as text, where 10 comes before 9, and is said in a `none_of`.
A class nobody can be of, and one whose rows take more conditions than a spec holds, has none
of its own: the definition divides by it all the same.
"""

from collections.abc import Callable, Container, Hashable, Iterable
from dataclasses import dataclass, replace
from decimal import Decimal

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
    else:
        return None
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
