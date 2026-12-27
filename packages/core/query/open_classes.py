"""The classes a document names and gives no limit (query/held.OpenClass): of "above 95% is near
complete, while 80% may have gaps" the rows of the first are told, and of the second one value
it has. Which rows are of such a class is never filled in:

- a question of a class with a limit is answered by it, whatever the others lack;
- one the rows of a class without a limit decide is asked back for it, in the reader's language
  and with the clause of the document that names the value (`needs`): of the rows of that class,
  of the rows divided by all of them, and of those outside a class, some of which may be of it
  ("all but the near complete ones"). So is one its writer gave a limit of its own (`_guessed`),
  or asks back of the class in words of its own;
- told in this conversation, the limit is the person's: the class is one of the definition's
  from then on, of the rows its document puts in none ("from 4 up" beside "above 8 is well
  kept" is 4 to 8), so that no answer of another class moves by it (`with_told`), and the
  answer says whose it is (`told_notes`). Told in words that bind to nothing of the catalog,
  it is not asked again: no spec computes it, and a later path writes its own query, told
  those words.
"""

from collections.abc import Iterable, Iterator, Mapping
from decimal import Decimal

from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.query.asked_words import asked
from core.query.document_statements import said
from core.query.held import (
    HeldDefinition,
    OpenClass,
    class_id,
    definition_of,
    held_of,
    is_document,
    is_session,
)
from core.query.notes import Note, note
from core.query.plan.errors import Unsupported
from core.query.plan.expression import exact
from core.query.plan.held import (
    _leaves,
    _numbers_in,
    _operand,
    _walk,
    collapsed,
    referenced,
    said_numbers,
)
from core.query.spec import (
    Clarification,
    ConditionTree,
    Dimension,
    LabelBranch,
    Labels,
    QuerySpec,
)
from core.query.text_figures import numbers


def _called(name: str) -> str:
    return " ".join(name.casefold().split())


def _said_in(words: str) -> set[Decimal]:
    """The numbers words write, one of a scale as what it comes to ("50 million") too."""
    return said_numbers(words) | {exact(n.value) for n in numbers(words)}


def with_told(d: HeldDefinition, terms: Iterable[TermKnowledge]) -> HeldDefinition:
    """`d` with each class it gives no limit told by the condition a person gave its name in
    this conversation, where it is one of the rows `d` puts in classes: after those with a
    limit of the document's, whose rows stay theirs."""
    if not d.open_classes or d.labels is None:
        return d
    given = {_called(t.term): held for t in terms if is_session(t) and (held := held_of(t))}
    told = {
        name: LabelBranch(label=c.name, when=held.condition)
        for c in d.open_classes
        if (held := given.get(name := _called(c.name))) is not None
        and (held.whole and held.table == d.table)
        and (held.condition is not None and not held.rows_in)
    }
    if not told:
        return d
    branches = [*d.labels.branches, *told.values()]
    left = [c for c in d.open_classes if _called(c.name) not in told]
    labels = d.labels.model_copy(update={"branches": branches})
    found = d.model_copy(update={"labels": labels, "open_classes": left})
    found._told = tuple(given[name] for name in told)
    return found


def _deciding(
    spec: QuerySpec, held: Mapping[str, HeldDefinition]
) -> Iterator[tuple[HeldDefinition, OpenClass]]:
    """The classes without a limit whose rows decide what a spec computes, by what it refers to."""
    written = [m for _, m in _walk(spec)]
    divided = {m.definition for m in written if isinstance(m, Dimension)}
    trees = [m for m in written if isinstance(m, ConditionTree)]
    outside = [m for tree in trees for c in tree.none_of or [] for _, m in _walk(c)]
    left_out = {m.definition for m in outside if isinstance(m, ConditionTree)}
    for i in referenced(spec):
        d = held.get(definition_of(i))
        for c in d.open_classes if d is not None else ():
            if i in divided | left_out or i == class_id(d.id, c.name):
                yield d, c


def _guessed(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    held: Mapping[str, HeldDefinition],
    question: str,
) -> Iterator[tuple[HeldDefinition, OpenClass]]:
    """The classes without a limit that a spec gives one, a number the person never wrote: the
    value their document says they are about, one it keeps the rows of a word by that is
    theirs, or that of a label it calls them by. What they wrote before this question, or in
    reply to one, is theirs as what it writes is. A class called by its name is told by what
    is written of it: in this question, or in a text of theirs that says the name ("orders of
    500 or more", asked before, gives "a normal order" no limit)."""
    from core.query.told_parts import asked_words, in_hand

    now = _said_in(question)
    replies = (f"{t.term}\n{t.words}" for t in in_hand(snapshot, documents=False))
    before = [(text, _said_in(text)) for text in (*asked_words(), *replies)]
    theirs = now.union(*(found for _, found in before))
    labels = [m for _, m in _walk(spec) if isinstance(m, Labels)]
    rows = [(b.label, b.when) for m in labels for b in m.branches]
    rows += [(m.otherwise, m) for m in labels if m.otherwise is not None]
    recorded = {_called(r.words) for r in spec.restricting}
    recorded |= {_called(a.term) for a in spec.assumed_terms}
    for d in held.values():
        if not d.open_classes or d.labels is None:
            continue
        leaves = [x for b in d.labels.branches for x in _leaves(b.when)]
        told_by = {_operand(x) for x in leaves}
        limits = {n for x in _leaves(spec) if _operand(x) in told_by for n in _numbers_in(x)}
        # A label whose limit is the person's may end where the document has another class
        # begin: "a normal order is 500 or more" is one below its prime orders' 900.
        ends = theirs | {n for x in leaves for n in _numbers_in(x)}
        for c in d.open_classes:
            of_it = now.union(*(found for text, found in before if said(c.name, (text,))))
            by = [(_numbers_in(m), ends) for name, m in rows if _called(name) == _called(c.name)]
            by += [(limits, theirs)] if _called(c.name) in recorded else []
            guessed = any(n - known or not n & of_it for n, known in by if n)
            if guessed or (limits - theirs) & _said_in(c.says):
                yield d, c


def _asked_back(
    asking: Clarification, held: Mapping[str, HeldDefinition], question: str
) -> Iterator[tuple[HeldDefinition, OpenClass]]:
    """The classes without a limit that a question back of the writer's is about: those it
    names, or, of the word itself, each its document leaves open, but where the question asks
    of a class with a limit."""
    words = [asking.term, *(w.term for w in asking.also)]
    called = {_called(w) for w in words}
    every = [(d, c) for d in held.values() for c in d.open_classes]
    found = [x for x in every if _called(x[1].name) in called]
    found = found or [x for x in every if said(x[1].name, words)]
    yield from found
    for d, c in every if not found else ():
        limited = [] if d.labels is None else [b.label for b in d.labels.branches]
        if _called(d.term) in called and not any(said(name, (question,)) for name in limited):
            yield d, c


def _documents(snapshot: KnowledgeSnapshot, d: HeldDefinition) -> list[str]:
    """The documents a definition's words are of: its source, given for this question, with
    each other that defines the word as it does, or those a person was shown when they picked it."""
    for t in snapshot.terms:
        if (of := held_of(t)) is not None and of.id == d.id:
            its = [t.source.removeprefix("document:")] if is_document(t) else []
            return list(dict.fromkeys([*its, *t.documents]))
    return []


def needs(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    held: Mapping[str, HeldDefinition],
    question: str,
) -> Clarification | Unsupported | None:
    """What a spec needs of a class without a limit (module doc): the question back for the
    first of them nobody told; Unsupported where they were told in words alone; None where it
    needs none."""
    if not any(d.open_classes for d in held.values()):
        return None

    # What a term of the class's name says of it, but for one read as classes it is open in.
    told = {
        _called(w)
        for t in snapshot.terms
        if (of := held_of(t)) is None or not of.open_classes
        for w in (t.term, *t.synonyms)
    }
    deciding: list[tuple[HeldDefinition, OpenClass]] = []
    if spec.answerable:
        written = collapsed(spec)
        deciding = list(_deciding(written, held))
        needed = [*deciding, *_guessed(snapshot, written, held, question)]
    else:
        needed = [] if spec.clarify is None else list(_asked_back(spec.clarify, held, question))
    for d, c in needed:
        if _called(c.name) in told:
            continue
        return Clarification(
            kind="term",
            term=c.name,
            question=asked("class_limit", options="", word=d.term, name=c.name, said=c.says),
            reads_as="condition",
            documents=_documents(snapshot, d),
        )
    return Unsupported("plan.unplanned", field="definitions.class_limit") if deciding else None


def told_notes(spec: QuerySpec, held: Mapping[str, HeldDefinition]) -> list[Note]:
    """The limits a person gave the classes a spec refers to, each said as theirs."""
    found: dict[str, Note] = {}
    for i in referenced(spec):
        d = held.get(definition_of(i))
        for one in d._told if d is not None else ():
            if i in (d.id, class_id(d.id, one.term)):
                found[one.id] = note("held.applied", term=one.term, words=one.words)
    return list(found.values())
