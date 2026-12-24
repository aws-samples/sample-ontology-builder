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

A question that reads the concept of those rows by two things (the staff's store and the
copy's) tells them apart itself: the rule makes neither the other, and each is read as
written. One that reads it by one other thing alone is read as the rule says, whatever its
words mean by it ("the rentals of the customers who belong to store 1"): they are not read here.

A rule the document says of some of its rows ("온라인 대여의 지점은 …"), or with a part no
column says, is applied to none (Route.partial): which of a question's rows it is of is not
told here (2026-12-25: the counter's rentals were counted by the online ones' store).

Two rules of the same rows and concept that read it differently (one document: the staff's
store, another: the rented copy's) are a conflict between the documents, not an order to
take the first of: neither is applied, and the answer says which documents disagree
(document.route_conflict), whatever order they were listed in. So is a rule of all of the
rows with one of some of them that reads those differently.
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from typing import Any

from pydantic import BaseModel

from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot
from core.query.join_choice import Reference, references
from core.query.notes import Note, note
from core.query.plan.resolve_tables import relationships
from core.query.spec import ColumnRef, Condition, Dimension, QuerySpec, with_leaves


@dataclass(frozen=True)
class Route:
    rows: str
    concept: str
    table: str
    column: str
    via: tuple[str, ...]
    document: str
    # Of some of its rows alone, or of which no column says: applied to no question's.
    partial: bool = False


# What of a rule's structure says which of its rows it is of, or that a part of it is unsaid.
_OF_SOME = ("conditions", "comparisons", "related_rows", "unmapped")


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
                    partial=any(structure.get(part) for part in _OF_SOME),
                )
            )
    return found


def _counted(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[tuple[str, str]]:
    """The table whose rows each measure counts and the column of theirs it does it by, in
    their order: "" where it names none."""
    metrics = {m.id: (m.table, m.target_column or "") for m in snapshot.metrics}
    return [
        (m.table, m.column or "") if m.table else metrics.get(m.metric or "", ("", ""))
        for m in spec.measures
    ]


def settled(snapshot: KnowledgeSnapshot) -> dict[tuple[str, str], tuple[str, ...]]:
    """The one relation the documents say goes from some rows to a table, by the two: to a
    rule's own table, and on from its column to the concept's own rows (from the staff's
    store_id, to the store). None where rules differ: neither goes before the other."""
    rules = routes(snapshot)
    if not rules:
        return {}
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
    said: dict[tuple[str, str], set[tuple[str, ...]]] = defaultdict(set)
    whole = set()
    for r in rules:
        ways = [(r.table, r.via)] + [
            (j.parent_table, (*r.via, j.id))
            for j, parent in on[r.table, r.column]
            if (r.concept, j.parent_table, parent) in own
        ]
        for table, way in ways:
            said[r.rows, table].add(way)
            if not r.partial:
                whole.add((r.rows, table))
    return {ends: next(iter(said[ends])) for ends in whole if len(said[ends]) == 1}


def _one_of_several(snapshot: KnowledgeSnapshot, rule: Route) -> bool:
    """Whether the rule's relation is one of several to its table that reach one row, and there
    is no other: a reference that names none is read by one of them, unasked."""
    groups = relationships(snapshot, rule.rows, rule.table)
    ways = [tuple(j.id for j in chain) for chain in groups[0]] if len(groups) == 1 else []
    return len(ways) > 1 and rule.via in ways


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


def routed(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> tuple[QuerySpec, list[Note]]:
    """`spec` with each condition and breakdown on another column of a rule's concept, of
    rows the rule is of, read through the rule's column and relation; and what was so."""
    rules = routes(snapshot)
    if not rules or not spec.answerable:
        return spec, []
    measured = _counted(snapshot, spec)
    counted = {table for table, _ in measured} - {""}
    bound = {
        (b.table, b.columns[0]): c.name
        for c in snapshot.concepts
        for b in c.bindings
        if b.aligned and len(b.columns) == 1
    }
    joins = {j.id: j for j in snapshot.joins}
    notes: list[Note] = []
    said: set[tuple[str, str]] = set()

    @cache
    def told_apart(rule: Route) -> bool:
        """Whether the question reads the rule's concept of its rows by two things: by two
        columns that hold it (_held), the rule's where a reference names none of several
        relations. One that names another than the rule's to its own column is a thing apart
        of itself: it is kept, so what else reads the same is."""
        own = _held(joins, rule.table, rule.column, rule.via)
        parts: list[BaseModel] = [*spec.filters, *spec.dimensions]
        refs: list[Reference] = []
        for m, (rows, column) in zip(spec.measures, measured, strict=True):
            if rows == rule.rows:
                parts.append(m)
                refs.append(ColumnRef(table=rows, column=column))
        refs += [ref for part in parts for _, ref in references(part)]
        things = set()
        for ref in refs:
            if bound.get((ref.table, ref.column)) == rule.concept:
                held = _read_from(snapshot, joins, rule.rows, ref) or own
                named = (ref.table, ref.column) == (rule.table, rule.column) and held != own
                things.add((held, named))
        return len(things) > 1

    def read(ref: Condition | Dimension) -> Condition | Dimension:
        if not ref.table or not ref.column:
            return ref
        concept = bound.get((ref.table, ref.column))
        # Each way the rules read this concept of the rows counted, once however many
        # documents say it; the documents of each.
        ways: dict[tuple[str, str, tuple[str, ...]], list[Route]] = {}
        for r in rules:
            if r.concept == concept and r.rows in counted:
                ways.setdefault((r.table, r.column, r.via), []).append(r)
        if all(r.partial for same in ways.values() for r in same):
            return ref
        reference = ref.label if isinstance(ref, Dimension) and ref.label else ref.column
        if len(ways) > 1:
            if (concept or "", reference) not in said:
                said.add((concept or "", reference))
                documents = sorted({r.document for same in ways.values() for r in same})
                notes.append(
                    note(
                        "document.route_conflict",
                        reference=reference,
                        documents=", ".join(f"'{d}'" for d in documents),
                    )
                )
            return ref
        [((table, column, via), same)] = ways.items()
        rule, *_ = whole = [r for r in same if not r.partial]
        document = ", ".join(sorted({r.document for r in whole}))
        if (table, column) == (ref.table, ref.column):
            written = tuple(ref.via or ())
            # The rule's relation is one of its rows': of figures of other tables beside
            # them, each part reads the column its own way (plan/resolve._read_as).
            if written != via and (
                written or counted != {rule.rows} or not _one_of_several(snapshot, rule)
            ):
                return ref
            # Written as the rule reads it already: still the document's rule that it is
            # read so, said, so the answer's review reads why this relation (2026-12-02:
            # unsaid, the review doubted the staff's store and the answer was refused).
            if (concept or "", reference) not in said:
                said.add((concept or "", reference))
                notes.append(note("document.route", reference=reference, document=document))
            return ref.model_copy(update={"via": list(via)})
        own = _held(joins, table, column, via)
        if _read_from(snapshot, joins, rule.rows, ref) != own and told_apart(rule):
            return ref
        notes.append(note("document.route", reference=reference, document=document))
        return ref.model_copy(update={"table": table, "column": column, "via": list(via)})

    def read_condition(c: Condition) -> Condition:
        routed = read(c)
        assert isinstance(routed, Condition)
        return routed

    # A tree's conditions on a column are each read as one alone is (cond.tree); its
    # numbers computed on each row are as written.
    changed = spec.model_copy(
        update={
            "filters": [with_leaves(f, read_condition) for f in spec.filters],
            "dimensions": [read(d) for d in spec.dimensions],
            "measures": [
                m.model_copy(
                    update={"filters": [with_leaves(f, read_condition) for f in m.filters]}
                )
                for m in spec.measures
            ],
        }
    )
    return (changed, notes) if notes else (spec, [])
