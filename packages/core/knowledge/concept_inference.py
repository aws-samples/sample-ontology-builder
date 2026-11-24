"""What the concepts people defined say of one another (docs/CONCEPT-DEFINITIONS-ONTOLOGY.md §6):
which is a kind of which, which two say the same, and which says what no thing can be. Read by
the engine from the definitions' structures alone, never by a model: deterministic and small, a
structural classifier over each definition's parts (its own and those of the concepts it is
made of, followed to the end), not a full description-logic reasoner.

A definition is the conjunction of its parts:

- a condition on a column: numbers as an interval (`>= 120`, `between`), values as a set (`=`,
  `in`), anything else kept as it is said (implied only by itself);
- rows required of a table, present or absent, within days (rows within 30 days imply rows
  within 90; none within 120 implies none within 90), their own conditions equal;
- a relation to a thing with its value (implied by the same relation to the same thing, the
  same value or none said);
- words no column says (implied only by the same words).

`A` is a kind of `B` when every part of `B` is implied by a part of `A`, of the same table (or
`B` says none). Two are the same when each is a kind of the other. A definition contradicts
itself when two of its parts on one column leave no value, or it requires rows a part of it
says may not exist. Inferences are shown and offered; confirmed ones are kept apart
(DefinitionStructure.broader), never written unasked.
"""

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Literal

from core.knowledge.model import (
    DefinitionCondition,
    DefinitionRelated,
    DefinitionRelation,
    DefinitionStructure,
    KnowledgeSnapshot,
    TermKnowledge,
)

_LOWER = {">": False, ">=": True}
_UPPER = {"<": False, "<=": True}
_INF = float("inf")


@dataclass(frozen=True)
class Interval:
    low: float = -_INF
    low_in: bool = True
    high: float = _INF
    high_in: bool = True

    def within(self, other: Interval) -> bool:
        """Every number of this one is one of `other`'s."""
        low = self.low > other.low or (self.low == other.low and (other.low_in or not self.low_in))
        high = self.high < other.high or (
            self.high == other.high and (other.high_in or not self.high_in)
        )
        return low and high

    def meet(self, other: Interval) -> Interval:
        low, low_in = max(
            (self.low, self.low_in), (other.low, other.low_in), key=lambda b: (b[0], not b[1])
        )
        high, high_in = min(
            (self.high, self.high_in), (other.high, other.high_in), key=lambda b: (b[0], b[1])
        )
        return Interval(low, low_in, high, high_in)

    @property
    def empty(self) -> bool:
        return self.low > self.high or (
            self.low == self.high and not (self.low_in and self.high_in)
        )

    def holds(self, value: float) -> bool:
        return Interval(value, True, value, True).within(self)


@dataclass
class Parts:
    """A definition read as its parts (module doc), its own and those it is made of."""

    table: str | None = None
    intervals: dict[tuple[str, str], Interval] = field(default_factory=dict)
    values: dict[tuple[str, str], frozenset[str]] = field(default_factory=dict)
    other: set[tuple[str, str, str, str]] = field(default_factory=set)
    present: list[DefinitionRelated] = field(default_factory=list)
    absent: list[DefinitionRelated] = field(default_factory=list)
    relations: list[DefinitionRelation] = field(default_factory=list)
    words: set[str] = field(default_factory=set)
    tables: set[str | None] = field(default_factory=set)
    # The columns of numbers: their values said by value (canonical).
    numeric: frozenset[tuple[str, str]] = frozenset()


def canonical(value: str) -> str:
    """A number as one, by its value ("4.990" is "4.99", "120.0" is "120"); anything else as
    written. Only for a column of numbers: a code "01" is no "1"."""
    try:
        number = Decimal(value.strip())
    except InvalidOperation:
        return value
    if not number.is_finite():
        return value
    return format(number.normalize(), "f")


def numeric_columns(snapshot: KnowledgeSnapshot) -> frozenset[tuple[str, str]]:
    """The columns holding numbers (their values compared by value, canonical)."""
    kinds = ("tinyint", "smallint", "int", "bigint", "float", "real", "double", "decimal")
    return frozenset(
        (t.id, c.name)
        for t in snapshot.tables
        for c in t.columns
        if c.type.lower().startswith(kinds)
    )


def _number(value: str) -> float | None:
    try:
        return float(value)
    except ValueError:
        return None


def _add(parts: Parts, condition: DefinitionCondition) -> None:
    from core.knowledge.model import normalized

    # One reading of it, as the query's ("IN", "!= [a, b]" is "not in", review M06).
    condition = normalized(condition)
    key = (condition.table, condition.column)
    op = condition.op.lower()
    values = condition.value if isinstance(condition.value, list) else [condition.value]
    if not values:  # read nothing of (model.condition_problem): implied only by itself
        parts.other.add((condition.table, condition.column, op, "[]"))
        return
    # A bound is a range of numbers only on a column of numbers: text compares as text
    # ("15" is at least "100"), kept as itself (review E08).
    numbers = [_number(v) if key in parts.numeric else None for v in values]
    if op in ("=", "in"):
        same = canonical if key in parts.numeric else str
        held = frozenset(same(str(v)) for v in values)
        parts.values[key] = parts.values[key] & held if key in parts.values else held
        return
    if op in _LOWER and numbers[0] is not None:
        bound = Interval(low=numbers[0], low_in=_LOWER[op])
    elif op in _UPPER and numbers[0] is not None:
        bound = Interval(high=numbers[0], high_in=_UPPER[op])
    elif op == "between" and len(numbers) == 2 and None not in numbers:
        bound = Interval(numbers[0], True, numbers[1], True)  # type: ignore[arg-type]
    else:
        parts.other.add((condition.table, condition.column, op, repr(sorted(values))))
        return
    parts.intervals[key] = parts.intervals[key].meet(bound) if key in parts.intervals else bound


def conditions_parts(
    conditions: list[DefinitionCondition],
    table: str | None = None,
    numeric: frozenset[tuple[str, str]] = frozenset(),
) -> Parts:
    """Conditions alone read as parts (module doc): what a query's own conditions say, to be
    read against a definition's (query/defined_concepts)."""
    parts = Parts(table=table, numeric=numeric)
    for c in conditions:
        _add(parts, c)
    return parts


def parts_of(snapshot: KnowledgeSnapshot, term: TermKnowledge) -> Parts:
    """`term`'s parts, with those of every defined concept it is made of (followed once)."""
    by_name = {t.term: t for t in snapshot.terms}
    parts = Parts(
        table=term.structure.table if term.structure else None, numeric=numeric_columns(snapshot)
    )
    seen: set[str] = set()

    def read(structure: DefinitionStructure, name: str) -> None:
        if name in seen:
            return
        seen.add(name)
        parts.tables.add(structure.table)
        for c in structure.conditions:
            _add(parts, c)
        for r in structure.related_rows:
            (parts.absent if r.absent else parts.present).append(r)
        parts.relations.extend(structure.relations)
        parts.words.update(" ".join(u.casefold().split()) for u in structure.unmapped)
        for used in [*structure.uses, *structure.broader]:
            other = by_name.get(used)
            if other is not None and other.structure is not None:
                read(other.structure, other.term)

    if term.structure is not None:
        read(term.structure, term.term)
    return parts


def _same_rows(a: DefinitionRelated, b: DefinitionRelated) -> bool:
    return (
        a.table == b.table
        and a.time_column == b.time_column
        and sorted(c.model_dump_json() for c in a.conditions)
        == sorted(c.model_dump_json() for c in b.conditions)
    )


def _rows_imply(a: DefinitionRelated, b: DefinitionRelated) -> bool:
    """Rows `a` requires imply rows `b` requires (present: a shorter window; absent: a longer)."""
    if not _same_rows(a, b) or a.absent != b.absent:
        return False
    if b.within_days is None:
        return not a.absent or a.within_days is None
    if a.within_days is None:
        return a.absent
    return a.within_days <= b.within_days if not a.absent else a.within_days >= b.within_days


def implies(a: Parts, b: Parts) -> bool:
    """Every part of `b` is implied by a part of `a` (module doc)."""
    if b.table is not None and a.table != b.table:
        return False
    for key, interval in b.intervals.items():
        held = a.intervals.get(key)
        values = a.values.get(key)
        if held is not None and held.within(interval):
            continue
        numbers = [_number(v) for v in values] if values else []
        if values and None not in numbers and all(interval.holds(n) for n in numbers):  # type: ignore[arg-type]
            continue
        return False
    for key, values in b.values.items():
        if not (key in a.values and a.values[key] <= values):
            return False
    if not b.other <= a.other or not b.words <= a.words:
        return False
    for wanted in b.present:
        if not any(_rows_imply(r, wanted) for r in a.present):
            return False
    for wanted in b.absent:
        if not any(_rows_imply(r, wanted) for r in a.absent):
            return False
    for relation in b.relations:
        if not any(
            r.relation == relation.relation
            and r.target_kind == relation.target_kind
            and r.target == relation.target
            and _bound_implies(r, relation)
            for r in a.relations
        ):
            return False
    return True


def _bound(r: DefinitionRelation) -> Interval | None:
    """A relation's value as an interval (at most: up to it; at least: from it; exactly: it);
    None when no value is said, or a value with no bound said (read as itself only)."""
    if r.value is None or r.op is None:
        return None
    if r.op == "<=":
        return Interval(high=r.value)
    if r.op == ">=":
        return Interval(low=r.value)
    return Interval(r.value, True, r.value, True)


def _bound_implies(a: DefinitionRelation, b: DefinitionRelation) -> bool:
    """`a`'s value implies `b`'s: within 300m is within 500m; no value said of `b`, any."""
    if b.value is None:
        return True
    held, wanted = _bound(a), _bound(b)
    if held is None or wanted is None:
        return a.value == b.value and a.op == b.op
    return held.within(wanted)


# A contradiction's reason, by its code: said in Korean here (a refusal's words) and by the
# screen in its reader's language (define.inferred.why).
WHY = {
    "range": "{0}: 범위가 겹치지 않음",
    "value_out": "{0}: 값 {1}이(가) 범위 밖",
    "values": "{0}: 같을 수 없는 값",
    "rows": "{0}: 행이 있어야 하면서 없어야 함",
    "tables": "서로 다른 테이블의 행",
    "relation": "{0}: 범위가 겹치지 않음",
}


def why_said(why: list[str]) -> str:
    """Reasons (`code|value…`) in words, for a refusal."""
    return "; ".join(WHY[code].format(*rest) for code, *rest in (w.split("|") for w in why))


def contradiction(parts: Parts) -> list[str]:
    """What of a definition no thing can be: each pair of its parts that leaves no value, as
    `code|value…` (WHY)."""
    found: list[str] = []
    for (table, column), interval in parts.intervals.items():
        if interval.empty:
            found.append(f"range|{column}")
        values = parts.values.get((table, column))
        if values is not None:
            numbers = [_number(v) for v in values]
            if None not in numbers and not any(interval.holds(n) for n in numbers):  # type: ignore[arg-type]
                found.append(f"value_out|{column}|{', '.join(sorted(values))}")
    for (_, column), values in parts.values.items():
        if not values:
            found.append(f"values|{column}")
    for needed in parts.present:
        for barred in parts.absent:
            if _same_rows(needed, barred) and (
                barred.within_days is None
                or (needed.within_days is not None and needed.within_days <= barred.within_days)
            ):
                found.append(f"rows|{needed.table}")
    if len({t for t in parts.tables if t is not None}) > 1:
        found.append("tables|")
    # One relation to one thing bounded so no value is left (within 100m and at least 200m).
    meets: dict[tuple[str, str, str], Interval] = {}
    for r in parts.relations:
        bound = _bound(r)
        if bound is None:
            continue
        key = (r.relation, r.target_kind, r.target)
        meets[key] = meets[key].meet(bound) if key in meets else bound
    found += [
        f"relation|{target} {relation}" for (relation, _, target), i in meets.items() if i.empty
    ]
    return found


@dataclass(frozen=True)
class Inference:
    """One thing the engine reads of the definitions: `kind_of` (term is a kind of other),
    `same` (each a kind of the other), or `contradiction` (term no thing can be, `why`)."""

    kind: Literal["kind_of", "same", "contradiction"]
    term: str
    other: str = ""
    why: tuple[str, ...] = ()


def inferred(
    snapshot: KnowledgeSnapshot, among: list[TermKnowledge] | None = None
) -> list[Inference]:
    """What the definitions of `among` (default: every defined concept) say of one another and
    of the others, apart from what is already said (a kind of what it is made of, or broader)."""
    defined = [t for t in snapshot.terms if t.structure is not None]
    whole = snapshot.model_copy(
        update={"terms": [*snapshot.terms, *(t for t in (among or []) if t not in snapshot.terms)]}
    )
    mine = among if among is not None else defined
    others = [t for t in whole.terms if t.structure is not None]
    parts = {t.term: parts_of(whole, t) for t in others}
    by_name = {t.term: t for t in others}

    def rests_on(name: str) -> set[str]:
        """What `name` is made of or said a kind of, however far: a kind of it offered to one
        of those would be a cycle, refused when kept (review M04)."""
        seen: set[str] = set()
        stack = [name]
        while stack:
            t = by_name.get(stack.pop())
            if t is None or t.structure is None:
                continue
            for n in (*t.structure.uses, *t.structure.broader):
                if n not in seen:
                    seen.add(n)
                    stack.append(n)
        return seen

    found: list[Inference] = []
    for term in mine:
        if term.structure is None:
            continue
        own = parts[term.term]
        if why := contradiction(own):
            found.append(Inference("contradiction", term.term, why=tuple(why)))
            continue
        said = {*term.structure.uses, *term.structure.broader}
        for other in others:
            if other.term == term.term or other.term in said or contradiction(parts[other.term]):
                continue
            # Nothing of its own (a name alone) is everything's kind: never offered.
            if not _says_something(parts[other.term]):
                continue
            down, up = implies(own, parts[other.term]), implies(parts[other.term], own)
            if down and up:
                if term.term < other.term or other not in mine:
                    found.append(Inference("same", term.term, other.term))
            elif down and term.term not in rests_on(other.term):
                found.append(Inference("kind_of", term.term, other.term))
            elif up and other not in mine and term.term not in rests_on(other.term):
                found.append(Inference("kind_of", other.term, term.term))
    return found


def _says_something(parts: Parts) -> bool:
    return bool(
        parts.intervals
        or parts.values
        or parts.other
        or parts.present
        or parts.absent
        or parts.relations
        or parts.words
    )
