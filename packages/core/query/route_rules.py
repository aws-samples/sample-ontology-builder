"""The relation a document says an attribute of some rows is read through ("대여와 결제의
지점은 처리한 직원의 소속 매장으로 본다"), applied to a spec reading that attribute another way.

A rule of this kind is kept with its reads (document_definitions._of_reads): the rows, the
column it reads the attribute from, the one relation from the rows to that column's table,
and the concept the column is of. A spec counting those rows whose condition or breakdown is
on another column of that concept (the rented copy's store, inventory.store_id) reads it as
the rule says: the rule's column, through its relation, said as the relation used
(join.selected) and as the document's (document.route), whatever relation the model wrote
for it (2026-11-28: it wrote the rented copy's). One on the rule's own column that names no
relation, where others lead to its table too, is read through the rule's: left to the plan it
would be asked about, or read by another of those that reach one row today (plan/same_rows.py),
whose rows may part tomorrow. One that names another relation is left as it names it. A spec
replayed (a person's chosen relation applied to it) is not read here (answer); nor is anything
where the rule's relation no longer holds (its joins changed since it was read).

Two rules of the same rows and concept that read it differently (one document: the staff's
store, another: the rented copy's) are a conflict between the documents, not an order to
take the first of: neither is applied, and the answer says which documents disagree
(document.route_conflict), whatever order they were listed in.
"""

from dataclasses import dataclass
from typing import Any

from core.knowledge.model import KnowledgeSnapshot
from core.query.notes import Note, note
from core.query.plan.resolve_tables import relationships
from core.query.spec import Condition, Dimension, QuerySpec, with_leaves


@dataclass(frozen=True)
class Route:
    rows: str
    concept: str
    table: str
    column: str
    via: tuple[str, ...]
    document: str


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
                )
            )
    return found


def _counted(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> set[str]:
    metrics = {m.id: m.table for m in snapshot.metrics}
    return {m.table or metrics.get(m.metric or "", "") for m in spec.measures} - {""}


def _taken_unnamed(snapshot: KnowledgeSnapshot, rule: Route) -> bool:
    """Whether a reference that names no relation can only be read through the rule's."""
    chains = [c for group in relationships(snapshot, rule.rows, rule.table) for c in group]
    return [tuple(j.id for j in chain) for chain in chains] == [rule.via]


def routed(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> tuple[QuerySpec, list[Note]]:
    """`spec` with each condition and breakdown on another column of a rule's concept, of
    rows the rule is of, read through the rule's column and relation; and what was so."""
    rules = routes(snapshot)
    if not rules or not spec.answerable:
        return spec, []
    counted = _counted(snapshot, spec)
    bound = {
        (b.table, b.columns[0]): c.name
        for c in snapshot.concepts
        for b in c.bindings
        if b.aligned and len(b.columns) == 1
    }
    notes: list[Note] = []
    said: set[tuple[str, str]] = set()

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
        if not ways:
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
        [((table, column, via), [rule, *_])] = ways.items()
        document = ", ".join(sorted({r.document for r in ways[(table, column, via)]}))
        if (table, column) == (ref.table, ref.column):
            own = tuple(ref.via or ())
            # The rule's relation is one of its rows': of figures of other tables beside
            # them, each part reads the column its own way (plan/resolve._read_as).
            if own != via and (own or counted != {rule.rows} or _taken_unnamed(snapshot, rule)):
                return ref
            # Written as the rule reads it already: still the document's rule that it is
            # read so, said, so the answer's review reads why this relation (2026-12-02:
            # unsaid, the review doubted the staff's store and the answer was refused).
            if (concept or "", reference) not in said:
                said.add((concept or "", reference))
                notes.append(note("document.route", reference=reference, document=document))
            return ref.model_copy(update={"via": list(via)})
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
