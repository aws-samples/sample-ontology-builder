"""The relation a document says an attribute of some rows is read through ("대여와 결제의
지점은 처리한 직원의 소속 매장으로 본다"), applied to a spec reading that attribute another way.

A rule of this kind is kept with its reads (document_definitions._of_reads): the rows, the
column it reads the attribute from, the one relation from the rows to that column's table,
and the concept the column is of. A spec counting those rows whose condition or breakdown is
on another column of that concept (the rented copy's store, inventory.store_id) reads it as
the rule says: the rule's column, through its relation, said as the relation used
(join.selected) and as the document's (document.route), whatever relation the model wrote
for it (2026-11-28: it wrote the rented copy's). A spec replayed (a person's chosen relation
applied to it) is not read here (answer); nor is anything where the rule's relation no longer
holds (its joins changed since it was read).

One on the rule's own column that names no relation, where others lead to its table too, is
asked about, as one of no rule is: the rule is what a document says, approved by no one. It
is read through the rule's where nothing is asked, the analysis having read every one of them
to reach one row (plan/same_rows.py): the rows may part tomorrow, and are counted then as the
document says. So is what the plan follows for them, wherever a reference names none (settled).
One that names another relation is left as it names it.

A question may say the store of those rows more than once, one by the rule's column and one by
the copy's: it is one store still, each read as the rule says ("the rentals by store", then "and
of store 1 alone", its condition written on the copy's again; 2026-12-25: read half by the rule,
it was 10 rentals of 60). It is two things only where, read as one, the question would say one
thing twice: broken down by both, one row held to both (unless one only narrows the other: of
stores 1 and 2, those of 2), or two figures alike but for it. Those are each read as written.
What other rows are required by is none of theirs ("paid at store 2": the payment's own store,
rows_in). One that reads it by one other thing alone is read as the rule says, whatever its words
mean by it ("the rentals of the customers who belong to store 1"): they are not read here.

A rule the document says of some of its rows ("온라인 대여의 지점은 …") is applied where every
row the question's figures count is one of them ("the online rentals at store 1"), told by its
conditions and the question's (restated_rows.kept_among). Where some may be others, or the rule
has a part no column says, it is applied to none and the answer says so (document.route_partial;
2026-12-25: the counter's rentals were counted by the online ones' store).

Two rules of the same rows and concept that read it differently (one document: the staff's
store, another: the rented copy's) are a conflict between the documents, not an order to
take the first of: neither is applied, and the answer says which documents disagree
(document.route_conflict), whatever order they were listed in. So is a rule of all of the
rows with one of some of them that reads those differently, unless the question counts none
of those.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from itertools import combinations
from typing import Any

from pydantic import BaseModel

from core.knowledge.model import (
    DefinitionCondition,
    JoinKnowledge,
    KnowledgeSnapshot,
    condition_problem,
    normalized,
)
from core.query.join_choice import Reference, references
from core.query.notes import Note, note
from core.query.plan.resolve_tables import relationships
from core.query.spec import Condition, ConditionTree, Dimension, Measure, QuerySpec, with_leaves


@dataclass(frozen=True, eq=False)
class Route:
    rows: str
    concept: str
    table: str
    column: str
    via: tuple[str, ...]
    document: str
    # What those of its rows it is of meet, as the structure has it: none, it is of them all.
    conditions: Sequence[Mapping[str, Any]] = ()
    # Whether anything else says which they are, or a part of the rule no column says.
    unread: bool = False

    @property
    def partial(self) -> bool:
        return self.unread or bool(self.conditions)


# What of a rule's structure is not read of its rows here.
_UNREAD = ("comparisons", "related_rows", "unmapped")


def routes(snapshot: KnowledgeSnapshot) -> list[Route]:
    """The documents' route rules held for questions, whose relation still holds."""
    joins = {j.id for j in snapshot.joins}
    found = []
    for d in getattr(snapshot, "_document_definitions", None) or []:
        structure: dict[str, Any] = d.structure or {}
        if not d.usable or structure.get("table"):
            continue
        for read in structure.get("reads", []):
            via = tuple(read.get("via") or ())
            if not read.get("concept") or not all(j in joins for j in via):
                continue
            found.append(
                Route(
                    rows=read["rows"],
                    concept=read["concept"],
                    table=read["table"],
                    column=read["column"],
                    via=via,
                    document=d.document_name or d.document_id,
                    conditions=structure.get("conditions") or (),
                    unread=any(structure.get(part) for part in _UNREAD),
                )
            )
    return found


def _led(
    snapshot: KnowledgeSnapshot, rules: Sequence[Route]
) -> dict[tuple[str, str], dict[tuple[str, ...], list[Route]]]:
    """The relations the rules say go from some rows to a table, by the two, each with the rules
    that say it: to a rule's own table, and on from its column to the concept's own rows (from
    the staff's store_id, to the store)."""
    led: dict[tuple[str, str], dict[tuple[str, ...], list[Route]]] = {}
    if not rules:
        return led
    own = {
        (c.name, b.table, b.columns[0])
        for c in snapshot.concepts
        for b in c.bindings
        if b.identity and b.aligned and len(b.columns) == 1
    }
    # The joins by one column alone, by the column they go by.
    on: dict[tuple[str, str], list[tuple[JoinKnowledge, str]]] = defaultdict(list)
    for j in snapshot.joins:
        if len(j.pairs) == 1:
            [(child, parent)] = j.pairs
            on[j.child_table, child].append((j, parent))
    for r in rules:
        ways = [(r.table, r.via)] + [
            (j.parent_table, (*r.via, j.id))
            for j, parent in on[r.table, r.column]
            if (r.concept, j.parent_table, parent) in own
        ]
        for table, way in ways:
            led.setdefault((r.rows, table), {}).setdefault(way, []).append(r)
    return led


def settled(snapshot: KnowledgeSnapshot) -> dict[tuple[str, str], tuple[str, ...]]:
    """The one relation the documents say goes from some rows to a table, by the two (_led).
    None where rules differ: neither goes before the other."""
    return {
        ends: way
        for ends, ways in _led(snapshot, routes(snapshot)).items()
        if len(ways) == 1
        for way, rules in ways.items()
        if not all(r.partial for r in rules)
    }


def _one_of_several(
    snapshot: KnowledgeSnapshot, rows: str, table: str, way: tuple[str, ...]
) -> bool:
    """Whether `way` is one of several relations between the two that reach one row, and there
    is no other: a reference that names none is read by one of them, unasked."""
    groups = relationships(snapshot, rows, table)
    ways = [tuple(j.id for j in chain) for chain in groups[0]] if len(groups) == 1 else []
    return len(ways) > 1 and way in ways


# The table and column that hold a value some rows are read by, and the relation to it.
type Held = tuple[str, str, tuple[str, ...]]


def _held(joins: Mapping[str, JoinKnowledge], table: str, column: str, via: Sequence[str]) -> Held:
    """Where a column read through `via` is held: a table's key by the column that leads to
    it (the store's, through the staff: the staff's own store_id)."""
    path = tuple(via)
    while path and (join := joins.get(path[-1])) is not None and join.parent_table == table:
        if [parent for _, parent in join.pairs] != [column]:
            break
        [(column, _)] = join.pairs
        table, path = join.child_table, path[:-1]
    return table, column, path


def _read_from(
    snapshot: KnowledgeSnapshot, joins: Mapping[str, JoinKnowledge], rows: str, ref: Reference
) -> Held | None:
    """Where a reference reads the value of `rows` from; None where it names no relation and
    several lead to its table from them."""
    if ref.via:
        return _held(joins, ref.table, ref.column, ref.via)
    ways = [chain for group in relationships(snapshot, rows, ref.table) for chain in group]
    if len(ways) > 1:
        return None
    return _held(joins, ref.table, ref.column, [j.id for j in ways[0]] if ways else [])


class _Asked:
    """What a question reads, by the knowledge the rules are of."""

    def __init__(self, snapshot: KnowledgeSnapshot, spec: QuerySpec) -> None:
        self.snapshot, self.spec = snapshot, spec
        self.joins = {j.id: j for j in snapshot.joins}
        self.concepts = {
            (b.table, b.columns[0]): c.name
            for c in snapshot.concepts
            for b in c.bindings
            if b.aligned and len(b.columns) == 1
        }
        metrics = {m.id: m.table for m in snapshot.metrics}
        # Its figures by the table whose rows they count.
        self.figures: dict[str, list[Measure]] = defaultdict(list)
        for m in spec.measures:
            if table := m.table or metrics.get(m.metric or "", ""):
                self.figures[table].append(m)


class _Ruling:
    """A document's rule beside a question that counts rows of the table it is of."""

    def __init__(self, asked: _Asked, rule: Route) -> None:
        self.asked, self.rule = asked, rule
        self.figures = asked.figures[rule.rows]
        self.own = _held(asked.joins, rule.table, rule.column, rule.via)

    @cached_property
    def of_them(self) -> bool | None:
        """Whether every row the question's figures count is one the rule is of (True), or none
        is (False). None: some may be others, or nothing here says which it is of."""
        if not self.rule.partial:
            return True
        from core.query.restated_rows import kept_among  # it reads the plan, which reads settled

        of = [normalized(DefinitionCondition.model_validate(c)) for c in self.rule.conditions]
        if any(map(condition_problem, of)):
            return None
        meets = [Condition.model_validate(c.model_dump()) for c in of]
        snapshot, spec = self.asked.snapshot, self.asked.spec
        found = {kept_among(snapshot, self.rule.rows, [spec, m], meets) for m in self.figures}
        if found == {False}:
            return False
        return True if found == {True} and not self.rule.unread else None

    def by_it[R: (Condition, Dimension)](self, ref: R) -> R | None:
        """A reference to the rule's concept as the rule reads it. None where it is left as it is:
        the rule's own column by another relation it names, or by none where others lead there
        that are not known to reach the same row; and one of two things the question means."""
        rule = self.rule
        if (ref.table, ref.column) == (rule.table, rule.column):
            if tuple(ref.via) != rule.via and (ref.via or not self._unasked):
                return None
        elif self._read(ref) != self.own and (self._two or self._thing(ref) in self._named):
            return None
        return self._ruled(ref)

    def moves(self, ref: Condition | Dimension) -> bool:
        """Whether the rule would read a reference to its concept by another relation."""
        return self._read(ref) != self.own and self.by_it(ref) is not None

    @cached_property
    def _unasked(self) -> bool:
        """Whether a reference to the rule's own column that names no relation is read by the
        rule's, which is of its rows alone: beside figures of other tables, each part reads
        the column its own way (plan/resolve._read_as)."""
        rule = self.rule
        alone = set(self.asked.figures) == {rule.rows}
        return alone and _one_of_several(self.asked.snapshot, rule.rows, rule.table, rule.via)

    def _read(self, ref: Reference) -> Held | None:
        return _read_from(self.asked.snapshot, self.asked.joins, self.rule.rows, ref)

    def _thing(self, ref: Reference) -> Held | None:
        """What a reference to the rule's concept reads of its rows, the rule's own where it
        names none of several relations; None: a reference to anything else."""
        if self.asked.concepts.get((ref.table, ref.column)) != self.rule.concept:
            return None
        return self._read(ref) or self.own

    def _references(self, parts: Iterable[BaseModel]) -> list[Reference]:
        """The references of `parts`, but for those of what other rows are required by."""
        return [r for p in parts for at, r in references(p) if "rows_in" not in at.split(".")]

    def _things(self, parts: Iterable[BaseModel]) -> frozenset[Held]:
        found = map(self._thing, self._references(parts))
        return frozenset(thing for thing in found if thing is not None)

    @cached_property
    def _named(self) -> set[Held | None]:
        """What the question reads the rule's own column of by a relation it names, another than
        the rule's: its own word for that, which is kept wherever it reads the same."""
        spec, rule = self.asked.spec, self.rule
        refs = self._references([*spec.filters, *spec.dimensions, *self.figures])
        own = [r for r in refs if (r.table, r.column) == (rule.table, rule.column)]
        return {self._thing(r) for r in own} - {self.own}

    @cached_property
    def _two(self) -> bool:
        """Whether the question means two things by the rule's concept: read as one, it would
        say one thing twice."""
        spec = self.asked.spec
        if len(self._things(spec.dimensions)) > 1:
            return True
        alike: dict[str, set[frozenset[Held]]] = defaultdict(set)
        for m in self.figures:
            if self._two_of_a_row([*spec.filters, *m.filters]):
                return True
            ruled = [with_leaves(f, self._ruled) for f in m.filters]
            as_one = m.model_copy(update={"label": "", "filters": ruled}).model_dump_json()
            alike[as_one].add(self._things(m.filters))
        return any(len(things) > 1 for things in alike.values())

    def _two_of_a_row(self, conditions: Sequence[Condition | ConditionTree]) -> bool:
        """Whether conditions on one row hold it to two things: one of them to both, or two of
        them, neither of which, read as one, only narrows the other."""
        read = [(c, things) for c in conditions if (things := self._things([c]))]
        return any(len(things) > 1 for _, things in read) or any(
            one != other and not self._narrows(a, b)
            for (a, one), (b, other) in combinations(read, 2)
        )

    def _narrows(self, a: Condition | ConditionTree, b: Condition | ConditionTree) -> bool:
        from core.query.restated_rows import kept_among  # as of_them does

        if not (isinstance(a, Condition) and isinstance(b, Condition)):
            return False
        pair, rows = (self._ruled(a), self._ruled(b)), self.rule.rows
        within = (kept_among(self.asked.snapshot, rows, [x], [y]) for x, y in (pair, pair[::-1]))
        return [w is True for w in within].count(True) == 1

    def _ruled[R: (Condition, Dimension)](self, ref: R) -> R:
        if self._thing(ref) is None:
            return ref
        rule = self.rule
        way = {"table": rule.table, "column": rule.column, "via": list(rule.via)}
        return ref.model_copy(update=way)


def _onward(asked: _Asked, rulings: Sequence[_Ruling]) -> dict[str, tuple[list[str], str]]:
    """The tables the rules applied lead the question's rows to by one of several relations that
    reach one row, where the plan does not know which they say (settled: of all of the rows): by
    each, the relation and the documents. Any column of them that names none is read by it, as
    the rule's own is."""
    if len(asked.figures) != 1:
        return {}
    by = {r.rule: r.of_them for r in rulings}
    said, found = settled(asked.snapshot), {}
    for ends, ways in _led(asked.snapshot, [r for r in by if by[r] is not False]).items():
        [(way, rules), *others] = ways.items()
        if others or said.get(ends) == way or not _one_of_several(asked.snapshot, *ends, way):
            continue
        if documents := sorted({r.document for r in rules if by[r]}):
            found[ends[1]] = list(way), ", ".join(documents)
    return found


def routed(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> tuple[QuerySpec, list[Note]]:
    """`spec` with each condition and breakdown on another column of a rule's concept, of
    rows the rule is of, read through the rule's column and relation; and what was so."""
    rules = routes(snapshot)
    if not rules or not spec.answerable:
        return spec, []
    asked = _Asked(snapshot, spec)
    rulings = [_Ruling(asked, r) for r in rules if r.rows in asked.figures]
    onward = _onward(asked, rulings)
    notes: list[Note] = []

    def said(code: str, ref: Condition | Dimension, **params: str) -> None:
        reference = ref.label if isinstance(ref, Dimension) and ref.label else ref.column
        one = note(code, reference=reference, **params)
        if one not in notes:
            notes.append(one)

    def quoted(of: Iterable[_Ruling]) -> str:
        return ", ".join(f"'{d}'" for d in sorted({r.rule.document for r in of}))

    def read[R: (Condition, Dimension)](ref: R) -> R:
        concept = asked.concepts.get((ref.table, ref.column))
        of_it = [r for r in rulings if r.rule.concept == concept]
        if not of_it and not ref.via and ref.table in onward:
            way, document = onward[ref.table]
            said("document.route", ref, document=document)
            return ref.model_copy(update={"via": way})
        applied = [r for r in of_it if r.of_them]
        if not applied:
            if passed := [r for r in of_it if r.moves(ref)]:
                said("document.route_partial", ref, documents=quoted(passed))
            return ref
        # Each way the rules read this concept of the rows counted, once however many
        # documents say it.
        bearing = [r for r in of_it if r.of_them is not False]
        if len({(r.rule.table, r.rule.column, r.rule.via) for r in bearing}) > 1:
            said("document.route_conflict", ref, documents=quoted(bearing))
            return ref
        if (by_it := applied[0].by_it(ref)) is None:
            return ref
        # Said of one written as the rule reads it already too: it is the document's rule that
        # it is read so, and the answer's review reads why this relation (2026-12-02: unsaid,
        # the review doubted the staff's store and the answer was refused).
        document = ", ".join(sorted({r.rule.document for r in applied}))
        said("document.route", ref, document=document)
        return by_it

    # A tree's conditions on a column are each read as one alone is (cond.tree); its
    # numbers computed on each row are as written.
    changed = spec.model_copy(
        update={
            "filters": [with_leaves(f, read) for f in spec.filters],
            "dimensions": [read(d) for d in spec.dimensions],
            "measures": [
                m.model_copy(update={"filters": [with_leaves(f, read) for f in m.filters]})
                for m in spec.measures
            ],
        }
    )
    return (changed, notes) if notes else (spec, [])
