"""A word of the question the spec's writer tied to the data by its own reading, asked back
before any answer rests on it.

The writer lists in `assumed_terms` each word it read through no term, exact label,
synonym or document (spec.AssumedTerm): its guess at what the person means. The answer is
not given on the guess: the words are asked back in one question (kind "term"), what each
means, and read as the person says once answered in this conversation (`answered`). A word
the knowledge names (a term or its synonym, a metric's name, label or synonym, a document's
definition), in any of the project's languages or spelled otherwise, is the knowledge's to
define, never asked here. Nor is a word of a document's own statement the person never said:
"settlement date", in the rule a figure is computed by, asked back of someone who asked for
that figure, asks what they cannot know. It is the document's in each language its statement
was prepared in: a handbook that leaves out "the company's own accounts" had a reader of
Korean asked what 자사 계정 means, who had asked for a month's jobs (2026-12-25). The column it
was read as is shown with the answer, as every guess is.

Over four BIRD-Interact full runs (2026-12-06/07) the QuerySpec's answers resting on such a
reading were right 21 times of 92, its other answers 172 of 368; of first turns, 10 of 64.
The 2026-10-08 ruling: a definition the knowledge does not hold is asked at question time,
the person's answer offered to be kept as knowledge.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Literal

from core.knowledge.document_definitions import called, said_at
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.semantics import _norm
from core.query.asked_words import asked, quoted_words
from core.query.document_statements import said, statements
from core.query.held import class_names, held_in
from core.query.spec import AlsoAsked, AssumedTerm, Clarification, QuerySpec

# What the writer adds in brackets beside a word: the column or the code it read it as.
_OPENS, _CLOSES = r"(\[\uff08\uff3b\u3010", r")\]\uff09\uff3d\u3011"
_ASIDE = re.compile(rf"\s*[{_OPENS}][^{_OPENS}{_CLOSES}]*[{_CLOSES}]\s*")


def _declared_output(snapshot: KnowledgeSnapshot, spec: QuerySpec, word: AssumedTerm) -> bool:
    """A user-visible physical FK directly identifies the related row in an explicit output."""
    if len(word.refers) != 1 or word.refers[0].values:
        return False
    ref = word.refers[0]
    table = next((t for t in snapshot.tables if t.id == ref.table), None)
    if not table or not ref.column or ref.column not in table._display_references:
        return False
    from core.query.requested_entity import stated_relationship
    from core.query.service_choice import spec_columns

    join_id, target, _, _ = table._display_references[ref.column]
    relation = next((j for j in snapshot.joins if j.id == join_id), None)
    if relation is None or not any(t.id == relation.parent_table for t in snapshot.tables):
        return False
    term = _key(word.term)
    if not stated_relationship(term, target):
        return False
    outputs = [o for o in spec.outputs if _key(o.asked) == term]
    if len(outputs) != 1 or outputs[0].form != "value" or outputs[0].identifier or outputs[0].needs:
        return False
    name = _key(outputs[0].column)
    dims = [d for d in spec.dimensions if _key(d.label) == name]
    if not name or len(dims) != 1 or any(_key(m.label) == name for m in spec.measures):
        return False
    d = dims[0]
    if (
        (d.table, d.column) != (table.id, ref.column)
        or d.via
        or d.labels
        or d.rows_in
        or d.membership
        or d.time_grain
        or d.bins
    ):
        return False
    if len(table.key_columns) != 1 or not any(
        e.table == table.id and [e.column] == table.key_columns and not e.via
        for e in spec.dimensions
    ):
        return False
    # The relationship evidence establishes a projection only. It cannot resolve a
    # predicated condition, a measure, or another occurrence of this foreign key.
    remaining = spec.model_copy(
        update={
            "dimensions": [e for e in spec.dimensions if e is not d],
            "assumed_terms": [],
            "restricting": [],
            "scopes": [],
            "stated": [],
            "lacks": [],
            "clarify": None,
        }
    )
    return ref.column not in spec_columns(snapshot, remaining).get(table.id, set())


def _key(word: str) -> str:
    return word.strip().casefold()


def known_words(snapshot: KnowledgeSnapshot) -> set[str]:
    """The words (casefolded) the knowledge names, in each language it is kept in: its terms
    and their synonyms, its metrics' names, labels and synonyms, its documents' defined
    words, and the classes the definitions of this question name."""
    words = {t.term for t in snapshot.terms} | {s for t in snapshot.terms for s in t.synonyms}
    words |= {w for m in snapshot.metrics for w in (m.name, m.label, *m.synonyms)}
    for item in (*snapshot.terms, *snapshot.metrics):
        words |= {w for form in item.i18n.values() for w in (form.label, *form.synonyms)}
    documented = getattr(snapshot, "_document_definitions", None) or []
    words |= {name for d in documented for name in called(d)}
    # The classes a definition given with this question puts rows in: its document names them.
    words |= class_names(held_in(snapshot))
    return {_key(w) for w in words if w.strip()}


def _named_otherwise(snapshot: KnowledgeSnapshot, word: str, known: Iterable[str]) -> bool:
    """Whether a word is one the knowledge names, written otherwise (said_at: its spacing, a
    hyphen, one or several of it): the whole of it, never a longer word holding one."""
    whole = (0, len(_norm(word)))
    return any(said_at(snapshot, name, word, names={}) == whole for name in known)


def person_said(
    question: str,
    history: Sequence[Mapping[str, Any]] | None,
    answered: Sequence[Mapping[str, Any]] | None,
) -> list[str]:
    """What the person wrote in this conversation: the question, those before it, and the
    replies to what was asked back."""
    asked_before = [str(turn.get("question", "")) for turn in history or ()]
    replies = [str(given.get("meaning", "")) for given in answered or ()]
    return [text for text in (question, *asked_before, *replies) if text.strip()]


def _a_document_s_own(snapshot: KnowledgeSnapshot, word: str, person: Sequence[str]) -> bool:
    """A word a document's statement given with the question writes, in its own language or one
    it was prepared in, and the person did not, in this spelling or another (said_at): one
    they wrote is theirs, however the writer lists it. What the writer adds beside it in
    brackets ("settlement date (stl_dt)") is no part of it."""
    word = _ASIDE.sub(" ", word).strip() or word
    given = [text for s in statements(snapshot) for text in (s.whole, s.prepared) if text]
    if not given or not said(word, given) or said(word, person):
        return False
    return all(said_at(snapshot, word, text, names={}) is None for text in person)


def _reads_as(word: AssumedTerm) -> Literal["stored", "condition"]:
    """What a guessed word reads as by what the writer tied it to: a condition when it named
    some of a column's values, else one value stored under another name."""
    return "condition" if any(ref.values for ref in word.refers) else "stored"


def unasked(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    answered: Sequence[Mapping[str, str]] | None,
    person: Sequence[str] | None = None,
) -> list[AssumedTerm]:
    """The words an answerable spec reads by its writer's guess that no one answered in this
    conversation and the knowledge does not name, each once, in the writer's order. `person`:
    what the person wrote in it (person_said); a word of a document's own that they did not is
    none of these."""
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
        if (
            key
            and key not in given
            and key not in known
            and not (period and key in period)
            and not _named_otherwise(snapshot, word.term, known)
            and not (person is not None and _a_document_s_own(snapshot, word.term, person))
            and not _declared_output(snapshot, spec, word)
        ):
            found.setdefault(key, word)
    return list(found.values())


def assumed_asked(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    answered: Sequence[Mapping[str, str]] | None,
    person: Sequence[str] | None = None,
) -> QuerySpec:
    """`spec`, or, where it rests on words its writer guessed (unasked), those words asked
    back in its place: one question naming each, the first its term, the others asked with
    it (computed_terms.as_asked keeps them to those still to ask)."""
    words = unasked(snapshot, spec, answered, person)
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
