"""Seeds: the knowledge items a question is known to be about before any table is picked,
by kind, with why each was found. A selected prompt keeps every seed (prompt_knowledge.
detail): a metric found by its approved name is never dropped to save tokens behind four
others BM25 ranks higher on its table.

Two finders give them: the question saying an approved name (exact: knowledge/meanings.
named_in, its meaning's other members with it), and the knowledge search (application/
knowledge/knowledge_search.py: words and meaning over each item's record, for a name
not registered). Both read the person's view: a seed names nothing they may not see.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field

from core.knowledge import meanings
from core.knowledge.model import KnowledgeSnapshot


@dataclass(frozen=True)
class Seeds:
    metrics: frozenset[str] = frozenset()
    terms: frozenset[str] = frozenset()
    concepts: frozenset[str] = frozenset()
    # "table.column": a column found by its own record (its label, description).
    columns: frozenset[str] = frozenset()
    # Tables found by their own record.
    tables: frozenset[str] = frozenset()
    # Why, one line each ("exact:청솔지표 -> metric dw.visits.return_rate"), for the log.
    reasons: tuple[str, ...] = field(default=(), compare=False)

    def __bool__(self) -> bool:
        return bool(self.metrics or self.terms or self.concepts or self.columns or self.tables)

    def __or__(self, other: Seeds) -> Seeds:
        return Seeds(
            metrics=self.metrics | other.metrics,
            terms=self.terms | other.terms,
            concepts=self.concepts | other.concepts,
            columns=self.columns | other.columns,
            tables=self.tables | other.tables,
            reasons=(*self.reasons, *other.reasons),
        )

    def within(self, snapshot: KnowledgeSnapshot) -> Seeds:
        """Only what `snapshot` (a person's view) holds: a seed found in a record written
        for a wider view is no seed of theirs."""
        tables = {t.id: t for t in snapshot.tables}
        columns = {f"{t.id}.{c.name}" for t in snapshot.tables for c in t.columns}
        return Seeds(
            metrics=self.metrics & {m.id for m in snapshot.metrics if m.table in tables},
            terms=self.terms & {t.term for t in snapshot.terms},
            concepts=self.concepts & {c.name for c in snapshot.concepts},
            columns=self.columns & columns,
            tables=self.tables & tables.keys(),
            reasons=self.reasons,
        )

    def table_ids(self, snapshot: KnowledgeSnapshot) -> set[str]:
        """The tables the seeds are on: what a selection starts from beside its own."""
        known = {t.id for t in snapshot.tables}
        found = set(self.tables)
        by_id = {m.id: m for m in snapshot.metrics}
        for metric_id in sorted(self.metrics):
            metric = by_id.get(metric_id)
            if metric is None:
                continue
            found.add(metric.table)
            if metric.divide_by and metric.divide_by in by_id:
                found.add(by_id[metric.divide_by].table)
        for term in snapshot.terms:
            if term.term in self.terms:
                found.update(ref.table for ref in term.refers if ref.table)
        # A concept adds none: it is a kind of thing many tables hold (서비스, 모델), and
        # its every identifier table seeded puts a question's intent prompt past the
        # target. Its tables are linked as any are.
        found.update(c.rsplit(".", 1)[0] for c in self.columns)
        return found & known


# A name that names more items than this (단말 수: a count on each of 30 tables) says
# which kind of item, not which one: its items are kept where their tables are linked,
# and add no table.
SPECIFIC = 3


def named(snapshot: KnowledgeSnapshot, question: str) -> Seeds:
    """The items whose specific approved names the question says (each names at most
    SPECIFIC items), with every other member of their meanings (청솔지표, a term linked
    to 재방문율's meaning, seeds the metric)."""
    specific, _ = _split(snapshot, question)
    return _of(meanings.expanded(snapshot, specific), "exact", {n.id: n.name for n in specific})


def taught(snapshot: KnowledgeSnapshot, words: Iterable[str]) -> Seeds:
    """The terms the person taught this question, replying to its questions back: seeds
    whether or not the question says them. A word asked about may be one of a document's
    rule the question reads, not of the question ("DSI" of "high-risk data flows"): left
    to the question's words, the definition the person gave was cut from every prompt and
    the question refused for want of it (2026-12-04, BIRD-Interact lite)."""
    held = {t.term for t in snapshot.terms}
    kept = sorted({w for w in words if w in held})
    return Seeds(terms=frozenset(kept), reasons=tuple(f"taught:{w} -> term {w}" for w in kept))


def replied(snapshot: KnowledgeSnapshot, replies: Iterable[str]) -> Seeds:
    """The items the person's replies to a question back name: "by loyal customers" answers
    with a word the knowledge defines, and the question it answers says none of it."""
    found = Seeds()
    for said in dict.fromkeys(replies):
        found |= named(snapshot, said)
    return found


def named_widely(snapshot: KnowledgeSnapshot, question: str) -> Seeds:
    """The items of the names the question says that name many (past SPECIFIC): kept in
    a selection's detail where their tables are linked, never adding one."""
    _, wide = _split(snapshot, question)
    return _of(wide, "exact_wide", {n.id: n.name for n in wide})


def _split(
    snapshot: KnowledgeSnapshot, question: str
) -> tuple[list[meanings.Named], list[meanings.Named]]:
    found = meanings.named_in(snapshot, question)
    by_name: dict[str, list[meanings.Named]] = {}
    for item in found:
        by_name.setdefault(meanings.normalised(item.name), []).append(item)
    specific = [n for items in by_name.values() if len(items) <= SPECIFIC for n in items]
    wide = [n for items in by_name.values() if len(items) > SPECIFIC for n in items]
    return specific, wide


def _of(items: Iterable[meanings.Named], why: str, said: dict[str, str]) -> Seeds:
    by_kind: dict[str, set[str]] = {"metric": set(), "term": set(), "concept": set()}
    reasons = []
    for item in items:
        if item.kind in by_kind:
            by_kind[item.kind].add(item.id)
            via = said.get(item.id) or (f"meaning {item.meaning_id}" if item.meaning_id else "")
            reasons.append(f"{why}:{via} -> {item.kind} {item.id}")
    return Seeds(
        metrics=frozenset(by_kind["metric"]),
        terms=frozenset(by_kind["term"]),
        concepts=frozenset(by_kind["concept"]),
        reasons=tuple(reasons),
    )
