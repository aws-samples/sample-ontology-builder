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

A name is no definition. Of the words asked so, "unpaid" of a paid date left empty and
"linguist" of a translator are what the data holds, called by another name, and asked back
the person can say only the word again: 4 of the 9 turns asked back on three businesses read
for the first time (2026-12-25). So the writer says of each word whether someone has to set
what counts (`needs_rule`: a limit, a grade, a formula) and what else of the catalog it could
be (`could_be`). One that needs a rule is asked. One that names something is asked where it
could name something else too, by the writer's word or by another column's own label, and is
otherwise read as it was read, the reading shown with the answer. So is one the answer before
this one read the same way, which the person saw and went on from.

A name read as what no one column holds ("automated bots" as the accounts of one category, a
score as the one a document computes) comes with no column named. It was asked for that alone,
though its writer saw no rule to set and nothing else it could be: of the 78 guesses of a full
BIRD-Interact run asked again with those two marks (2026-12-25), all 5 of this kind were right.
It is read as any other name is.
"""

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Literal

from core.knowledge.document_definitions import called, said_at
from core.knowledge.labels import labelled, table_label
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge, TermRef
from core.knowledge.semantics import _norm
from core.query.asked_words import asked, quoted_words
from core.query.document_statements import said, statements
from core.query.held import class_names, held_in
from core.query.notes import Note, note
from core.query.previous_answer import previous_answer
from core.query.proposals import columns_of
from core.query.spec import AlsoAsked, AssumedTerm, Clarification, Option, QuerySpec
from core.query.spec_edit import parts_on

# What an answer says of a word it read by its writer's guess and did not ask.
READ_AS = "word.read_as"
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


def _a_document_s_own(
    snapshot: KnowledgeSnapshot, guess: AssumedTerm, person: Sequence[str]
) -> bool:
    """A word a document's statement given with the question writes, in its own language or one
    it was prepared in, and the person did not, in this spelling or another (said_at): one
    they wrote is theirs, however the writer lists it. What the writer adds beside it in
    brackets ("settlement date (stl_dt)") is no part of it."""
    given = [text for s in statements(snapshot) for text in (s.whole, s.prepared) if text]
    word = _bare(guess)
    return bool(given) and said(word, given) and not _said_by(person, snapshot, word)


def _bare(word: AssumedTerm) -> str:
    """The word itself, without what its writer adds beside it in brackets."""
    return _ASIDE.sub(" ", word.term).strip() or word.term.strip()


def _said_by(person: Sequence[str], snapshot: KnowledgeSnapshot, word: str) -> bool:
    """Whether the person wrote the word, in this spelling or another."""
    return said(word, person) or any(
        said_at(snapshot, word, text, names={}) is not None for text in person
    )


def _read_before(snapshot: KnowledgeSnapshot, spec: QuerySpec, word: AssumedTerm) -> bool:
    """Whether the answer the person went on from read the word as this spec does: each part
    of this one on what the word is tied to is a part of that one. A word that needs a rule
    was read by one there only where the question before said it too: one said first now
    ("of the large ones") is read by nothing the answer before it held."""
    before = previous_answer()
    if before is None or before.spec is None:
        return False
    if word.needs_rule is not False and not _said_by([before.question], snapshot, _bare(word)):
        return False
    columns = columns_of(snapshot, word.refers)
    now = parts_on(spec, columns)
    return bool(now) and now <= parts_on(before.spec, columns)


def others(snapshot: KnowledgeSnapshot, word: AssumedTerm) -> list[TermRef]:
    """What else of the catalog a word could name than what it was read as: what its writer
    says it could, and, of a word read as one column, as a table or as no one column, every
    other column whose own label says it whole ("status" of a review, where a payment has one
    too), but the other end of a relationship of the one read, which holds the same."""
    read = {_ref(snapshot, r) for r in word.refers}
    found = {k: r for r in word.could_be if (k := _ref(snapshot, r)) is not None and k not in read}
    columns = columns_of(snapshot, word.refers)
    if len(columns) <= 1 and not any(r.values for r in word.refers):
        # A table read is known by its key, wherever that is written.
        keys = {(t.id, k) for t in _tables_read(snapshot, word) for k in t.key_columns}
        read_here = columns | keys
        same = set(read_here)
        for j in snapshot.joins:
            for child, parent in j.pairs:
                ends = {(j.child_table, child), (j.parent_table, parent)}
                same |= ends if ends & read_here else set()
        for t in snapshot.tables:
            for c in t.columns:
                names = [n for n in (c.label, *c.synonyms) if n.strip()]
                if (t.id, c.name) not in same and any(
                    said_at(snapshot, _bare(word), n, names={}) is not None for n in names
                ):
                    found.setdefault((t.id, c.name, ()), TermRef(table=t.id, column=c.name))
    return list(found.values())


def _tables_read(snapshot: KnowledgeSnapshot, word: AssumedTerm) -> list[TableKnowledge]:
    """The tables of the catalog a word was read as, no column of them named."""
    named = {r.table for r in word.refers if not r.column}
    return [t for t in snapshot.tables if t.id in named or f"{t.database}.{t.name}" in named]


def _ref(snapshot: KnowledgeSnapshot, ref: TermRef) -> tuple[str, str, tuple[str, ...]] | None:
    """One column of the catalog and the values of it a reference names; None of any other."""
    if not (held := columns_of(snapshot, [ref])):
        return None
    [(table, column)] = held
    return (table, column, tuple(sorted(ref.values)))


def _plain(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, word: AssumedTerm, person: Sequence[str] | None
) -> bool:
    """A word that calls something the data holds by another name and could name nothing else
    of it, or one the person never wrote: read as it was read, and said with the answer."""
    if _read_before(snapshot, spec, word):
        return True
    if word.needs_rule is not False:
        return False
    # Read as something the catalog does not hold: no reading at all.
    if word.refers and not (columns_of(snapshot, word.refers) or _tables_read(snapshot, word)):
        return False
    return (person is not None and not _said_by(person, snapshot, _bare(word))) or not others(
        snapshot, word
    )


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
    """The words an answerable spec reads by its writer's guess that are the person's to say
    the meaning of (_guesses), each once, in the writer's order."""
    guesses = _guesses(snapshot, spec, answered, person)
    return [word for word in guesses if not _plain(snapshot, spec, word, person)]


def read_as(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    answered: Sequence[Mapping[str, str]] | None,
    person: Sequence[str] | None = None,
) -> list[Note]:
    """What an answer says of each word it read by its writer's guess and asked no one (_plain):
    no reading of the writer's own rests under a figure unsaid."""
    guesses = _guesses(snapshot, spec, answered, person)
    return [
        note(READ_AS, word=word.term.strip(), meaning=word.meaning.strip())
        for word in guesses
        if _plain(snapshot, spec, word, person)
    ]


def _guesses(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    answered: Sequence[Mapping[str, str]] | None,
    person: Sequence[str] | None,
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
            and not (person is not None and _a_document_s_own(snapshot, word, person))
            and not _declared_output(snapshot, spec, word)
        ):
            found.setdefault(key, word)
    return list(found.values())


# The ways a word is offered to be read, at most.
WAYS = 4


def _ways(snapshot: KnowledgeSnapshot, word: AssumedTerm) -> list[Option]:
    """What a word could name, each a choice called as the catalog calls it: what it was read
    as first. None where that is no choice of two."""
    refs = [r for r in (*word.refers, *others(snapshot, word)) if _ref(snapshot, r) is not None]
    if len({_ref(snapshot, r) for r in word.refers}) != 1:
        return []  # read as several columns together: no one of them is the reading
    names = {c: labelled(snapshot, *c) for r in refs for c in [_column(snapshot, r)]}
    shared = Counter(names.values())
    ways: dict[str, Option] = {}
    for ref in refs:
        table, column = _column(snapshot, ref)
        name = names[table, column]
        # Two columns of one name are told apart by the table each is of.
        called = name if shared[name] == 1 else f"{table_label(snapshot, table)} · {name}"
        label = f"{called}: {', '.join(ref.values)}" if ref.values else called
        held = TermRef(table=table, column=column, values=ref.values)
        meaning = f"{word.term.strip()}: {label}"
        ways.setdefault(label, Option(label=label, meaning=meaning, refers=[held]))
    return list(ways.values())[:WAYS] if len(ways) > 1 else []


def _column(snapshot: KnowledgeSnapshot, ref: TermRef) -> tuple[str, str]:
    [found] = columns_of(snapshot, [ref])
    return found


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
    term = first.term.strip()
    ways = [] if rest or first.needs_rule is not False else _ways(snapshot, first)
    question = (
        asked("assumed_words", options="", words=quoted_words([w.term.strip() for w in words]))
        if rest
        else asked("assumed_which" if ways else "assumed", options="", word=term)
    )
    asking = Clarification(
        kind="term",
        term=term,
        question=question,
        options=ways,
        reads_as=_reads_as(first),
        also=[AlsoAsked(term=w.term.strip(), reads_as=_reads_as(w)) for w in rest],
    )
    return spec.model_copy(update={"answerable": False, "clarify": asking})
