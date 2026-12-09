"""A word of the question the spec's writer tied to the data by its own reading, asked back
before any answer rests on it.

The writer lists in `assumed_terms` each word it read through no term, exact label,
synonym or document (spec.AssumedTerm): its guess at what the person means. The answer is
not given on the guess: the words are asked back in one question (kind "term"), what each
means, and read as the person says once answered in this conversation (`answered`). A word
the knowledge names (a term or its synonym, a metric's name, label or synonym, a document's
definition) is the knowledge's to define, never asked here.

Over four BIRD-Interact full runs (2026-12-06/07) the QuerySpec's answers resting on such a
reading were right 21 times of 92, its other answers 172 of 368; of first turns, 10 of 64.
The 2026-10-08 ruling: a definition the knowledge does not hold is asked at question time,
the person's answer offered to be kept as knowledge.
"""

from collections.abc import Mapping, Sequence
from typing import Literal

from core.knowledge.model import KnowledgeSnapshot
from core.query.asked_words import asked, quoted_words
from core.query.spec import AlsoAsked, AssumedTerm, Clarification, QuerySpec


def _key(word: str) -> str:
    return word.strip().casefold()


def known_words(snapshot: KnowledgeSnapshot) -> set[str]:
    """The words (casefolded) the knowledge names: its terms and their synonyms, its
    metrics' names, labels and synonyms, its documents' defined words."""
    words = {t.term for t in snapshot.terms} | {s for t in snapshot.terms for s in t.synonyms}
    words |= {w for m in snapshot.metrics for w in (m.name, m.label, *m.synonyms)}
    documented = getattr(snapshot, "_document_definitions", None) or []
    words |= {d.word for d in documented}
    return {_key(w) for w in words if w.strip()}


def _reads_as(word: AssumedTerm) -> Literal["stored", "condition"]:
    """What a guessed word reads as by what the writer tied it to: a condition when it named
    some of a column's values, else one value stored under another name."""
    return "condition" if any(ref.values for ref in word.refers) else "stored"


def unasked(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, answered: Sequence[Mapping[str, str]] | None
) -> list[AssumedTerm]:
    """The words an answerable spec reads by its writer's guess that no one answered in this
    conversation and the knowledge does not name, each once, in the writer's order."""
    if not spec.answerable or spec.clarify is not None:
        return []
    given = {_key(str(g.get("term", ""))) for g in answered or ()}
    known = known_words(snapshot)
    # The words of a stated period are its own to read (period_calendar holds a calendar
    # the writer guessed, asking back itself).
    period = _key(spec.period.quote or "") if spec.period is not None else ""
    found: dict[str, AssumedTerm] = {}
    for word in spec.assumed_terms:
        key = _key(word.term)
        if key and key not in given and key not in known and not (period and key in period):
            found.setdefault(key, word)
    return list(found.values())


def assumed_asked(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, answered: Sequence[Mapping[str, str]] | None
) -> QuerySpec:
    """`spec`, or, where it rests on words its writer guessed (unasked), those words asked
    back in its place: one question naming each, the first its term, the others asked with
    it (computed_terms.as_asked keeps them to those still to ask)."""
    words = unasked(snapshot, spec, answered)
    if not words:
        return spec
    first, *rest = words
    question = (
        asked("assumed_words", options="", words=quoted_words([w.term.strip() for w in words]))
        if rest
        else asked("assumed", options="", word=first.term.strip())
    )
    asking = Clarification(
        kind="term",
        term=first.term.strip(),
        question=question,
        reads_as=_reads_as(first),
        also=[AlsoAsked(term=w.term.strip(), reads_as=_reads_as(w)) for w in rest],
    )
    return spec.model_copy(update={"answerable": False, "clarify": asking})
