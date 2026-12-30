"""What a question's conversation holds for it: the turns before it, said
as the model reads them, the members of a family the person already chose, and the
definitions they picked of a word a document defines otherwise than the data.
"""

import logging
from collections.abc import Sequence

from application.questions.question_store import Question
from core.knowledge.edit import Change, EditError, TermAdd, apply_changes
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.knowledge.semantics import _norm
from core.query.alike_tables import EACH
from core.query.explored import rested_on
from core.query.follow_up import continues_unanswered, dismisses
from core.query.offered_options import named
from core.query.previous_answer import PreviousAnswer, UnansweredRequest
from core.query.question_limit import QUESTION_CHARACTERS
from core.query.relative_days import YEAR_PICKED, picked_days, picked_year
from core.query.spec import Clarification, Option, QuerySpec
from core.query.terms import option_taken, term_from_option

log = logging.getLogger(__name__)


def history_of(turns: list[Question], question: Question) -> list[dict[str, str]]:
    """The conversation's turns before `question` it is read in the light of, the last
    four answered, clarified or chatted: a turn that says nothing is left out, since the
    model refuses a request holding an empty text block."""
    internal = {part for q in turns if q.status == "chat" and q.parts for part in q.parts}
    return [
        turn
        for q in turns
        if q.asked_at < question.asked_at
        and q.status in {"answered", "clarified", "chat"}
        and not q.agent_turn_id
        and q.id not in internal
        for turn in [{"question": q.question, "summary": _summary(q)}]
        if turn["summary"].strip() and turn["question"].strip()
    ][-4:]


def entity_replies(
    turns: list[Question], question: Question, chain: list[tuple[Question, Question]]
) -> list[str]:
    """Free-text answers from this person's current chain with both turns still visible."""
    if question.parent_id or question.agent_turn_id:
        return []
    available = {turn.id for turn in turns if not turn.withheld}
    return [
        answer.text
        for holder, original in chain
        if (answer := holder.term_answer) is not None
        and answer.text
        and answer.option is None
        and holder.id in available
        and original.id in available
        and holder.asked_by == original.asked_by == question.asked_by
        and holder.project_id == original.project_id == question.project_id
        and holder.conversation_id == original.conversation_id == question.conversation_id
        and not holder.parent_id
        and not holder.agent_turn_id
        and not original.parent_id
        and not original.agent_turn_id
    ]


def _previous_display_words(
    turns: list[Question], answered: list[Question], question: Question, *, immediate: bool = False
) -> tuple[str, ...]:
    """Visible words of the answer being extended, including its own clarification replies."""
    from core.query.requested_entity import adding_outputs

    if not immediate and not adding_outputs(question.question):
        return ()
    visible = {
        t.id: t
        for t in turns
        if not t.withheld
        and t.asked_by == question.asked_by
        and t.project_id == question.project_id
        and t.conversation_id == question.conversation_id
        and not t.agent_turn_id
        and not t.parent_id
    }
    exchanges = []
    for last in sorted(answered, key=lambda t: t.asked_at, reverse=True):
        if last.id not in visible:
            continue
        chain = []
        current = last
        while current.term_answer and (asked := visible.get(current.term_answer.question_id)):
            if asked.asked_at >= current.asked_at:
                break
            chain.append((current, asked))
            current = asked
        exchanges.append([last.question, *entity_replies(turns, last, list(reversed(chain)))])
        if immediate or not adding_outputs(last.question):
            break
    return tuple(word for exchange in reversed(exchanges) for word in exchange)


def unanswered_before(
    turns: list[Question],
    question: Question,
    chain: list[tuple[Question, Question]],
    *,
    after: PreviousAnswer | None = None,
) -> UnansweredRequest | None:
    """The visible request right before this question where it got no answer. After an answer
    shown (`after`) it is given whatever the question says, but that it takes it back: that answer
    is, and which of the two the question goes on from is its reader's to say. A follow-up of a
    refused one, given the answer before it alone, was counted without the condition the refused
    one had added (2026-12-28). With no answer shown, only to a question that refers to it."""
    words = question.question
    goes_on = not dismisses(words) if after is not None else continues_unanswered(words)
    if question.parent_id or question.agent_turn_id or not goes_on:
        return None
    first = chain[0][1] if chain else question
    if first.term_answer is not None:
        return None
    internal = {part for q in turns if q.status == "chat" for part in q.parts}
    own = {
        turn.id: turn
        for turn in turns
        if turn.asked_at < first.asked_at
        and turn.asked_by == question.asked_by
        and turn.conversation_id == question.conversation_id
        and turn.project_id == question.project_id
        and not turn.parent_id
        and not turn.agent_turn_id
        and turn.id not in internal
    }
    last = max(own.values(), key=lambda t: t.asked_at, default=None)
    if last is None or last.status not in {"not_answerable", "failed"}:
        return None
    current = last
    exchanges: list[tuple[str, str]] = []
    size = len(current.question)
    # A redacted link may have lost a correction. Never send a partial dialogue.
    while (
        not current.withheld
        and not current.projection_scope
        and not current.cancel_requested
        and size <= QUESTION_CHARACTERS
    ):
        reply = current.term_answer
        if reply is None:
            return UnansweredRequest(last.question, tuple(reversed(exchanges)))
        asked = own.get(reply.question_id)
        if (
            asked is None
            or asked.asked_at >= current.asked_at
            or asked.question != current.question
            or asked.status != "clarified"
            or asked.answer is None
            or asked.answer.clarification is None
        ):
            return None
        if reply.text and reply.option is None:
            said = reply.text
        elif reply.option is not None and 0 <= reply.option < len(
            asked.answer.clarification.options
        ):
            said = asked.answer.clarification.options[reply.option].label
        else:
            return None
        prompt = asked.answer.clarification.question
        exchanges.append((prompt, said))
        size += len(prompt) + len(said)
        current = asked
    return None


def previous_of(turns: list[Question], question: Question) -> PreviousAnswer | None:
    """The answer `question` is read on (core.query.previous_answer): the last of its
    asker's turns before it answered with SQL, a turn of their own (no agent's, no part
    of a split: a sibling part is no answer the person built on). None: no such turn.
    `turns` as the person may see them now (answer_scope.within_scope)."""
    answered = [
        q
        for q in turns
        if q.asked_at < question.asked_at
        and q.id != question.id
        and q.asked_by == question.asked_by
        and q.status == "answered"
        and not q.withheld
        and not q.agent_turn_id
        and not q.parent_id
        and q.answer is not None
        and q.answer.status == "answered"
        and q.answer.sql.strip()
    ]
    if not answered:
        return None
    last = max(answered, key=lambda q: q.asked_at)
    found = last.answer
    assert found is not None
    named_dimensions: set[tuple[str, str, str]] = set()
    if found.engine == "queryspec" and found.spec and found.column_schema:
        schema = found.column_schema.columns
        dims = found.spec.dimensions
        if len(schema) == len(found.columns):
            for role in schema:
                if role.role != "dimension_label" or role.of is None:
                    continue
                label = found.columns[role.of]
                matching = [d for d in dims if d.label == label]
                if len(matching) == 1 and found.columns.count(label) == 1:
                    dim = matching[0]
                    if dim.column and not dim.via:
                        named_dimensions.add((dim.table, dim.column, label))
    from core.query.exact_numbers import narrowing_ranked_report
    from core.query.kept_units import as_written
    from core.query.month_display import stored_projection

    of_spec = found.engine == "queryspec" and not stored_projection(found)
    return PreviousAnswer(
        question=last.question,
        engine=found.engine,
        sql=found.sql,
        columns=tuple(found.columns),
        named_dimensions=frozenset(named_dimensions),
        display_words=_previous_display_words(turns, answered, question),
        rank_words=_previous_display_words(turns, [last], question, immediate=True)
        if found.engine == "direct" and narrowing_ranked_report(question.question)
        else (),
        # As it was written: in which unit its figures are given is this question's to be told.
        spec=as_written(found.spec) if of_spec and found.spec is not None else None,
        sparql=found.source if found.engine == "ontop" else "",
        tables=(
            frozenset(t.id for t in found.read.tables) if found.read is not None else frozenset()
        ),
        learned=tuple(f.fact for f in found.explored.learned) if found.explored else (),
        rests_on=rested_on(found.explored),
    )


def picked_of(
    question: Question, asking: Clarification, read: TermKnowledge | None = None
) -> int | None:
    """Which option of a question back its reply took: the one clicked, or typed by its name, else
    the one their words were read to take (terms.option_taken), as they were just read (`read`) or
    as that reading was kept."""
    reply = question.term_answer
    if reply is None:
        return None
    picked = reply.option if reply.option is not None else named(asking, reply.text or "")
    if picked is None and (kept := read or question.applied_answer or question.knowledge_added):
        picked = option_taken(asking, kept.meaning)
    return picked if picked is not None and 0 <= picked < len(asking.options) else None


def metric_reply_of(
    turns: list[Question],
    question: Question,
    snapshot: KnowledgeSnapshot,
    read: TermKnowledge | None = None,
) -> tuple[Clarification, Option] | None:
    """The option this user picked (picked_of), on their own still-visible question and knowledge
    version."""
    reply = question.term_answer
    if reply is None:
        return None
    previous = next((turn for turn in turns if turn.id == reply.question_id), None)
    if (
        previous is None
        or previous.withheld
        or previous.cancel_requested
        or previous.asked_by != question.asked_by
        or previous.project_id != question.project_id
        or previous.conversation_id != question.conversation_id
        or previous.question != question.question
        or previous.answer is None
        or previous.answer.status != "needs_clarification"
        or previous.answer.engine != "queryspec"
        or previous.answer.knowledge_version != snapshot.version
        or previous.answer.spec is None
        or previous.answer.spec.answerable
    ):
        return None
    asked = previous.answer.clarification
    written = previous.answer.spec.clarify
    if asked is None or written is None or (picked := picked_of(question, asked, read)) is None:
        return None
    selected = asked.options[picked]
    # Document suggestions can be prepended to the displayed list. A user has
    # selected a metric only if the exact option also belongs to the saved spec.
    return (written, selected) if selected in written.options else None


def chosen_of(
    turns: list[Question], question: Question, read: TermKnowledge | None = None
) -> list[str]:
    """The tables the person picked (picked_of), oldest first, answering a choice asked back
    earlier in this conversation (an option referring to one table): a later question naming no
    member of that family is answered from it (alike_tables.family_choice), said so. `read`:
    this question's own reply in words, as it was just read.
    Conversation state, never knowledge; and only a table of the view the question is
    read with is ever taken (the snapshot is the person's)."""
    asked = {q.id: q for q in turns}
    found: list[str] = []
    for q in sorted(turns, key=lambda t: t.asked_at):
        reply = q.term_answer
        if q.asked_at > question.asked_at or reply is None:
            continue
        before = asked.get(reply.question_id)
        clarification = before.answer.clarification if before and before.answer else None
        if clarification is None or clarification.kind != "choice":
            continue
        picked = picked_of(q, clarification, read if q.id == question.id else None)
        if picked is None:
            continue
        option = clarification.options[picked]
        if option.join_path is not None:
            continue  # Applied to its saved spec only, not to later unrelated questions.
        if (year := picked_year(option)) is not None:
            # A year of the data for a period said without one (relative_days).
            found.append(f"{YEAR_PICKED}{year}")
            continue
        if (days := picked_days(option)) is not None:
            found.append(days)  # How far back a "recently" of this conversation goes.
            continue
        refers = option.refers
        valued = [r for r in refers if r.table and r.column and r.values]
        own = {r.table for r in valued if r.table is not None}
        if valued and len(own) == 1 and _tables_apart(clarification):
            # The options are one reading on several tables (a game's churned users, each
            # game's table an option): what was picked is that table, or the family is
            # asked again (2026-11-28); its values are each option's alike.
            found.append(own.pop())
            continue
        if valued:
            # A reading of a term's values (matched_values): its exact values next time.
            from core.query.matched_values import chosen_marker

            found.extend(chosen_marker(r, clarification.term) for r in valued)
            continue
        tables = [r.table for r in refers if r.table]
        if len(tables) == 1:
            found.append(tables[0])
        elif tables:
            # "범위마다 따로 보기": every member apart (alike_tables.EACH).
            found.append(EACH + ",".join(sorted(tables)))
    return found


def _tables_apart(clarification: Clarification) -> bool:
    """Whether the options read the same values each on a table of its own: they differ in
    their table alone."""
    readings = {
        (r.column, tuple(r.values)) for o in clarification.options for r in o.refers if r.values
    }
    tables = {r.table for o in clarification.options for r in o.refers if r.table}
    return len(readings) == 1 and len(tables) > 1


def _summary(question: Question) -> str:
    """What an earlier turn answered, for reading the next question in its light."""
    found = question.answer
    if question.status == "chat":
        # A reply in words: what it said, never the spec it was written in.
        return found.message.strip() if found else ""
    if found is None or found.spec is None:
        # A turn with no spec (a later path's answer, a clarified one): its words, else what
        # it showed; "" when it said nothing, and the turn is left out (_earlier).
        said = (found.message if found else question.error).strip()
        if said or found is None:
            return said
        shown = (
            f"답: 컬럼 {', '.join(found.columns)} / {len(found.rows)}행" if found.columns else ""
        )
        return shown
    spec = found.spec
    parts = [
        "측정: " + ", ".join(m.label for m in spec.measures),
        *(["기준: " + ", ".join(d.label for d in spec.dimensions)] if spec.dimensions else []),
        *([f"기간: {spec.period.start}~{spec.period.end}"] if spec.period else []),
        *([f"가정: {spec.reason}"] if spec.reason else []),
    ]
    return " / ".join(parts)


def defined_in_conversation(
    turns: list[Question], question: Question, snapshot: KnowledgeSnapshot
) -> KnowledgeSnapshot:
    """The snapshot with the definitions the person picked earlier in this conversation,
    answering which of a document's and the data's definitions a word means (a choice
    asked back of a word a pending document definition holds: definition_choice), read
    as terms (terms.term_from_option): the conversation's choice, never knowledge. A
    pick kept for everyone waits as a change for review (question_terms.proposed), and
    the project's default is the one its decision card settles."""
    held = getattr(snapshot, "_document_definitions", None)
    if not held:
        return snapshot
    words = {_norm(d.word) for d in held}
    defined = {_norm(w) for t in snapshot.terms for w in [t.term, *t.synonyms] if w.strip()}
    asked = {q.id: q for q in turns}
    taught: list[Change] = []
    for q in sorted(turns, key=lambda t: t.asked_at):
        reply = q.term_answer
        if q.id == question.id or q.asked_at > question.asked_at:
            continue
        if reply is None or reply.option is None:
            continue
        before = asked.get(reply.question_id)
        clarification = before.answer.clarification if before and before.answer else None
        if clarification is None or clarification.kind != "choice":
            continue
        if any(option.join_path for option in clarification.options):
            continue
        word = _norm(clarification.term)
        if word not in words or word in defined:
            continue
        if not 0 <= reply.option < len(clarification.options):
            continue
        term = term_from_option(
            clarification,
            clarification.options[reply.option],
            source=f"conversation:{q.conversation_id}",
            added_by=q.asked_by,
        )
        taught.append(TermAdd(term=term))
        defined.add(word)
    if not taught:
        return snapshot
    try:
        kept = apply_changes(snapshot, taught)
    except EditError:
        log.exception("question.conversation_definition_unapplied question=%s", question.id)
        return snapshot
    kept._document_definitions = held
    return kept


def with_documents(
    snapshot: KnowledgeSnapshot,
    question: str,
    *,
    prior: QuerySpec | None = None,
    replies: Sequence[str] = (),
) -> KnowledgeSnapshot:
    """The snapshot a question is read with beside the documents: their definitions of
    the words it says, of those the person said when asked back (`replies`) and of those
    the answer it changes was computed with (`prior`, that answer's spec:
    with_document_terms), then their code labels (last: an edit applied before builds a
    snapshot without them). One reading for every path that asks: a person's question, its
    parts, an evaluation's case."""
    from core.knowledge.document_definitions import with_document_labels

    read = with_document_terms(snapshot, question, prior=prior, replies=replies)
    return with_document_labels(read, question)


def with_document_terms(
    snapshot: KnowledgeSnapshot,
    question: str,
    *,
    prior: QuerySpec | None = None,
    replies: Sequence[str] = (),
) -> KnowledgeSnapshot:
    """The snapshot with the documents' definitions the question's words are of no
    metric's (definition_choice.document_terms), as terms of this question: read as the
    document defines them, source-based and not approved, said in the answer. Beside
    them, those `prior` refers to by id (definition_choice.referred) and those the
    person's `replies` say by name (definition_choice.said_in_replies). A person kept to
    part of the data is given the rules of each that are theirs beside it (rules_beside)."""
    from core.query.calculation_review import published_copy, suggested_average
    from core.query.definition_choice import (
        document_terms,
        referred,
        said_in_replies,
        with_document_held,
    )
    from core.query.rules_beside import with_rules_beside

    if not getattr(snapshot, "_document_definitions", None):
        return snapshot
    also = referred(snapshot, prior)
    if not also:
        also = suggested_average(snapshot, question)
    also = [*also, *(d for d in said_in_replies(snapshot, replies) if d not in also)]
    # An adopted term is already in the snapshot. Never add a second,
    # unapproved term to make its calculation available by a short code.
    extras = [d for d in also if not d._weight or not published_copy(snapshot, d)]
    kept = snapshot
    if found := document_terms(snapshot, question, extras):
        try:
            kept = apply_changes(snapshot, [TermAdd(term=t) for t in found])
        except EditError:
            log.exception("question.document_terms_unapplied")
            return snapshot
        kept._document_definitions = snapshot._document_definitions
    # A formula among them held as the definition it is minted into (document_held): after
    # the edit, which takes no held definition of any term that is not a session's.
    kept = with_document_held(kept, question, also, prior=prior, replies=replies)
    return with_rules_beside(kept, question, also, prior=prior, replies=replies)
