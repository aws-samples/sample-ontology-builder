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
It is read as any other name is. Where its writer did name what else it could be, it is read so
all the same if its reading says something already defined, by a document, by the knowledge or
by the person in this conversation: "delay" as the glossary's "Days Overdue", "position value"
as what "your leverage ratio formula" multiplies. Of the words four full runs asked back
(2026-12-26), what the person then said was the writer's reading for all 13 of this kind, for 8
of the 12 others of no column and for 54 of the 97 tied to one: those are asked.

What the writer calls a name can be a rule all the same, and the spec it wrote says so: it
works one number out of several columns for the word ("adjusted bounce ratio" as the bounce
rate times one less the click-through rate), or keeps rows by several at once, or by what
another word is defined as ("potential financial strain" as the "signs of financial hardship"
the person had defined). Of the eleven answers of three BIRD-Interact runs that rested on such
a reading (2026-12-26), two were right: the person had another rule in mind. So a word of
their own question read by a rule is asked, its writer's reading offered to take as it is.
So is one of their question read as the one thing the data holds of it, and kept by how much of
that there is, from a number no one gave: "big orders" as another name of the amount, of 500 or
more (the review of 2026-12-27; in 2,891 readings of seven stored runs, no writer did so).
Two dates are the ends of one length of time, no rule; nor is one a word that says each column
of it itself ("the gap between the news score and the social score"), one read as several
things each shown by itself, or one a definition names in its initials ("Vendor Network
Centrality" read by the "VNC score"). A word only their reply said came with what they had
just explained, and is read as any other name is.

Which path computes the figure changes none of this. A spec whose fields cannot say the
calculation leaves it to a path that writes SQL, and its guess went with it unasked: that path
reads the word for itself, by a guess as good. So the word is asked before the question goes on
("topic" as the category of an article, its writer naming two other columns it could be, of a
question of a list in one cell: BIRD-Interact, 2026-12-30). No figure of this spec's rests on the
guess then, so only a word the person wrote is asked, and none where the spec also says that the
data lacks an input: what the word means would not give it.

Nor is a word asked whose meaning the person gives as they ask with it ("large markets are the
countries that sold 500 or more. List the large markets by region"), though its writer lists it
as its own reading (_explained).
"""

import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from itertools import pairwise
from typing import TYPE_CHECKING, Any, Literal

from core.knowledge.document_definitions import called, said_at
from core.knowledge.labels import labelled, table_label
from core.knowledge.likeness import taken_from
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge, TermRef
from core.knowledge.name_collisions import _initials
from core.knowledge.semantics import _norm
from core.knowledge.sql import is_time
from core.query.asked_words import asked, quoted_words
from core.query.computed_terms import ASKED_TOGETHER
from core.query.condition_coverage import dropped, numbers
from core.query.definition_choice import definition_said_at
from core.query.document_statements import folded, said, statements
from core.query.held import class_names, held_in
from core.query.notes import Note, note
from core.query.previous_answer import previous_answer
from core.query.proposals import columns_of
from core.query.restricting_words import _named, made_up
from core.query.spec import (
    AlsoAsked,
    AssumedTerm,
    Clarification,
    Option,
    QuerySpec,
    left_for_its_shape,
)
from core.query.spec_edit import parts_on
from core.query.worked_out import worked_out

if TYPE_CHECKING:
    from core.query.untold_values import Given, Kept

# What an answer says of a word it read by its writer's guess and did not ask, and of one
# whose reading its writer copied from what it was given (second_look).
READ_AS = "word.read_as"
READ_BY = "word.read_by"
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


# The comparisons that keep rows by how much of something there is, which someone has to set.
_LIMITS = frozenset({"<", "<=", ">", ">=", "between"})
# Where a number and what it is of meet in one word ("500GB").
_UNIT = re.compile(r"(?<=\d)(?=[^\W\d_])|(?<=[^\W\d_])(?=\d)")


def by_own_limits(
    snapshot: KnowledgeSnapshot, question: str, spec: QuerySpec, given: Callable[[], Given]
) -> frozenset[str]:
    """The words (their keys) the spec's writer calls another name of what the data holds, and
    whose rows it keeps by how much of that there is, from a number of its own: one that nothing
    it was given (`given`) writes, as it is or as the percentage of a share ("big orders" as those
    of 500 or more). Not one the writer says the question gives in words or in another unit ("over
    two hours" of minutes), nor any where one it states is held nowhere, which this may be; not 0,
    above or below which a number only has a sign, nor one or more of what is counted, which says
    that there is any; nor a day, which the periods' own checks hold. Nor is a limit this word's
    where the word is only what the column is called ("amount"), or where another is what the rows
    are kept by that column for (_of_another)."""
    from core.query.kept_units import given_forms, numbers_given
    from core.query.plan.held import _percent_of
    from core.query.told_parts import numbers as read
    from core.query.untold_values import spec_conditions

    if not spec.answerable or dropped(question, spec, numbers_given(snapshot, spec)):
        return frozenset()
    kept = [
        k
        for k in spec_conditions(snapshot, spec)
        if k.op in _LIMITS and not any(is_time(c) for _, c in k.columns)
    ]
    # Numbers are read without their sign ("below -70").
    stated = {abs(s.value) for s in numbers(question, spec).values() if s.value is not None}

    def stated_of(k: Kept, x: float) -> bool:
        """Whether the question states the number, or it in the unit its column is given in."""
        named = [(t.id, c.name) for t, c in k.columns]
        return bool(stated & {x, *map(float, given_forms(snapshot, named, x))})

    found: set[str] = set()
    for word in spec.assumed_terms:
        columns = columns_of(snapshot, word.refers)
        limits = [k for k in kept if columns & {(t.id, c.name) for t, c in k.columns}]
        if (
            word.needs_rule is not False
            or not limits
            or _only_names(snapshot, word, columns)
            or _of_another(snapshot, spec, word, columns)
        ):
            continue
        told = given()
        shares = {float(x) for text in told.texts for x in _percent_of(text).values()}
        own = {
            x
            for k in limits
            for n in made_up(snapshot, told, _bare(word), k)
            for x in read(n)
            if x and not (x == 1 and k.op in ("<", ">=") and not k.direct) and not stated_of(k, x)
        }
        if own - shares - {*read(_UNIT.sub(" ", told.question))}:
            found.add(_key(word.term))
    return frozenset(found)


def _only_names(
    snapshot: KnowledgeSnapshot, word: AssumedTerm, columns: Iterable[tuple[str, str]]
) -> bool:
    """Whether a word is no more than what one of some columns is called, or a part of it."""
    bare = _bare(word)
    return any(
        said_at(snapshot, bare, name, names={}) is not None
        for c in columns
        for name in _called(_column_of(snapshot, *c))
    )


def _of_another(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    word: AssumedTerm,
    columns: AbstractSet[tuple[str, str]],
) -> bool:
    """Whether the spec's writer says that another word of the question keeps rows by one of some
    columns: one it recorded so (`restricting`), or one it says someone has to set a rule for."""
    recorded = [r for r in spec.restricting if not _alike(word, r.words)]
    ruled = [w for w in spec.assumed_terms if w.needs_rule and not _alike(word, _bare(w))]
    return any(columns & _columns_named(snapshot, name) for r in recorded for name in r.by) or any(
        columns & columns_of(snapshot, w.refers) for w in ruled
    )


def _by_a_rule(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, word: AssumedTerm, limited: Iterable[str] = ()
) -> Literal["computed", "condition"] | None:
    """What the spec reads a word by, where that is a rule someone sets, whatever its writer
    says of it: one number worked out of several of the columns it was read as (worked_out),
    of the figures shown for it where any is; or rows kept by several of them at once, or by
    what another word is defined as, as the spec's own record of it says (`restricting`).
    None: read as one thing the data holds, or as several each shown by itself; a word that
    says each column of it, which is the person's own rule; or one the spec reads by a
    definition of the same name, one of the two written in the other's initials. One of the
    `limited` (by_own_limits) is kept by a limit of its writer's, whatever it was read as."""
    if _key(word.term) in limited:
        return "condition"
    columns = columns_of(snapshot, word.refers)
    if _things(snapshot, columns) == 1 or (columns and _says_each(snapshot, word, columns)):
        return None
    if any(_in_initials(word, name) for name in _defined_by(spec)):
        return None
    figures = worked_out(snapshot, spec, columns) if columns else []
    if shown := {_key(o.column) for o in spec.outputs if _alike(word, o.asked)}:
        figures = [f for f in figures if _key(f.label) in shown]
    if any(_things(snapshot, f.of) > 1 for f in figures):
        return "computed"
    defined = known_words(snapshot) | {_key(t) for t in spec.used_terms}
    for record in spec.restricting:
        if not _alike(word, record.words):
            continue
        # Each name is of one column, though several tables have one of a name with no table.
        kept = {min(of) for name in record.by if (of := _columns_named(snapshot, name))}
        by_another = {_key(name) for name in record.by} & defined - {_key(_bare(word))}
        if by_another or _things(snapshot, kept) > 1:
            return "condition"
    return None


def _defined_by(spec: QuerySpec) -> list[str]:
    """The names of what its writer says the spec reads the question's words by."""
    return [*spec.used_terms, *(name for record in spec.restricting for name in record.by)]


# An abbreviation as a name writes it: a word of capitals alone.
_CAPITALS = re.compile(r"(?<![^\W_])[A-Z]{2,}(?![^\W_])")


def _in_initials(word: AssumedTerm, name: str) -> bool:
    """Whether a word and a name are one, written in full and in its initials ("Vendor Network
    Centrality" of the "VNC score")."""
    bare = _bare(word)
    return any(
        _initials(short.casefold(), full.casefold())
        for written, full in ((name, bare), (bare, name))
        for short in _CAPITALS.findall(written)
    )


def _things(snapshot: KnowledgeSnapshot, columns: Iterable[tuple[str, str]]) -> int:
    """How many things some columns are: each by itself, but its dates together, which are the
    ends of one length of time."""
    held = {c: _column_of(snapshot, *c) for c in columns}
    dates = [c for c in held.values() if is_time(c)]
    return len(held) - len(dates) + bool(dates)


def _column_of(snapshot: KnowledgeSnapshot, table: str, column: str) -> ColumnKnowledge:
    return next(c for c in snapshot.table(table).columns if c.name == column)


def _columns_named(snapshot: KnowledgeSnapshot, name: str) -> set[tuple[str, str]]:
    """The columns a restricting record names (none by the name of a definition)."""
    return {
        (t.id, c.name) for t in snapshot.tables for c in t.columns if _named(snapshot, name, t, c)
    }


def _alike(word: AssumedTerm, words: str) -> bool:
    """Whether some words the spec's writer quotes of the question are a word it guessed, or
    hold it, or are a part of it ("average SPI" of "SPI", "hyper-active" of "hyper-active
    users")."""
    bare = _bare(word)
    return said(bare, [words]) or (bool(words.strip()) and said(words, [bare]))


def _says_each(
    snapshot: KnowledgeSnapshot, word: AssumedTerm, columns: Iterable[tuple[str, str]]
) -> bool:
    """Whether the word itself names every one of some columns, each in words of its own
    (two both labelled "score" are not both said by "risk score")."""
    places = [_place(snapshot, word, *c) for c in columns]
    held = sorted(p for p in places if p is not None)
    return len(held) == len(places) and all(a[1] <= b[0] for a, b in pairwise(held))


def _place(
    snapshot: KnowledgeSnapshot, word: AssumedTerm, table: str, column: str
) -> tuple[int, int] | None:
    """Where a word says a column, at the longest: by its label or a synonym, in any language
    it is kept in, or its own name."""
    names = _called(_column_of(snapshot, table, column))
    found = [said_at(snapshot, n, _bare(word), names={}) for n in names]
    return max((p for p in found if p is not None), key=lambda p: p[1] - p[0], default=None)


def _called(column: ColumnKnowledge) -> list[str]:
    """What a column is called: its own name, and its label and synonyms in each language."""
    forms = [column, *column.i18n.values()]
    return [
        n for n in (column.name, *(n for f in forms for n in (f.label, *f.synonyms))) if n.strip()
    ]


def _asked_in(
    person: Sequence[str] | None, answered: Sequence[Mapping[str, str]] | None
) -> Sequence[str] | None:
    """What the person wrote in this conversation but their replies to what was asked back."""
    replies = {str(given.get("meaning", "")) for given in answered or ()}
    return None if person is None else [text for text in person if text not in replies]


def _rule_guessed(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    word: AssumedTerm,
    asked_in: Sequence[str] | None,
    limited: Iterable[str] = (),
) -> bool:
    """A word of the person's own question (`asked_in`; None: unknown who wrote it) its writer
    calls another name of what the data holds, and reads by a rule of its own."""
    if word.needs_rule is not False or _by_a_rule(snapshot, spec, word, limited) is None:
        return False
    return asked_in is None or _said_by(asked_in, snapshot, _bare(word))


def _read_before(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, word: AssumedTerm, *, by_rule: bool
) -> bool:
    """Whether the answer the person went on from read the word as this spec does: each part
    of this one on what the word is tied to is a part of that one. A word read by a rule
    (`by_rule`) was read by it there only where the question before said it too: one said
    first now ("of the large ones") is read by nothing the answer before it held."""
    before = previous_answer()
    if before is None or before.spec is None:
        return False
    if by_rule and not _said_by([before.question], snapshot, _bare(word)):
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


def _by_a_definition(
    snapshot: KnowledgeSnapshot,
    word: AssumedTerm,
    answered: Sequence[Mapping[str, str]] | None,
) -> bool:
    """Whether what a word was read as names something defined that the word itself does not: by
    a document, by a term of the knowledge, or by the person when it was asked back."""
    documented = getattr(snapshot, "_document_definitions", None) or []
    names = {name for d in documented for name in called(d)}
    for term in snapshot.terms:
        names |= {term.term, *term.synonyms}
        names |= {name for form in term.i18n.values() for name in (form.label, *form.synonyms)}
    names |= {str(given.get("term", "")) for given in answered or ()}

    def says(text: str, name: str) -> bool:
        return definition_said_at(snapshot, name, text, names={}) is not None

    word_alone = _bare(word)
    return any(
        says(word.meaning, name) and not says(word_alone, name) for name in names if name.strip()
    )


def _plain(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    word: AssumedTerm,
    answered: Sequence[Mapping[str, str]] | None,
    person: Sequence[str] | None,
    settled: Iterable[str],
    limited: Iterable[str] = (),
) -> bool:
    """A word that calls something the data holds by another name and could name nothing else
    of it, one read as what something already defined says, one its writer has shown to be
    `settled` by what it was given (second_look), or one the person never wrote: read as it was
    read, and said with the answer."""
    if _is_settled(word, settled):
        return True
    by_rule = word.needs_rule is not False or _rule_guessed(
        snapshot, spec, word, _asked_in(person, answered), limited
    )
    if _read_before(snapshot, spec, word, by_rule=by_rule):
        return True
    if by_rule:
        return False
    if not word.refers and _by_a_definition(snapshot, word, answered):
        return True
    # Read as something the catalog does not hold: no reading at all.
    if word.refers and not (columns_of(snapshot, word.refers) or _tables_read(snapshot, word)):
        return False
    return (person is not None and not _said_by(person, snapshot, _bare(word))) or not others(
        snapshot, word
    )


def _is_settled(word: AssumedTerm, settled: Iterable[str]) -> bool:
    """Whether a word is one its writer has shown to be settled, written so or otherwise."""
    return any(_alike(word, one) for one in settled)


def _reads_as(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, word: AssumedTerm, limited: Iterable[str]
) -> Literal["stored", "computed", "condition"]:
    """What a guessed word reads as by what the writer tied it to: what the spec's rule for it
    makes of it (_by_a_rule), a condition when it named some of a column's values, else one
    value stored under another name."""
    if (by_rule := _by_a_rule(snapshot, spec, word, limited)) is not None:
        return by_rule
    return "condition" if any(ref.values for ref in word.refers) else "stored"


def unasked(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    answered: Sequence[Mapping[str, str]] | None,
    person: Sequence[str] | None = None,
    settled: Iterable[str] = (),
    limited: Iterable[str] = (),
) -> list[AssumedTerm]:
    """The words a spec reads by its writer's guess that are the person's to say
    the meaning of (_guesses), each once, in the writer's order: none of those `settled` by
    what the writer was given (second_look). `limited`: those it keeps rows by a limit of its
    own for (by_own_limits)."""
    guesses = _guesses(snapshot, spec, answered, person)
    return [w for w in guesses if not _plain(snapshot, spec, w, answered, person, settled, limited)]


def read_as(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    answered: Sequence[Mapping[str, str]] | None,
    person: Sequence[str] | None = None,
    settled: Iterable[str] = (),
) -> list[Note]:
    """What an answer says of each word it read by its writer's guess and asked no one (_plain):
    no reading of the writer's own rests under a figure unsaid. One `settled` is said to be
    read by what it was given, which its meaning copies."""
    guesses = _guesses(snapshot, spec, answered, person)
    return [
        note(
            READ_BY if _is_settled(word, settled) else READ_AS,
            word=word.term.strip(),
            meaning=word.meaning.strip(),
        )
        for word in guesses
        if _plain(snapshot, spec, word, answered, person, settled)
    ]


# Where one statement of what a person wrote ends: not at the point or the comma of a number.
_ENDS = re.compile(rf"(?:[!?;\n{_CLOSES}\u3002\uff01\uff1f\uff1b\uff0c\u3001]|[.,:](?!\d))+")


def _explained(
    snapshot: KnowledgeSnapshot, word: AssumedTerm, person: Sequence[str] | None
) -> bool:
    """Whether the person says what a word means as they ask with it: they write it twice, or an
    aside right after it, and one statement of theirs that writes it holds what the word was read
    as: half of that letter by letter (taken_from), and every number of it."""
    from core.query.told_parts import numbers as read

    bare = folded(_bare(word))
    reading = folded(word.meaning).replace(bare, " ")
    texts = [folded(text) for text in person or ()]
    says = [s for text in texts for s in _ENDS.split(text) if _said_by([s], snapshot, bare)]
    aside = re.compile(rf"{re.escape(bare)}\s*[{_OPENS}]")
    if len(says) < 2 and not any(map(aside.search, texts)):
        return False
    return any(
        {*read(reading)} <= {*read(s)} and taken_from(s.replace(bare, " "), reading) for s in says
    )


def _guesses(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    answered: Sequence[Mapping[str, str]] | None,
    person: Sequence[str] | None,
) -> list[AssumedTerm]:
    """The words a spec reads by its writer's guess that no one answered in this conversation and
    the knowledge does not name, each once, in the writer's order: of one that answers, or leaves
    the calculation to a later path for its shape alone (left_for_its_shape). `person`: what the
    person wrote in it (person_said). A word whose meaning they give there (_explained) is none of
    these, nor one of a document's own that they did not write, nor, where the calculation is left
    to another path, any word they did not."""
    leaves = left_for_its_shape(spec) and spec.refused_for != "data"
    if spec.clarify is not None or not (spec.answerable or leaves):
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
            and not (leaves and person and not _said_by(person, snapshot, _bare(word)))
            and not _explained(snapshot, word, person)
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


def _as_guessed(snapshot: KnowledgeSnapshot, word: AssumedTerm) -> Option:
    """The writer's own reading of a word, to take as it is."""
    held = sorted(columns_of(snapshot, word.refers))
    return Option(
        label=asked("as_guessed", options=""),
        description=word.meaning.strip(),
        meaning=f"{word.term.strip()}: {word.meaning.strip()}",
        refers=[TermRef(table=table, column=column) for table, column in held],
    )


def assumed_asked(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    answered: Sequence[Mapping[str, str]] | None,
    person: Sequence[str] | None = None,
    settled: Iterable[str] = (),
    limited: Iterable[str] = (),
) -> QuerySpec:
    """`spec`, or, where it rests on words its writer guessed (unasked), those words asked
    back in its place: one question naming each (the first ASKED_TOGETHER of them), the first
    its term, the others asked with it. One alone its writer took for a name and read by a
    rule is asked with that reading offered (_as_guessed)."""
    words = unasked(snapshot, spec, answered, person, settled, limited)[:ASKED_TOGETHER]
    if not words:
        return spec
    first, *rest = words
    term = first.term.strip()
    if rest:
        every = quoted_words([w.term.strip() for w in words])
        question, ways = asked("assumed_words", options="", words=every), []
    elif _rule_guessed(snapshot, spec, first, _asked_in(person, answered), limited):
        question = asked("assumed", options="", word=term)
        ways = [_as_guessed(snapshot, first)] if first.meaning.strip() else []
    else:
        ways = [] if first.needs_rule is not False else _ways(snapshot, first)
        question = asked("assumed_which" if ways else "assumed", options="", word=term)
    asking = Clarification(
        kind="term",
        term=term,
        question=question,
        options=ways,
        reads_as=_reads_as(snapshot, spec, first, limited),
        also=[
            AlsoAsked(term=w.term.strip(), reads_as=_reads_as(snapshot, spec, w, limited))
            for w in rest
        ],
    )
    return spec.model_copy(update={"answerable": False, "clarify": asking})
