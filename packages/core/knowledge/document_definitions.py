"""A document's definition of a word the project's data defines otherwise.

A document's analysis states what its words mean (DocumentStatement of kind definition or
metric: "active vendor: a vendor with an approved purchase order in the last 90 days").
Where the word names a metric of the knowledge (its label, the alias its label ends with,
or a synonym: name_collisions.names_of) whose definition the document does not state
(its conditions' columns and values, the column it adds up), or a person's term of
another meaning, the project holds two definitions of one word. That is a decision
(application/knowledge/document_definitions.py makes it a card), and until it is made
a question saying the word is asked which of them it means (query/definition_choice.py),
never answered from the data's alone.

Matched by names, never by similarity: the word is a metric's or a term's name, or that
name with a plural or a counter after it ("vendors", "거래처 수"); a definition's text
states a column or a value as the linker reads a question (query/linking.said).
"""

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
    # The metrics the word names that the document defines otherwise, and the words of a
    # person's terms of another meaning.
    metrics: list[str] = []
    terms: list[str] = []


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


def conflicts(
    snapshot: KnowledgeSnapshot | None, word: str, text: str
) -> tuple[list[str], list[str]]:
    """The metrics `word` names whose definition `text` does not state, and the person's
    terms of it that mean something else: (metric ids, term words). A plain count (no
    condition, no column added up) states nothing to compare: it never conflicts (a
    definition of the entity, "a company we buy from", is no other way to count it)."""
    if snapshot is None or not word.strip():
        return [], []
    metrics = [m.id for m in metrics_named(snapshot, word) if not states(snapshot, m, text)]
    meaning = _norm(text)
    terms = [t.term for t in terms_named(snapshot, word) if _norm(t.meaning) != meaning]
    return metrics, terms
