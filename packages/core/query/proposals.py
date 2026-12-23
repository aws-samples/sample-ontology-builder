"""Knoria's concrete proposals in a question back, and what the person did with them.

A number a figure reads each value of a column as (a number for each grade) that no one
gave is never assumed (2026-12-05 ruling; value_mappings holds every query to it). It is
asked back with concrete proposals the writer makes (reads_as mapping: each option a
whole mapping, every value with its number), none applied until the person picks one or
says yes to one in their own words (terms: query/terms.term_from_option, term_from_text).
The one agreed to is this analysis's assumption (knowledge.model.Assumption): applied and
said in the answers of its conversation, carried to its later questions, never kept in
the knowledge. A reply that leaves the choice back ("use whatever you use", "I don't
know") agrees to nothing.

A mapping is proposed once in a conversation: proposed and not taken, the figure is left
out and named with what it needs, the rest of the question answered (asked_outputs.
left_out); a figure whose formula was asked once and not told is read so too
(computed_terms). Never a whole refusal for one figure, never asked a third time.

A figure is left out only after this conversation asked for what it needs and did not get
it (left_unasked): one left out on first sight is sent back once to be asked, and asked
back if left out so again (BIRD-Interact 2026-12-05: 17 and 21 turns of a run left out
"the formula for revenue per view", "the cut-off for 'high engagement'" never asked, asks
123 to 107 per run, follow-up accuracy 26.0 to 19.0). A word asked and answered that the
answer does not leave out is what the figure is computed from, never what it lacks: its
`needs` naming it says nothing of whether the figure was asked (BIRD-Interact 2026-12-09:
'the classification' left out for the category cut-offs on the Battery Efficiency Ratio,
a ratio whose formula the person gave, and the classification never asked).
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from core.knowledge.model import KnowledgeSnapshot, TermRef
from core.query.asked_outputs import AskedOutput, left_out
from core.query.asked_words import asked
from core.query.computed_terms import formula_unsaid
from core.query.path import Undefined
from core.query.spec import Clarification, Option, QuerySpec


class _Refers(Protocol):
    @property
    def refers(self) -> list[TermRef]: ...


class _Way(Protocol):
    """One proposal a writer makes (path.DerivedWay): its words and the columns it maps."""

    @property
    def way(self) -> str: ...

    @property
    def refers(self) -> list[TermRef]: ...


# The most proposals one question back offers.
MOST = 3


def proposes(clarification: Clarification) -> bool:
    """Whether a question back offers concrete proposals to pick (reads_as mapping)."""
    return clarification.kind == "term" and clarification.reads_as == "mapping"


def offered(clarification: Clarification) -> list[str]:
    """The proposals a question back offered, as offered (their labels)."""
    return [o.label for o in clarification.options] if proposes(clarification) else []


def columns_of(snapshot: KnowledgeSnapshot, refers: Iterable[TermRef]) -> set[tuple[str, str]]:
    """(table id, column) of each reference to a column the catalog holds."""
    tables = {t.id: t for t in snapshot.tables} | {
        f"{t.database}.{t.name}": t for t in snapshot.tables
    }
    found = set()
    for ref in refers:
        table = tables.get(ref.table or "")
        if table is not None and ref.column and ref.column in {c.name for c in table.columns}:
            found.add((table.id, ref.column))
    return found


def proposed_before(snapshot: KnowledgeSnapshot, term: str, ways: Sequence[_Refers]) -> bool:
    """Whether this conversation proposed a mapping for `term` already: a term of it whose
    answer replied to proposals (agreed to one or not), by its word or by a column the
    proposals map."""
    columns = columns_of(snapshot, (r for w in ways for r in w.refers))
    for t in snapshot.terms:
        if not t.source.startswith("conversation:") or t.assumption is None:
            continue
        if not (t.assumption.offered or t.assumption.agreed):
            continue
        if t.term.strip().casefold() == term.strip().casefold() or (
            columns & columns_of(snapshot, t.refers)
        ):
            return True
    return False


def asked_before(
    snapshot: KnowledgeSnapshot, term: str, kind: str, ways: Sequence[_Refers]
) -> bool:
    """Whether this conversation asked a later path's piece (path.Undefined) already: a
    mapping proposed (proposed_before), any other piece's word answered (a term of it)."""
    if kind == "mapping":
        return proposed_before(snapshot, term, ways)
    word = term.strip().casefold()
    return any(
        t.source.startswith("conversation:") and t.term.strip().casefold() == word
        for t in snapshot.terms
    )


def options_of(snapshot: KnowledgeSnapshot, term: str, ways: Sequence[_Way]) -> list[Option]:
    """The proposals a writer makes (path.Undefined of kind mapping), each an option: the
    mapping its label, the columns it maps (as the catalog holds them) its references; a
    reference to no column of the catalog dropped, the mapping kept."""
    found: list[Option] = []
    for way in ways[:MOST]:
        label = way.way.strip()
        if not label or label in {o.label for o in found}:
            continue
        refs = [TermRef(table=t, column=c) for t, c in sorted(columns_of(snapshot, way.refers))]
        found.append(Option(label=label, meaning=f"{term.strip()}: {label}", refers=refs))
    return found


# What a writer is told that asked back (or refused) a whole question for one figure the
# person was asked already and could not give: read again for the rest, that figure left
# out and named with what it needs.
_REST = (
    "'{word}'은(는) 이 대화에서 이미 물었지만 계산에 필요한 것(계산식, 또는 값마다의 수)을 "
    "받지 못했습니다. 같은 것을 다시 묻지 마세요. {propose}질문이 묻는 다른 수치가 있으면 "
    "그것을 답하고(answerable=true), '{word}'은(는) outputs에 column을 비워 적고 needs에 "
    "계산에 필요한 것을 적으세요. 질문이 '{word}'만 묻는다면 answerable=false로 두고 reason에 "
    "그 까닭을 적으세요."
)
# A person who left the choice back gave nothing, yet may confirm a concrete proposal: one
# not made yet in the conversation may be (within the ask budget, once).
_PROPOSE = (
    "그 계산이 컬럼의 값마다 읽을 수를 필요로 하고 이 대화에서 아직 제안하지 않았다면, "
    "{ask} 값마다 수를 빠짐없이 적은 구체적인 대응 2~3개를 제안해 한 번 되물을 수 있습니다. "
    "그렇지 않으면 "
)


def rest_asked(snapshot: KnowledgeSnapshot, word: str, ask: str) -> str:
    """What the writer is told to answer the rest of a question whose `word` it asked again:
    a mapping not proposed yet may be proposed once (`ask`: how its path asks it)."""
    propose = "" if proposed_before(snapshot, word, []) else _PROPOSE.format(ask=ask)
    return _REST.format(word=word, propose=propose)


def asked_again(
    snapshot: KnowledgeSnapshot,
    written: QuerySpec,
    spec: QuerySpec,
    answered: Sequence[Mapping[str, str]] | None = None,
) -> str | None:
    """The word of a reading that asks back what this conversation asked already and could
    not get: how a figure is computed, asked once (computed_terms.as_asked made `spec` a
    refusal of it; of the words it asks together, the one whose formula is unsaid), or a
    number for each value, proposed once. None otherwise."""
    asking = written.clarify
    if written.answerable or asking is None or not asking.term.strip():
        return None
    if spec.clarify is None and (word := formula_unsaid(asking, answered)):
        return word
    if proposes(asking) and proposed_before(snapshot, asking.term, asking.options):
        return asking.term.strip()
    return None


@dataclass(frozen=True)
class _Asked:
    """One thing this conversation asked for what a figure needs, by its words; `declined`:
    a mapping proposed and none taken, an answer known not to give it."""

    words: tuple[str, ...]
    declined: bool = False

    def named_by(self, text: str) -> bool:
        """Whether one of its words is written whole in `text`."""
        from core.query.document_statements import said as _said

        return any(_said(w, [text]) for w in self.words)


def _asked_for(snapshot: KnowledgeSnapshot, formulas: Iterable[str]) -> list[_Asked]:
    """What this conversation asked for what a figure needs: each word asked how it is
    computed (`formulas`, whatever the reply said), and each term of the conversation (its
    word and synonyms) whose mapping was proposed and none taken, or whose word was asked
    so."""
    from core.query.document_statements import folded as _folded

    asked = [_Asked((w,)) for w in formulas if w.strip()]
    folded = {_folded(w).strip() for a in asked for w in a.words}
    for t in snapshot.terms:
        if not t.source.startswith("conversation:"):
            continue
        proposal = t.assumption
        declined = proposal is not None and bool(proposal.offered) and not proposal.agreed
        words = tuple(w for w in (t.term, *t.synonyms) if w.strip())
        if declined or any(_folded(w).strip() in folded for w in words):
            asked.append(_Asked(words, declined))
    return asked


def left_unasked(
    snapshot: KnowledgeSnapshot, outputs: Sequence[AskedOutput], formulas: Iterable[str]
) -> list[AskedOutput]:
    """Each figure left out (asked_outputs.left_out) that this conversation never asked for
    what it needs: no word asked (_asked_for; `formulas`, the words asked how they are
    computed) is written whole in the words it is asked by, and none whose answer did not
    give it in its `needs`. Not given: a mapping proposed and none taken, or a word this
    answer leaves out too, written in the words a figure it leaves out is asked by. A word
    answered that the answer does not leave out is in hand: what the figure is computed
    from, never what it lacks. Left out so, it is asked back, never answered as a part
    (2026-12-05)."""
    asked = _asked_for(snapshot, formulas)
    kept_out = left_out(outputs)
    ungiven = [a for a in asked if a.declined or any(a.named_by(o.asked) for o in kept_out)]
    return [
        o
        for o in kept_out
        if not any(a.named_by(o.asked) for a in asked)
        and not any(a.named_by(o.needs) for a in ungiven)
    ]


# How a writer asks a figure's formula or criterion back: the spec's clarify, the SQL's
# undefined.
SPEC_ASK_UNASKED = "clarify kind term, reads_as computed or condition"
ASK_UNASKED = "undefined kind meaning"
# How what is sent back begins (a writer's loop tells its own send-back by it).
UNASKED_SAID = "A figure the question asks was left out before anyone was asked for it:"
_UNASKED = (
    "'{figure}' needs {needs}; it was never asked in this conversation: ask it back ({ask}; "
    "ask every missing definition together if several), do not leave it out."
)


def unasked_repair(unasked: Sequence[AskedOutput], ask: str) -> str:
    """What the writer is told of each figure it left out that no one was asked for."""
    lines = (
        _UNASKED.format(figure=o.asked.strip(), needs=o.needs.strip(), ask=ask) for o in unasked
    )
    return "\n".join([UNASKED_SAID, *lines])


def unasked_clarification(unasked: AskedOutput) -> Clarification:
    """The question back of a figure left out again that no one was asked for: how it is
    computed (computed_terms), in its own words."""
    word = unasked.asked.strip()
    return Clarification(
        kind="term",
        term=word,
        question=asked("formula", options="", word=word),
        reads_as="computed",
    )


def unasked_undefined(unasked: AskedOutput) -> Undefined:
    """What a path that writes its own query could not answer for want of, of a figure it
    left out again that no one was asked for: asked how it is computed when no path
    answers (answer._asked_undefined)."""
    word = unasked.asked.strip()
    return Undefined(
        term=word, question=asked("formula", options="", word=word), reads_as="computed"
    )
