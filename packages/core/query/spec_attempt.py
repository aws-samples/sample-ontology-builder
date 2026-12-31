"""Explicit control state and typed preparation stages for one spec reading.

The frozen state is replaced at retry boundaries. It owns no client, mutable result,
or hidden policy: the response accumulator and effects remain in the orchestrator.
Existing spec/knowledge objects are passed through, not copied into a second model.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, replace
from datetime import date
from typing import TYPE_CHECKING, Any

from core.analysis.athena import QueryResult
from core.knowledge.identifiers import canonical_tables
from core.knowledge.model import KnowledgeSnapshot
from core.query import open_classes, period_coverage, value_gaps, withheld_defaults
from core.query.age_reference import age_reference
from core.query.chosen_relationship import as_chosen
from core.query.default_filter import (
    counted_without,
    left_behind_notes,
    lifted_notes,
    uncovered_reads,
    with_default_filters,
)
from core.query.engines import Authored, SpecEngine, SpecRequest
from core.query.execution_trace import span
from core.query.held import HeldDefinition, definition_of, held_in, word_key
from core.query.intent import InvalidSpec, SpecFailure
from core.query.join_choice import placed_as_chosen
from core.query.matched_values import (
    RunSpec,
    chosen_values,
    fragment_values,
    match_check,
    sent_back,
)
from core.query.membership_intent import requested_time
from core.query.notes import Note, note
from core.query.own_limits import own_limits
from core.query.own_limits import repair as own_repair
from core.query.path import Fallthrough
from core.query.plan.binding import Misbound, misbound
from core.query.plan.errors import Unsupported
from core.query.plan.held import (
    HandWritten,
    HeldRefused,
    Placed,
    applied_over,
    hand_written,
    named_by_word,
    one_pairing,
    placed,
    referenced,
    tagged,
    unplaced,
)
from core.query.plan_only import all_kept, left_out_alone, relationship, to_its_table
from core.query.previous_answer import previous_answer
from core.query.relative_days import as_written, resolved, said_once
from core.query.scope_choice import every_reading, picked, picked_all_notes, scope_choice
from core.query.service_choice import person_words
from core.query.settle import SenseReading, by_sense, settle
from core.query.spec import Clarification, Condition, ConditionTree, QuerySpec
from core.query.spec_edit import SpecEdit
from core.query.stated_scopes import read_as
from core.query.stated_sum import stated_sum
from core.query.told_parts import in_hand
from core.query.via_repair import ViaRepair

if TYPE_CHECKING:
    from core.query.answer import Answer, Refusal
    from core.query.defined_concepts import Refused
    from core.query.restated_rows import RowsTold
    from core.query.route_rules import HeldToTwo

type Outcome = tuple[Answer, Fallthrough | None]

# Why a reading sent back before it compiled was: for what it holds of the question or of
# what the person told (a condition dropped, a number told held nowhere, a value no one
# gave, another service's table, a question back the scope or a value settles), never for
# a compiler's refusal it never had (answer._spec_path; its cause, AttemptState.sent).
SENT_BACK = "sent_back"
# A definition of this conversation the writer twice wrote otherwise, or named by no id: its
# own failure to write it, none of the question's. A later path writes its own query, told the
# person's words (answer._by_spec).
UNWRITTEN = ("held.unapplied", "held.unknown")
# Said beside what is wrong with a reading a relationship is chosen in: what may be written
# again of it, and what not.
ROLES_KEPT = (
    " 고른 관계(via)와 세는 대상은 그대로 두고 지적된 부분만 고치세요. via를 적지 않아 다른 "
    "관계로 읽힌 컬럼이 문제라면 그 컬럼의 via만 적으면 됩니다."
)


@dataclass(frozen=True)
class AttemptState:
    snapshot: KnowledgeSnapshot
    failed: SpecFailure | None = None
    # Keep the model's reading before dates/defaults are resolved, for its correction.
    written: QuerySpec | None = None
    # The reading as its writer called it (Authored), before the code reads anything into it: what
    # it is shown when it is sent back, and what its edit of that is laid over (query/amended.py).
    call: QuerySpec | None = None
    edit: SpecEdit | None = None
    last_refusal: Refusal | None = None
    last_said: str = ""
    why: str = ""
    doubted: Outcome | None = None
    previous_sql: str = ""
    semantic_run: bool = False
    mismatched: Refusal | None = None
    readings: int = 2
    values_read: bool = False
    roles_locked: bool = False
    via_repair: ViaRepair | None = None
    via_refused: Outcome | None = None
    # What a reading sent back before it compiled (SENT_BACK) was sent back for: the code
    # of its first cause, its fall-through's should no reading after it answer.
    sent: str = ""
    # The reading read again to mend one part of it (mend, or `via_repair` its one
    # reference), and the relationships it selects (plan_only.relationship) when its roles
    # are locked: the reading after it runs only if it keeps them (answer._spec_path).
    mended: int | None = None
    kept: str | None = None
    # What the writer was told of the rows of definitions, for what it said beside them
    # (query/restated_rows.py): said so again, it is as it is written. None: nothing said of
    # rows was sent back yet, which is done once.
    rows_told: RowsTold | None = None
    # The conditions the writer was told no row meets as of one thing, each time it was
    # (route_rules.held_to_two): said so again, they are of two.
    of_two: tuple[HeldToTwo, ...] = ()
    # The spec it wrote without what it was told of either, which the reading right after may
    # leave out, and the relationships it said it by.
    may_leave: QuerySpec | None = None
    # The tables it was told it names no relationship to for some of their columns
    # (query/paths_apart.py): the reading right after says which it means.
    unsaid: frozenset[str] = frozenset()

    def can_read(self, attempt: int) -> bool:
        """Whether a turn is left for this reading. After one whose roles are locked, or whose
        one reference is repaired, only to mend a part of it (mend, `via_repair`), its
        relationships kept: one that failed to run is not written again, only it may run."""
        to_mend = self.roles_locked or self.via_repair is not None
        return attempt < self.readings and (not to_mend or self.mended == attempt - 1)

    def mend(
        self,
        attempt: int,
        spec: QuerySpec,
        diagnostic: str,
        why: str,
        code: str = "",
        rows_told: RowsTold | None = None,
        may_leave: QuerySpec | None = None,
        unsaid: Iterable[str] = (),
    ) -> AttemptState:
        """This reading read once more to mend one part of it (`why`, told `diagnostic`):
        a number told, a condition, a value, the days, an output's label, what the compiler
        refused it or its answer is doubted for, never its relationships. Of one whose roles
        are locked, those it selects are kept, but for what it is told it may leave out
        (`rows_told`, or what `may_leave` is without) and what it is told to name (`unsaid`)."""
        kept = self.kept
        if kept is None and self.roles_locked and self.written is not None:
            kept = relationship(self.written, self.snapshot)
        return replace(
            self,
            failed=(spec, diagnostic),
            why=why,
            sent=code,
            mended=attempt,
            kept=kept,
            rows_told=rows_told or self.rows_told,
            may_leave=rows_told.without if rows_told is not None else may_leave,
            unsaid=frozenset(unsaid),
        )

    def unread(self, attempt: int, retry: InvalidSpec) -> AttemptState:
        """This reading, not in shape (`retry`: what it wrote, and which fields are not), read
        once more: one reading more for it, and where it was to mend the one before it, the next
        is, the relationships kept."""
        return replace(
            self,
            failed=(None, retry),
            why="unreadable",
            readings=self.readings + 1,
            mended=attempt,
        )

    def keeps(self, again: QuerySpec) -> bool:
        """Whether a reading read again to mend one part of the one before it selects the
        relationships that one did (`kept`), or, told what it may leave out, those left."""
        assert self.kept is not None
        now = relationship(again, self.snapshot)
        if self.may_leave is None:
            return all_kept(now, self.kept, self.unsaid)
        least = relationship(self.may_leave, self.snapshot)
        return left_out_alone(now, self.kept, least, self.unsaid)

    def same_roles(self, again: QuerySpec) -> bool:
        """Whether a reading taken in place of this one selects the relationships it does, where
        its roles are locked: only one that does may run."""
        if not self.roles_locked or self.written is None:
            return True
        mine = relationship(self.written, self.snapshot)
        return all_kept(relationship(again, self.snapshot), mine)

    def correction(self) -> SpecFailure | None:
        """What is sent back: the reading as its writer called it, and why. What the code has made
        of it since is no call of the writer's: its period as days, a question with a figure of it
        left out, an inner question by itself. Shown that inner one as its own call, a writer told
        to say what changes would have had the outer one's figures put beside the inner one's."""
        if self.failed is None or self.failed[0] is None:
            return self.failed
        if self.call is not None:
            return self.call, self.failed[1]
        if self.written is not None:
            return as_written(self.failed[0], self.written), self.failed[1]
        return self.failed

    def retry_values(self, attempt: int, spec: QuerySpec, diagnostic: str) -> AttemptState:
        """One matched-value reading may extend a retry spent on another correction."""
        return replace(
            self,
            failed=(spec, diagnostic),
            why="matched_values",
            values_read=True,
            readings=max(self.readings, attempt + 2),
        )


@dataclass(frozen=True)
class RetryReading:
    state: AttemptState


@dataclass(frozen=True)
class FinishedReading:
    outcome: Outcome


@dataclass(frozen=True)
class StoppedReading:
    state: AttemptState


type Control = RetryReading | FinishedReading | StoppedReading | None


def author_reading(
    engine: SpecEngine,
    state: AttemptState,
    question: str,
    hinted: KnowledgeSnapshot,
    today: date,
    history: list[dict[str, str]] | None,
    answered: list[dict[str, str]] | None,
    chosen: Sequence[str],
) -> Authored:
    sent = state.correction()
    with span("intent", correction=bool(sent)):
        authored = engine.author(
            SpecRequest(question, hinted, today, history, answered, sent, tuple(chosen), state.edit)
        )
    # What the question says of whole kinds (every customer, a service left out) is the
    # intent's reading, for every path answering it (query/stated_scopes.py).
    read_as(authored.spec)
    spec = requested_time(
        question, authored.spec, membership_writer=engine.name == "llm_membership"
    )
    spec = stated_sum(hinted, spec, person_words() or question)
    return replace(authored, spec=to_its_table(spec, hinted))


@dataclass(frozen=True)
class HeldReading:
    """The spec with the conversation's held definitions placed (plan/held.py), the notes
    saying each, and what is sent back with the reading's other repairs (an id no
    definition holds, one written with another number's fields, a definition written by
    hand otherwise; `correction`) or refused (a
    definition gone, written otherwise again, or one past its sizes; `refused`); the numbers
    of a definition held in parts written elsewhere than they apply (plan/binding.py);
    `unplanned`, a definition no figure of this spec computes as its document or its owner
    says (query/document_pairs.py): no rewriting of it does, a later path may; `asking`, the
    limit of a class its document gives none, which this spec needs (query/open_classes.py)."""

    spec: QuerySpec
    notes: tuple[Note, ...] = ()
    correction: str | None = None
    refused: tuple[str, dict[str, Any]] | None = None
    unplanned: Unsupported | None = None
    asking: Clarification | None = None
    misbound: tuple[Misbound, ...] = ()
    # The terms said beside a definition and left out as its own (query/restated_rows.py), by
    # the names the spec wrote: used, as a term of the spec's is. And the whole question's
    # conditions so left out, the spec's as a follow-up's edit is compared (spec_edit).
    restated: tuple[str, ...] = ()
    conditions: tuple[Condition | ConditionTree, ...] = ()
    # What `correction` tells of rows (AttemptState.rows_told).
    rows_told: RowsTold | None = None
    # The definitions `correction` asks of: whether what is written is one of them or another
    # limit, the person's own (own_limits). What its writer writes then stands.
    asked: tuple[str, ...] = ()


def read_held(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str,
    *,
    may_send_back: bool,
    may_tell_rows: bool = False,
    replayed: bool = False,
    rows_told: RowsTold | None = None,
    edits: QuerySpec | None = None,
) -> HeldReading:
    """`spec` as the model wrote it, its held definitions placed right after: a reference
    expanded and tagged, a figure or a condition written by hand as a definition is that
    definition, one written otherwise sent back once (`may_send_back`), then applied over
    when it is one definition in one place, else refused, but for one that may be another
    figure or condition than the definition's (plan/held.Unequal.more), or that is by a limit of
    the person's own (query/own_limits.py), which is its writer's.
    So is a metric taken for a
    word that is defined otherwise (query/metrics_told.py). A replayed spec is not compared
    (it is no new writing): placed as it was stored. With nothing held and nothing
    referred to, `spec` as it is. What is said of the rows of a document's calculation is read
    before it is placed (query/restated_rows.py): what cannot be is sent back once too, on
    whichever reading says it first (`may_tell_rows`), and read by what the writer was told
    then (`rows_told`). A replayed spec was settled when it was kept. What a definition reads by
    no relationship of its own is read by the one a person picked for it, in the spec replayed or
    in the answer this one edits (`edits`)."""
    from core.query import metrics_told
    from core.query.restated_rows import RowsRead, rows_read

    held = held_in(snapshot)
    if not held and not tagged(spec) and not unplaced(spec):
        return HeldReading(spec)
    spec = named_by_word(canonical_tables(spec, snapshot.table_aliases), held)
    earlier = previous_answer()
    before = earlier.spec if earlier is not None else None
    # A value the question itself gives a number, as this spec or the answer before wrote it.
    held = value_gaps.with_said(held, [spec, before], snapshot)
    needed = open_classes.needs(snapshot, spec, held, question)
    if isinstance(needed, Unsupported):
        return HeldReading(spec, unplanned=needed)
    if needed is not None:
        return HeldReading(spec, asking=needed)
    repairs: list[str] = []
    hand = HandWritten(spec)
    said = _said(snapshot, held, question)
    if not replayed:
        read_by, carried = _read_by(snapshot, spec, held, said, before)
        hand = hand_written(
            spec,
            held,
            question,
            before=before,
            told=[(t.term, t.words) for t in in_hand(snapshot, documents=False)],
            read_by=read_by,
            carried=carried,
        )
    spec = hand.spec
    notes: list[Note] = open_classes.told_notes(spec, held)
    # A word counted by a limit of the person's own is never the definition's put over what they
    # said: it is said, and its writer is asked of it with what else it wrote by hand (of one
    # that may be another figure, below).
    own = own_limits(snapshot, question, spec, {i: d for i, d in held.items() if i in said})
    maybe = {u.definition for u in hand.unequal if u.more}
    changed = {i: d for i, d in own.items() if i not in maybe and may_send_back and hand.unequal}
    if changed:
        repairs.append(own_repair(changed))
    hand = replace(
        hand, unequal=tuple(u for u in hand.unequal if u.more or u.definition not in own)
    )
    otherwise = [d.term for d in own.values()]
    # Written again where it may be another than the definition's, it is.
    unequal = [u for u in hand.unequal if may_send_back or not u.more]
    asked = (*changed, *(u.definition for u in unequal if u.more))
    if unequal:
        if may_send_back:
            repairs.append(hand.repair(held))
        elif one_pairing(unequal):
            spec = applied_over(spec, unequal)
            notes.append(note("held.applied_over", term=unequal[0].term))
        else:
            return HeldReading(spec, refused=("held.unapplied", {"term": unequal[0].term}))
    elif hand.unequal:
        # A figure of the word the question says, by another calculation than the word's: so
        # said, where the answer shows none by it.
        shown = referenced(spec)
        others = [u for u in hand.unequal if u.definition in said and u.definition not in shown]
        otherwise += [u.term for u in others if held[u.definition].kind == "figure"]
    notes += [note("held.otherwise", term=term) for term in dict.fromkeys(otherwise)]
    if may_send_back and (left := value_gaps.unsaid(spec, held, snapshot)):
        repairs.append(left)
    taken = [] if replayed else metrics_told.taken_otherwise(snapshot, spec, held, question)
    if taken and may_send_back:
        repairs.append(metrics_told.repair(taken))
    elif taken:
        over = metrics_told.applied_over(spec, taken)
        if over is None:
            return HeldReading(spec, refused=("held.unapplied", {"term": taken[0].held.term}))
        spec = over
        notes.append(note("held.applied_over", term=taken[0].held.term))
    try:
        if snapshot._document_definitions:
            from core.query.document_pairs import paired_request

            spec, held = paired_request(snapshot, spec, held)
        beside = RowsRead(spec)

        def rows(written: QuerySpec) -> QuerySpec:
            nonlocal beside
            settled = held if replayed else rows_told.definitions if rows_told else ()
            beside = rows_read(snapshot, written, held, question, settled)
            return beside.spec

        found = placed(spec, held, rows, snapshot=snapshot)
        if (chosen := spec if replayed else edits) is not None:
            found = replace(found, spec=placed_as_chosen(snapshot, chosen, found.spec))
        found = replace(found, spec=as_chosen(snapshot, found.spec))
    except HeldRefused as refused:
        return HeldReading(spec, refused=(refused.code, refused.params))
    except Unsupported as error:
        return HeldReading(spec, unplanned=error)
    not_placed = found.sent_back()
    if not_placed or found.altered or found.undated or beside.unsettled:
        if not may_send_back:
            if not_placed:
                return HeldReading(spec, refused=("held.unknown", {"definition": not_placed[0]}))
            if beside.unsettled and not may_tell_rows:
                return HeldReading(spec, refused=beside.refused())
            if found.undated:
                return HeldReading(spec, refused=_undated(held[found.undated[0]]))
            if found.altered:
                # A document's number computed another way than it says: no figure of a spec,
                # which refers to it or does not. A later path writes its own query, told its
                # words.
                other = found.altered[0]
                field = f"{other.at}.{other.fields[0]}"
                return HeldReading(spec, unplanned=Unsupported("plan.unplanned", field=field))
        repairs += [told for told in (found.repair(held), beside.repair()) if told]
        if beside.unsettled:
            found = Placed(spec)  # as it was written, to be written again
    return HeldReading(
        found.spec,
        (*notes, *found.notes, *beside.notes),
        "\n".join(repairs) or None,
        misbound=tuple(_of_this_question(snapshot, spec, misbound(found.spec, held.values()))),
        restated=beside.restated,
        conditions=beside.conditions,
        rows_told=beside.told,
        asked=asked,
    )


def _said(
    snapshot: KnowledgeSnapshot, held: Mapping[str, HeldDefinition], question: str
) -> set[str]:
    """The definitions whose word the question says: a document's in any of the project's
    languages."""
    from core.query.definition_choice import definition_said_at, said_in_replies
    from core.query.document_held import document_id

    named = {document_id(d.document_id, d.word) for d in said_in_replies(snapshot, [question])}
    return {
        i
        for i, d in held.items()
        if i in named or definition_said_at(snapshot, d.term, question) is not None
    }


def _read_by(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    held: Mapping[str, HeldDefinition],
    said: Set[str],
    before: QuerySpec | None,
) -> tuple[set[str], set[str]]:
    """The definitions a question is read by, so that what is written by hand is held to them:
    those told in reply to what it asked back, those its writer refers to or says it used, and
    the conditions it says (`said`), none its writer sets aside (`excluded_terms`). One told for
    another question (a margin of 30%) is no word of this one (the sales at a 10% discount), nor
    is a document's that only a reply names, it may be to set it aside ("not the free rate but
    the used rate").

    Then those that may be what is written: the figures it says that its writer does not say it
    used ("not the margin, the revenue at a discount"), and those the answer before was computed
    with. A follow-up that keeps one refers to it, and one that computes another figure in its
    place writes that."""
    recorded = [t.term for t in in_hand(snapshot, documents=False, earlier=False)]
    recorded += [*spec.used_terms, *(a.term for a in spec.assumed_terms)]
    recorded += [w for r in spec.restricting for w in (r.words, *r.by)]
    recorded += [m.label for m in spec.measures if m.label]
    aside = [*spec.excluded_terms, *(t for m in spec.measures for t in m.excluded_terms)]
    used, left_out = {word_key(w) for w in recorded}, {word_key(w) for w in aside}
    read_by = {definition_of(i) for i in referenced(spec)}
    read_by |= {i for i, d in held.items() if word_key(d.term) in used}
    read_by |= {i for i in said if held[i].kind != "figure"}
    carried = {definition_of(i) for i in referenced(before)} if before is not None else set()
    set_aside = {i for i, d in held.items() if word_key(d.term) in left_out}
    return read_by - set_aside, (carried | said) - read_by - set_aside


def _of_this_question(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, found: list[Misbound]
) -> list[Misbound]:
    """Those of `found` of a definition this question is read by: one its answer to what was
    asked back gave, or one its writer says it used. A number of one given in a turn before,
    and used by nothing here, is no number of this question (BIRD-Interact r1t virtual_10: one
    group of fans was defined, the next question asked of another)."""
    if not found:
        return found
    told = (t.term for t in in_hand(snapshot, documents=False, earlier=False))
    read_by = {word_key(w) for w in (*told, *spec.used_terms)}
    return [m for m in found if word_key(m.term) in read_by]


# Of a definition told anew of each: which one the question means.
_ANEW = {"day": "held.anew_day", "week": "held.anew_week", "month": "held.anew_month"}


def _undated(d: HeldDefinition) -> tuple[str, dict[str, Any]]:
    """Why nothing is counted by a definition decided by the rows of each thing where which days
    those rows are of is left to say (Placed.undated): of a question of a period, the period's or
    all of them; of one told anew each day, week or month, which. Said of the word, as the person
    knows it: the table those rows stand in is a name they were never told."""
    return "held.rows_undated" if d.anew is None else _ANEW[d.anew], {"term": d.term}


@dataclass(frozen=True)
class PeriodReading:
    spec: QuerySpec
    notes: tuple[Note, ...]


def read_period(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    today: date,
    question: str,
    chosen: Sequence[str],
    edits: bool = False,
    *,
    asks: bool = False,
) -> PeriodReading:
    spec, notes = resolved(snapshot, spec, today, question, chosen, edits=edits, asks=asks)
    return PeriodReading(said_once(spec), tuple(notes))


@dataclass(frozen=True)
class MeaningReading:
    reading: SenseReading
    notes: tuple[Note, ...]
    # A defined concept the data cannot decide, or whose complement the spec cannot say
    # (query/defined_concepts.Refused): the question is refused, no later path asked.
    refused: Refused | None = None
    # A distance a defined concept left unstated (query/defined_near): asked of the person.
    asking: Clarification | None = None


def read_meaning(
    snapshot: KnowledgeSnapshot,
    period: PeriodReading,
    today: date,
    question: str,
    answered: Sequence[Mapping[str, str]] = (),
    restated: Sequence[str] = (),
) -> MeaningReading:
    """The spec's words read by the knowledge. `restated`: the terms it listed that a
    document's calculation it refers to has already (HeldReading.restated)."""
    from core.query.defined_concepts import with_definitions

    # The concepts people defined, counted as defined: its days resolved, before the reading.
    defined = with_definitions(snapshot, period.spec, question, today, answered, restated)
    if defined.refused is not None or defined.asking is not None:
        return MeaningReading(
            SenseReading(defined.spec),
            (*period.notes, *defined.notes),
            defined.refused,
            defined.asking,
        )
    spec, aged = age_reference(snapshot, defined.spec, question, today)
    spec = settle(snapshot, spec)
    reading = by_sense(snapshot, spec) if spec.answerable else SenseReading(spec)
    dated = period_coverage.said(snapshot, spec, question, reading.apart)
    return MeaningReading(reading, (*period.notes, *defined.notes, *aged, *dated))


@dataclass(frozen=True)
class ValueReading:
    spec: QuerySpec
    notes: tuple[Note, ...]
    correction: str | None = None


def read_values(
    spec: QuerySpec,
    chosen: Sequence[str],
    rows: RunSpec,
    *,
    values_read: bool,
) -> ValueReading:
    spec, picked_notes = chosen_values(spec, chosen)
    several: list[tuple[str, list[str]]] = []
    spec, fragment_notes = fragment_values(spec, rows, several if not values_read else None)
    if several:
        return ValueReading(spec, (), sent_back(several) or "")
    return ValueReading(spec, (*picked_notes, *fragment_notes))


@dataclass(frozen=True)
class ScopeReading:
    original: QuerySpec
    spec: QuerySpec
    notes: tuple[Note, ...] = ()
    asking: Clarification | None = None


def read_scope(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str,
    rows: RunSpec,
    service_notes: Sequence[Note],
    on_spec: Callable[[QuerySpec], None],
    edits: QuerySpec | None = None,
) -> ScopeReading:
    """A spec read within the asker's scope (default_filter); `edits`, the spec of the answer
    before it that the question edits, whose scope it keeps, and what was chosen for it."""
    original = spec
    edits = withheld_defaults.as_seen(snapshot, edits) if edits is not None else None
    widened = counted_without(snapshot, edits) if edits is not None else frozenset[str]()
    spec = with_default_filters(snapshot, spec, question, widened)
    if edits is not None:
        spec = placed_as_chosen(snapshot, edits, spec)
    spec = as_chosen(snapshot, spec)
    # Those the person may not read, on the spec as they asked it: held by the code alone, in
    # each figure counted here too.
    held, unapplied = withheld_defaults.as_decided(snapshot, original, spec, question, edits)
    on_spec(held)
    every: list[Note] = []
    if picked(snapshot, spec) == "all":
        every = picked_all_notes(snapshot, spec)
        spec = every_reading(snapshot, spec, original, question, widened)
        on_spec(withheld_defaults.beside(spec, held))
    elif (
        asking := scope_choice(
            snapshot,
            spec,
            original,
            [question, person_words() or ""],
            lambda read: rows(withheld_defaults.beside(read, held)),
            question,
        )
    ) is not None:
        return ScopeReading(original, spec, asking=asking)
    if not every and (missing := uncovered_reads(snapshot, spec, question, widened)):
        # The asker's scope not known on a table read: asked before counting, never the
        # table's every row instead.
        from core.query.scope_choice import uncovered_choice

        return ScopeReading(original, spec, asking=uncovered_choice(snapshot, missing))
    spec = withheld_defaults.beside(spec, held)
    notes = (
        *service_notes,
        *lifted_notes(snapshot, original, question, widened),
        *(left_behind_notes(snapshot, edits, spec, question) if edits is not None else ()),
        *unapplied,
        *every,
    )
    return ScopeReading(original, spec, notes)


def execute_query(
    snapshot: KnowledgeSnapshot,
    table: str,
    sql: str,
    checked_sql: str,
    run_sql: Callable[..., QueryResult],
) -> QueryResult:
    from core.query.data_availability import ensure_sql_available
    from core.query.row_policy import certified_sql

    ensure_sql_available(snapshot, sql, snapshot.table(table).source_id)
    checked = [checked_sql] if checked_sql else []
    return run_sql(table, certified_sql(snapshot, sql, table), *checked)


def own_rows(
    rows: QueryResult,
    transform: Callable[[list[list[Any]]], tuple[list[list[Any]], list[Note]]],
    carried: int,
) -> tuple[QueryResult, list[Note]]:
    own, notes = transform(rows.rows)
    typed = len(rows.types) - carried
    return replace(rows, rows=own, types=rows.types[:typed] if typed > 0 else ()), notes


@dataclass(frozen=True)
class MatchedReading:
    notes: tuple[Note, ...]
    asking: Clarification | None = None
    correction: str | None = None


def read_matches(spec: QuerySpec, rows: RunSpec, *, values_read: bool) -> MatchedReading:
    seen: list[tuple[str, list[str]]] = []
    notes, asking = match_check(spec, rows, seen, ask=values_read)
    correction = sent_back(seen) if asking is None and not values_read else None
    return MatchedReading(tuple(notes), asking, correction if correction else None)
