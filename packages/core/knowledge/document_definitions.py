"""A document's definition of a word the project's data defines otherwise.

A document's analysis states what its words mean (DocumentStatement of kind definition or
metric: "active vendor: a vendor with an approved purchase order in the last 90 days").
Two definitions conflict only when they are of one figure: like compared with like.

- The same word: a metric's name (its label, the alias its label ends with, a synonym:
  name_collisions.names_of) or a person's term, or that name with a plural or a counter
  after it ("vendors", "거래처 수"). Never by similarity.
- The same subject: what the definition is of, as linked (the concepts of the entities
  its statement names; without any, the concepts and tables its word names), meets what
  the metric counts (its table, the concepts bound to it). A word two subjects share
  ("active vendor" of a marketplace's sellers, and of the suppliers' table) is no conflict.
- The same period: a definition and a metric each saying a period grain (daily, monthly)
  say one of them both.
- Another scope: the definition does not state the metric's own (its conditions' columns
  and values, the column it adds up, read as the linker reads a question: linking.said).

Then the project holds two definitions of one figure: a decision (application/knowledge/
document_definitions.py makes it a card), and until it is made a question saying the
word is asked which of them it means (query/definition_choice.py), never answered from
the data's alone.
"""

import re
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TermKnowledge
from core.knowledge.name_collisions import names_of
from core.knowledge.semantics import _norm
from core.query.linking import said

# How much longer than a name a word saying it may be: a plural or a counter ("s", "수").
_ENDING = 2
# Aggregations whose figure is a column's values: the document states which column.
_OF_VALUES = {"sum", "avg", "min", "max"}


class DocumentDefinition(BaseModel):
    """One document's definition of a word, held against the data's while undecided."""

    word: str = Field(description="The word as the document writes it")
    meaning: str = Field(description="What the document says it means, its own words")
    kind: Literal["definition", "metric"] = "definition"
    document_id: str
    document_name: str = ""
    # Where it is said: document:{id}#analysis-{v}/segment-{n}, and the words quoted.
    citations: list[str] = []
    quotes: list[str] = []
    # The registry's case and candidate it is held as (empty before it is registered).
    case_id: str = ""
    candidate_id: str = ""
    # The concepts of the entities its statements name: what it is a definition of.
    concepts: list[str] = []
    # The metrics the word names that the document defines otherwise, and the words of a
    # person's terms of another meaning.
    metrics: list[str] = []
    terms: list[str] = []


# Period grains a definition or a metric says, by the words saying them.
_PERIODS = {
    "day": r"daily|days?|일간|일별|하루|당일",
    "week": r"weekly|weeks?|주간|주별",
    "month": r"monthly|months?|월간|월별|한 ?달",
    "quarter": r"quarterly|quarters?|분기",
    "year": r"yearly|annual|years?|연간|연도|년간",
}
_PERIOD_WORDS = {
    grain: re.compile(rf"(?<![a-z]){words}(?![a-z])") for grain, words in _PERIODS.items()
}


def periods(text: str) -> set[str]:
    """The period grains `text` says (day, week, month, quarter, year)."""
    lowered = text.lower()
    return {grain for grain, words in _PERIOD_WORDS.items() if words.search(lowered)}


def named(word: str, name: str) -> bool:
    """Whether `word` is `name` (normalised), or one is the other with only a plural or a
    counter after it ("vendors", "거래처 수")."""
    a, b = _norm(word), _norm(name)
    if not a or not b:
        return False
    if a == b:
        return True
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    # Only an ending after it: a word before it ("활성" of "활성 거래처 수") is another name.
    return long.startswith(short) and len(long[len(short) :].strip()) <= _ENDING


def metrics_named(snapshot: KnowledgeSnapshot, word: str) -> list[MetricKnowledge]:
    """The valid metrics `word` names (named), in the knowledge's order."""
    return [
        m
        for m in snapshot.metrics
        if m.status == "valid" and any(named(word, n) for n in names_of(m))
    ]


def terms_named(snapshot: KnowledgeSnapshot, word: str) -> list[TermKnowledge]:
    """A person's terms `word` is (the term or a synonym, normalised)."""
    w = _norm(word)
    return [t for t in snapshot.terms if w in {_norm(x) for x in [t.term, *t.synonyms]}]


def _column_said(snapshot: KnowledgeSnapshot, table: str, column: str, text: str) -> bool:
    columns = next((t.columns for t in snapshot.tables if t.id == table), [])
    found = next((c for c in columns if c.name == column), None)
    names = [column, *([found.label] if found and found.label else [])]
    return any(said(n, text) for n in names)


def states(snapshot: KnowledgeSnapshot, metric: MetricKnowledge, text: str) -> bool:
    """Whether the document's text states the metric's own definition: each condition's
    column and values, and the column a sum or an average adds up. A metric with neither
    (a plain count) is stated by any definition of the entity: nothing else to compare."""
    lowered = text.lower()
    needed = [
        _column_said(snapshot, metric.table, f.column, lowered)
        and all(said(v, lowered) for v in (f.value if isinstance(f.value, list) else [f.value]))
        for f in metric.filters
    ]
    if metric.aggregation in _OF_VALUES and metric.target_column:
        needed.append(_column_said(snapshot, metric.table, metric.target_column, lowered))
    return all(needed)


def _bound(snapshot: KnowledgeSnapshot, table: str, column: str | None = None) -> set[str]:
    """The concepts a table's rows are (an identity binding), or whose key `column` holds."""
    found = set()
    for c in snapshot.concepts:
        for b in c.bindings:
            if b.table == table and (b.identity or (column is not None and column in b.columns)):
                found.add(c.name)
        if column is not None and f"{table}.{column}" in c.identifiers:
            found.add(c.name)
    return found


def metric_subject(snapshot: KnowledgeSnapshot, metric: MetricKnowledge) -> set[str]:
    """What a metric counts: its table, and the concepts bound to it or to what it counts."""
    return {f"table:{metric.table}"} | {
        f"concept:{c}" for c in _bound(snapshot, metric.table, metric.target_column)
    }


def term_subject(snapshot: KnowledgeSnapshot, term: TermKnowledge) -> set[str]:
    """What a person's term is of: the tables it refers to and the concepts they are."""
    tables = {r.table for r in term.refers if r.table}
    return {f"table:{t}" for t in tables} | {
        f"concept:{c}" for t in tables for c in _bound(snapshot, t)
    }


def definition_subject(snapshot: KnowledgeSnapshot, word: str, concepts: Sequence[str]) -> set[str]:
    """What a document's definition is of: the concepts of the entities its statement
    names, as linked (one the knowledge does not have is a subject of its own, none of
    its metrics'); with none named, the concepts and tables its word names."""
    if concepts:
        return {f"concept:{c}" for c in concepts}
    said_in = word.lower()
    found = {
        f"concept:{c.name}"
        for c in snapshot.concepts
        if any(said(n, said_in) for n in [c.name, c.label, *c.synonyms] if n.strip())
    }
    found |= {
        f"table:{t.id}"
        for t in snapshot.tables
        if any(said(n, said_in) for n in [t.name, t.label] if n.strip())
    }
    return found


def _same_period(text: str, *named: str) -> bool:
    """Whether a definition and what it is compared with say one period grain, when both
    say one (neither or one of them saying none: nothing tells them apart)."""
    said_by, by = periods(text), periods(" ".join(named))
    return not said_by or not by or bool(said_by & by)


def conflicts(
    snapshot: KnowledgeSnapshot | None, word: str, text: str, concepts: Sequence[str] = ()
) -> tuple[list[str], list[str]]:
    """The metrics `word` names, of the definition's subject and period, whose scope
    `text` does not state; and the person's terms of it, of that subject, meaning
    something else: (metric ids, term words). `concepts`: the concepts of the entities
    the definition's statement names. A plain count (no condition, no column added up)
    states nothing to compare: it never conflicts."""
    if snapshot is None or not word.strip():
        return [], []
    subject = definition_subject(snapshot, word, list(concepts))
    metrics = [
        m.id
        for m in metrics_named(snapshot, word)
        if subject & metric_subject(snapshot, m)
        and _same_period(f"{word} {text}", m.label, m.description, *m.synonyms)
        and not states(snapshot, m, text)
    ]
    meaning = _norm(text)
    terms = [
        t.term
        for t in terms_named(snapshot, word)
        if subject & term_subject(snapshot, t) and _norm(t.meaning) != meaning
    ]
    return metrics, terms


def still_held(
    snapshot: KnowledgeSnapshot | None, held: Sequence[DocumentDefinition]
) -> list[DocumentDefinition]:
    """The definitions that still conflict with the knowledge as it is now, with the
    metrics and terms they conflict with now: one whose metric changed to the document's
    definition, or went, is no longer held (nothing to decide, nothing asked)."""
    if snapshot is None:
        return list(held)
    kept = []
    for d in held:
        metrics, terms = conflicts(snapshot, d.word, d.meaning, d.concepts)
        if metrics or terms:
            kept.append(d.model_copy(update={"metrics": metrics, "terms": terms}))
    return kept
