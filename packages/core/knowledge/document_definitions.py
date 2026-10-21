"""A document's definition of a word the project's data defines otherwise.

A document's analysis states what its words mean (DocumentStatement of kind definition or
metric: "active vendor: a vendor with an approved purchase order in the last 90 days").
Each is matched to the metrics its word names (named: the word as the knowledge's
concepts name it, with a plural or a count's ending), and compared with each by
structure (definition_structure.py): equivalent (nothing to decide), different (a
confirmed conflict: a card, and a question saying the word over that metric is asked
which definition it means, query/definition_choice.py), or pending (it does not map onto
the catalog whole: said beside an answer, never asked).
"""

import re
from collections.abc import Callable, Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TermKnowledge
from core.knowledge.name_collisions import names_of
from core.knowledge.semantics import _norm

# The endings a word may have beyond a name and still name its figure: a plural, or a
# count's or a total's ending (compacted).
_ENDINGS = frozenset(
    {"s", "es", "수", "건", "건수", "개수", "합계", "총계", "총합", "count", "total"}
)


def stem(written: str) -> str:
    """A word (canonical) without the count's ending it ends with ("품질이슈건" ->
    "품질이슈"), as a question says the thing counted; itself without one."""
    for ending in sorted(_ENDINGS, key=len, reverse=True):
        if written.endswith(ending) and len(written) - len(ending) >= 2:
            return written[: -len(ending)]
    return written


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
    # The metrics the word names that the document defines otherwise (confirmed: by
    # structure or measured), and the words of a person's terms of another meaning.
    metrics: list[str] = []
    terms: list[str] = []
    # The metrics it was found equivalent to, and those whose comparison is pending (it
    # does not map onto the catalog whole). Additive: absent, none.
    equivalent: list[str] = []
    pending: list[str] = []
    # Of no metric's word, read whole onto the catalog: a question saying it may use it as
    # the document's definition (source-based, not approved), said so.
    usable: bool = False
    # Why, by metric id, in the person's words (the card's and the note's).
    reasons: dict[str, str] = {}
    # The definition as a structure of the catalog (definition_structure), when read.
    structure: dict[str, Any] | None = None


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


def _tokens(m: MetricKnowledge) -> set[str]:
    return {_compact(t) for name in [m.label, *m.synonyms] for t in name.split() if t.strip()}


def head(snapshot: KnowledgeSnapshot, word: str) -> str:
    """The word's head noun, as the metrics' names write words: its last word, or, for
    a compound written as one (구매금액), its longest ending of two letters or more that
    a metric's name holds as a word of its own ("금액"). "" when none does."""
    parts = _norm(word).split()
    last = _compact(parts[-1]) if parts else ""
    words = set().union(*(_tokens(m) for m in snapshot.metrics)) if snapshot.metrics else set()
    for start in range(len(last) - 1):
        if last[start:] in words:
            return last[start:]
    return last if len(parts) > 1 else ""


def shares_head(snapshot: KnowledgeSnapshot, word: str, metric: MetricKnowledge) -> bool:
    """Whether a metric's name (its label or a synonym) holds the word's head as a word:
    a reading of the same word ("총 결제 금액 합계" of 구매 금액), not just another column
    of the same table ("세금 합계")."""
    found = head(snapshot, word)
    return bool(found) and found in _tokens(metric)


def terms_against(snapshot: KnowledgeSnapshot | None, word: str, text: str) -> list[str]:
    """The person's terms of `word` that mean something else than `text`: a card of its
    own (a person's word stands until someone decides), never asked at a question (the
    term defines the word there)."""
    if snapshot is None:
        return []
    meaning = _norm(text)
    return [t.term for t in terms_named(snapshot, word) if _norm(t.meaning) != meaning]


def still_held(
    snapshot: KnowledgeSnapshot | None, held: Sequence[DocumentDefinition]
) -> list[DocumentDefinition]:
    """The definitions as the knowledge now holds their metrics: a metric gone, or now
    equivalent by structure to the document's (an edit made it so), is no longer one it
    conflicts with; one no longer conflicting and pending of nothing is held no more.
    Measured outcomes stand as measured while their metric is unchanged."""
    from core.knowledge.definition_structure import StructuredDefinition, compare

    if snapshot is None:
        return list(held)
    by_id = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    kept = []
    for d in held:
        structure = StructuredDefinition.model_validate(d.structure) if d.structure else None
        metrics = [
            i
            for i in d.metrics
            if i in by_id
            and (
                structure is None
                or compare(structure, by_id[i], snapshot).outcome in {"different", "measure"}
            )
        ]
        pending = [i for i in d.pending if i in by_id]
        if metrics or pending or d.terms or d.usable:
            kept.append(d.model_copy(update={"metrics": metrics, "pending": pending}))
    return kept
