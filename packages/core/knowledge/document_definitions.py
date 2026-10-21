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
from collections.abc import Callable, Sequence
from typing import Literal

from pydantic import BaseModel, Field

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TermKnowledge
from core.knowledge.name_collisions import names_of
from core.knowledge.semantics import _norm
from core.query.linking import said

# The endings a word may have beyond a name and still name its figure: a plural, or a
# count's or a total's ending (compacted).
_ENDINGS = frozenset({"s", "es", "수", "건수", "개수", "합계", "총계", "총합", "count", "total"})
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


def _compact(text: str) -> str:
    """Lower-cased, every space taken out: Korean compounds are spaced either way
    ("구매오더", "구매 오더")."""
    return "".join(_norm(text).split())


Canon = Callable[[str], str]


def canonical(snapshot: KnowledgeSnapshot) -> Canon:
    """A word as the knowledge's concepts name it: each concept's label, name or synonym
    in it written as the concept ("공급사" and "공급업체" are one supplier), compacted. A
    synonym of two concepts ("거래처" of customers and suppliers) stays as written; a
    one-letter one, and a Latin one of fewer than four, too (inside other words)."""
    owners: dict[str, set[str]] = {}
    for c in snapshot.concepts:
        for written in {c.name, c.label, *c.synonyms}:
            key = _compact(written)
            if len(key) >= (4 if key.isascii() else 2):
                owners.setdefault(key, set()).add(c.name)
    unique = sorted((k for k, v in owners.items() if len(v) == 1), key=len, reverse=True)
    if not unique:
        return _compact
    pattern = re.compile("|".join(re.escape(k) for k in unique))
    return lambda text: pattern.sub(
        lambda found: f"<{next(iter(owners[found.group(0)]))}>", _compact(text)
    )


def named(word: str, name: str, canon: Canon = _compact) -> bool:
    """Whether `word` is `name`, its words as the knowledge's concepts name them
    (canonical), or one is the other with a plural or a count's ending after it
    ("vendors", "거래처 수", "구매 금액 합계"). Another ending is another figure
    ("활성 공급업체 비율" is no count of them)."""
    a, b = canon(word), canon(name)
    if not a or not b:
        return False
    if a == b:
        return True
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    # Only an ending after it: a word before it ("활성" of "활성 거래처 수") is another name.
    return long.startswith(short) and long[len(short) :] in _ENDINGS


def metrics_named(
    snapshot: KnowledgeSnapshot, word: str, canon: Canon | None = None
) -> list[MetricKnowledge]:
    """The valid metrics `word` names (named), in the knowledge's order."""
    canon = canon or canonical(snapshot)
    return [
        m
        for m in snapshot.metrics
        if m.status == "valid" and any(named(word, n, canon) for n in names_of(m))
    ]


def terms_named(
    snapshot: KnowledgeSnapshot, word: str, canon: Canon | None = None
) -> list[TermKnowledge]:
    """A person's terms `word` is (the term or a synonym, as named)."""
    canon = canon or canonical(snapshot)
    w = canon(word)
    return [t for t in snapshot.terms if w in {canon(x) for x in [t.term, *t.synonyms]}]


# What a document says a word means right after it: "X은 …", "X란 …", "X means …".
_DEFINES = r"(?:은|는|이란|란|이라\s*함은|\s+means\b|\s+is\s+defined\s+as\b|\s+refers\s+to\b)"
_SENTENCE_END = re.compile(r"(?<=다)\.|\.(?=\s|$)|$")


def defined_in_text(snapshot: KnowledgeSnapshot, text: str) -> list[tuple[str, str]]:
    """The metrics' names a definition's text itself defines, beside its own word, and
    the words defining each (from the name to its sentence's end): one statement often
    says two ("…주문 금액은 총액이며, 실적 보고의 구매 금액은 소계로 집계한다"). A name
    counts with a count's ending taken off ("구매 금액 합계" is defined by "구매 금액은").
    Names of three letters or fewer are left: they are said inside other words."""
    lowered = text.lower()
    stems: set[str] = set()
    for m in snapshot.metrics:
        if m.status != "valid":
            continue
        for name in names_of(m):
            stems.add(name)
            head, _, last = name.rpartition(" ")
            if head and _compact(last) in _ENDINGS:
                stems.add(head)
    found: dict[str, tuple[int, int, str]] = {}
    for stem in sorted(stems, key=len, reverse=True):
        if len(_compact(stem)) <= 3:
            continue
        spaced = r"\s*".join(re.escape(part) for part in stem.split())
        for hit in re.finditer(rf"(?<![0-9a-z가-힣]){spaced}(?={_DEFINES})", lowered):
            end = _SENTENCE_END.search(text, hit.end())
            clause = text[hit.start() : end.end() if end else len(text)].strip()
            if any(hit.start() >= at and hit.end() <= until for at, until, _ in found.values()):
                continue  # inside a longer name already found there
            found.setdefault(_compact(stem), (hit.start(), hit.end(), clause))
    return [
        (text[at:until], clause) for at, until, clause in sorted(found.values(), key=lambda f: f[0])
    ]


def _column_said(snapshot: KnowledgeSnapshot, table: str, column: str, text: str) -> bool:
    columns = next((t.columns for t in snapshot.tables if t.id == table), [])
    found = next((c for c in columns if c.name == column), None)
    names = [column, column.replace("_", " "), *([found.label] if found and found.label else [])]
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


def _bound(snapshot: KnowledgeSnapshot, table: str) -> set[str]:
    """The concepts a table holds the key of: bound to it, or an identifier of one is
    a column of it."""
    return {
        c.name
        for c in snapshot.concepts
        if any(b.table == table for b in c.bindings)
        or any(i.startswith(f"{table}.") for i in c.identifiers)
    }


def metric_subject(snapshot: KnowledgeSnapshot, metric: MetricKnowledge) -> set[str]:
    """What a metric counts: its table, and the concepts whose keys it holds."""
    return {f"table:{metric.table}"} | {f"concept:{c}" for c in _bound(snapshot, metric.table)}


def term_subject(snapshot: KnowledgeSnapshot, term: TermKnowledge) -> set[str]:
    """What a person's term is of: the tables it refers to and the concepts they are."""
    tables = {r.table for r in term.refers if r.table}
    return {f"table:{t}" for t in tables} | {
        f"concept:{c}" for t in tables for c in _bound(snapshot, t)
    }


def _named_in(snapshot: KnowledgeSnapshot, words: str) -> set[str]:
    """The concepts and tables `words` say (a label, name or synonym of two letters or
    more, spaced either way)."""
    said_in = _compact(words)

    def says(names: Sequence[str]) -> bool:
        return any(len(_compact(n)) >= 2 and _compact(n) in said_in for n in names if n)

    found = {f"concept:{c.name}" for c in snapshot.concepts if says([c.name, c.label, *c.synonyms])}
    return found | {f"table:{t.id}" for t in snapshot.tables if says([t.label])}


def definition_subject(
    snapshot: KnowledgeSnapshot, word: str, concepts: Sequence[str], text: str = ""
) -> set[str]:
    """What a document's definition is of, as far as it can be told: the concepts of the
    knowledge the entities its statement names are (one it does not have, the document
    itself or a policy, tells nothing); else the concepts and tables its word says; else
    those its text says. Empty: not told."""
    known = {c.name for c in snapshot.concepts}
    linked = {f"concept:{c}" for c in concepts if c in known}
    return linked or _named_in(snapshot, word) or _named_in(snapshot, text)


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
    the definition's statement names. Another subject is one told (definition_subject)
    and met by none of the metric's (a word two subjects share is no conflict); one not
    told is not taken for another. A plain count (no condition, no column added up)
    states nothing to compare: it never conflicts."""
    if snapshot is None or not word.strip():
        return [], []
    canon = canonical(snapshot)
    subject = definition_subject(snapshot, word, list(concepts), text)

    def of(other: set[str]) -> bool:
        return not subject or bool(subject & other)

    metrics = [
        m.id
        for m in metrics_named(snapshot, word, canon)
        if of(metric_subject(snapshot, m))
        and _same_period(f"{word} {text}", m.label, m.description, *m.synonyms)
        and not states(snapshot, m, text)
    ]
    meaning = _norm(text)
    terms = [
        t.term
        for t in terms_named(snapshot, word, canon)
        if of(term_subject(snapshot, t)) and _norm(t.meaning) != meaning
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
