"""A word a question taught (an answer to what it asked back, or one the answer assumed):
learned as a term the conversation reads, and kept for review as a pending change.
"""

from collections.abc import Callable, Iterable
from typing import Any

from application.knowledge.change_store import ChangeRepository, new_change_set
from application.questions.question_store import KnowledgeAdded, Question, QuestionRepository
from core.knowledge.document_definitions import documents_in, written_with
from core.knowledge.edit import EditError, TermAdd, apply_changes
from core.knowledge.likeness import plain
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.query.chosen_relationship import Chosen, taken
from core.query.computed_terms import answered_word, formula_asked, options_of, questions_of
from core.query.definitions_read import field_sources, field_sources_current
from core.query.spec import Clarification
from core.query.terms import relationship_taken, term_from_option, term_from_text
from core.query.told_parts import compact_reply

# How many answers to one question's clarifications are followed back.
_MOST_REPLIES = 6
# Split levels may each have their own replies; never walk an unbounded stored chain.
_MOST_ANCESTORS = 64


class TermLearning:
    """QuestionRunner's learning of a taught word (question_terms): mixed into the runner."""

    # What it reads of the runner it is mixed into (question_runner.QuestionRunner).
    questions: QuestionRepository
    changes: ChangeRepository
    model_id: str
    model_client: Callable[[], Any]

    def _replies(
        self, question: Question, snapshot: KnowledgeSnapshot | None = None
    ) -> list[tuple[Question, Question]]:
        """The answers given to this question's clarifications, oldest first: each as
        (the question asked again with it, the one that asked)."""
        chain: list[tuple[Question, Question]] = []
        current = question
        sources = field_sources(snapshot) if snapshot is not None else {}
        while current.term_answer and len(chain) < _MOST_REPLIES:
            asked = self.questions.get(current.project_id, current.term_answer.question_id)
            if asked is None:
                break
            if asked.answer is not None and not field_sources_current(
                asked.answer.document_definitions, sources
            ):
                break
            chain.append((current, asked))
            current = asked
        return chain[::-1]

    def _term(
        self, holder: Question, asked: Question, snapshot: KnowledgeSnapshot, *, now: bool
    ) -> TermKnowledge | None:
        """One answer read as a term. An earlier one read in words is taken as it was
        read then, not read again."""
        reply = holder.term_answer
        clarification = asked.answer.clarification if asked.answer else None
        if reply is None or clarification is None:
            return None
        if reply.option is not None and any(option.join_path for option in clarification.options):
            return None  # A relationship picked belongs to this spec, never a learned term.
        # Answered in words instead ("neither: …"), it is read as any words are, below.
        source = f"conversation:{holder.conversation_id}"
        if reply.option is not None and 0 <= reply.option < len(clarification.options):
            return term_from_option(
                clarification,
                clarification.options[reply.option],
                source=source,
                added_by=holder.asked_by,
            )
        if now and clarification.kind == "value":
            # A number asked in a unit (a distance a definition left unstated: defined_near):
            # its words as written, read by the code, never by a model.
            return TermKnowledge(
                term=clarification.term,
                meaning=(reply.text or "").strip(),
                source=source,
                added_by=holder.asked_by,
                added_at=holder.asked_at,
            )
        if now:
            return term_from_text(
                clarification,
                reply.text or "",
                snapshot,
                self.model_client(),
                self.model_id,
                source=source,
                added_by=holder.asked_by,
            )
        kept = holder.applied_answer or holder.knowledge_added
        if kept is None:
            return None
        return TermKnowledge(
            term=kept.term,
            meaning=kept.meaning,
            source=source,
            added_by=holder.asked_by,
            added_at=holder.asked_at,
            assumption=kept.assumption,
            held=kept.held,
            documents=kept.documents,
        )

    def _relationships(
        self, question: Question, snapshot: KnowledgeSnapshot, found: TermKnowledge | None
    ) -> list[Chosen]:
        """The relationships its asker chose of those this question asked back, the oldest
        first: clicked, or taken in words, as the newest reply is read (`found`) and those
        before it were."""
        chosen: list[Chosen] = []
        for holder, asked in self._replies(question, snapshot):
            reply, before = holder.term_answer, asked.answer
            if reply is None or before is None or before.clarification is None:
                continue
            asking, said = before.clarification, compact_reply(reply.text or "")
            option = reply.option
            if option is None:
                then = holder.applied_answer or holder.knowledge_added
                read = found if holder is question else then
                option = relationship_taken(asking, said, read.meaning if read else "")
            if (one := taken(asking, before.spec, option, said)) is not None:
                chosen.append(one)
        return chosen

    def _terms(
        self, holder: Question, asked: Question, snapshot: KnowledgeSnapshot, *, now: bool
    ) -> list[TermKnowledge]:
        """One answer read as terms: its question back's word (_term), then each other word
        it asked about in the same turn (Clarification.also), read from the same reply."""
        term = self._term(holder, asked, snapshot, now=now)
        if term is None:
            return []
        clarification = asked.answer.clarification if asked.answer else None
        reply = holder.term_answer
        assert clarification is not None and reply is not None  # _term read both
        return [term, *also_answered(clarification, reply.text or "", holder)]

    def _inherited_terms(
        self, question: Question, snapshot: KnowledgeSnapshot, turns: list[Question]
    ) -> tuple[KnowledgeSnapshot, list[TermKnowledge]]:
        """Replay this split branch's prior answers, from already scope-filtered turns.

        A selected region remains part of the question whose customer scope was chosen.
        No other branch or conversation contributes choices, and old free-text answers
        use their saved interpretation rather than asking the model to interpret again.
        """
        available = {
            q.id: q
            for q in turns
            if not q.withheld and not q.cancel_requested and q.status != "cancelled"
        }
        chain: list[tuple[Question, Question]] = []
        current, crossed_split = question, False
        visited = {question.id}
        for _ in range(_MOST_ANCESTORS):
            reply = current.term_answer
            previous_id = reply.question_id if reply else current.parent_id
            if not previous_id:
                break
            previous = available.get(previous_id)
            if (
                previous is None
                or previous.id in visited
                or (
                    previous.project_id,
                    previous.conversation_id,
                    previous.asked_by,
                )
                != (question.project_id, question.conversation_id, question.asked_by)
            ):
                return snapshot, []
            visited.add(previous.id)
            if reply is not None:
                if current.question != previous.question:
                    return snapshot, []
                if crossed_split:
                    chain.append((current, previous))
            else:
                if (
                    previous.status != "split"
                    or previous.answer is None
                    or previous.answer.status != "split"
                    or current.id not in previous.parts
                ):
                    return snapshot, []
                index = previous.parts.index(current.id)
                if index >= len(previous.answer.parts) or (
                    previous.answer.parts[index] != current.question
                ):
                    return snapshot, []
                crossed_split = True
            current = previous
        else:
            return snapshot, []
        terms: dict[str, TermKnowledge] = {}
        for holder, asked in reversed(chain):
            reply = holder.term_answer
            clarification = asked.answer.clarification if asked.answer else None
            if reply is None or reply.selected_parts is not None or clarification is None:
                continue
            if reply.option is not None and not 0 <= reply.option < len(clarification.options):
                return snapshot, []
            kept = holder.applied_answer or holder.knowledge_added
            if reply.option is None and kept is not None and kept.term != clarification.term:
                return snapshot, []
            for term in self._terms(holder, asked, snapshot, now=False):
                _add_term(terms, term)
        inherited = list(terms.values())
        return apply_changes(snapshot, [TermAdd(term=t) for t in inherited]), inherited

    def _replied_before(
        self, question: Question, snapshot: KnowledgeSnapshot, turns: list[Question]
    ) -> list[tuple[Question, Question]]:
        """Each answer its asker gave in a turn before this question to what one asked back,
        the oldest first, with the turn that asked (_told)."""
        asked = {q.id: q for q in turns}
        own = {holder.id for holder, _ in self._replies(question, snapshot)} | {question.id}
        found: list[tuple[Question, Question]] = []
        for holder in sorted(turns, key=lambda t: t.asked_at):
            reply = holder.term_answer
            if (
                reply is None
                or holder.id in own
                or holder.asked_at >= question.asked_at
                or holder.asked_by != question.asked_by
                or holder.withheld
                or holder.cancel_requested
                or holder.status == "cancelled"
                or reply.selected_parts is not None
            ):
                continue
            before = asked.get(reply.question_id)
            clarification = before.answer.clarification if before and before.answer else None
            if before is None or clarification is None:
                continue
            if clarification.kind == "choice" and reply.option is not None:
                continue
            found.append((holder, before))
        return found

    def _told(
        self,
        question: Question,
        snapshot: KnowledgeSnapshot,
        turns: list[Question],
        kept: set[str],
    ) -> tuple[KnowledgeSnapshot, list[TermKnowledge]]:
        """The words its asker defined earlier in this conversation, answering what a turn
        before it asked back, as they were read then (no model call): this conversation's
        to read with, so a definition told once is never asked again (BIRD s2b: 15
        follow-ups asked again for a formula told in the first turn). A pick among the
        options of a choice is that question's value, carried as such where it is
        (chosen_of, defined_in_conversation); a scope or relationship choice belongs to
        its spec. This question's own replies (`_learn`) and the words in `kept` (its
        split's) are its own. `turns` already scope-filtered."""
        terms: dict[str, TermKnowledge] = {}
        for holder, before in self._replied_before(question, snapshot, turns):
            for term in self._terms(holder, before, snapshot, now=False):
                if term.term in kept:
                    continue
                said = terms.get(term.term)
                if said is not None and said.meaning == term.meaning:
                    continue
                _add_term(terms, term)
        return _read_with(snapshot, terms.values())

    def _answered_before(
        self,
        question: Question,
        snapshot: KnowledgeSnapshot,
        inherited: Iterable[TermKnowledge] = (),
    ) -> tuple[KnowledgeSnapshot, list[TermKnowledge]]:
        """What its asker answered to this question before the relationship they pick now, as it
        was read then (no model call): the spec that asked for that was written with it, and is
        resumed with it (join_selection)."""
        terms = {t.term: t for t in inherited}
        for holder, asked in self._replies(question, snapshot):
            for term in self._terms(holder, asked, snapshot, now=False):
                _add_term(terms, term)
        return _read_with(snapshot, terms.values())

    def _learn(
        self,
        question: Question,
        snapshot: KnowledgeSnapshot,
        inherited: list[TermKnowledge] | None = None,
    ) -> tuple[KnowledgeSnapshot, TermKnowledge, list[TermKnowledge]]:
        """The user's answers to this question's clarifications, read as terms: the
        knowledge this question is answered with. Answers about one word add up (the
        game, then which of its patches). Whether the newest is kept is the caller's to
        decide; it is returned alone, with every word as answered."""
        terms = {t.term: t for t in inherited or []}
        found: TermKnowledge | None = None
        for holder, asked in self._replies(question, snapshot):
            now = holder is question
            read = self._terms(holder, asked, snapshot, now=now)
            if not read:
                if now:
                    raise LookupError("되물은 질문을 찾을 수 없습니다.")
                continue
            if now:
                found = read[0]
            for term in read:
                _add_term(terms, term)
        if found is None:
            raise LookupError("되물은 질문을 찾을 수 없습니다.")
        answered = list(terms.values())
        return apply_changes(snapshot, [TermAdd(term=t) for t in answered]), found, answered

    def learn(
        self, snapshot: KnowledgeSnapshot, term: TermKnowledge, read: Iterable[str]
    ) -> KnowledgeAdded:
        """`term` as a pending change: its teacher uses it now, everyone once it is applied.
        `read`: what the models that wrote it had read of the documents
        (QuestionRunner.read_by)."""
        term = written_with(term, read)
        return proposed(self.changes, snapshot.project_id, snapshot.version, term)


def as_offered(question: Question, term: TermKnowledge, turns: Iterable[Question]) -> bool:
    """Whether a pick teaches a document's definition as the code offered it
    (Option.documents), of a word the definition says or the person asked by: no model wrote
    any of it, and it is that document's alone. A part of a question (parent_id) and a
    calculation of an agent's (agent_turn_id) are asked in a model's words."""
    reply = question.term_answer
    if reply is None or reply.option is None or not term.documents:
        return False
    asked = [
        turn.person_words if turn.agent_turn_id else "" if turn.parent_id else turn.question
        for turn in (question, *turns)
    ]
    word = plain(term.term)
    return bool(word) and any(word in plain(text) for text in (term.meaning, *asked))


def also_answered(clarification: Clarification, said: str, holder: Question) -> list[TermKnowledge]:
    """The other words a question back asked about in the same turn (Clarification.also),
    each read as the person's reply in their own words: one reply defines them all, and
    each is read from it by the question it is asked with (no model call, so a later turn
    reads them as this one did). Only a reply in words: an option answers its one word."""
    said = " ".join(said.split())
    if not said or holder.term_answer is None or holder.term_answer.option is not None:
        return []
    return [
        TermKnowledge(
            term=word.term.strip(),
            meaning=said,
            source=f"conversation:{holder.conversation_id}",
            added_by=holder.asked_by,
            added_at=holder.asked_at,
        )
        for word in clarification.also
        if word.term.strip()
    ]


def answered_words(
    terms: list[TermKnowledge],
    chain: list[tuple[Question, Question]],
    before: Iterable[tuple[Question, Question]] = (),
    turns: Iterable[Question] = (),
) -> list[dict[str, Any]]:
    """The words the person taught, as the question is answered with them (`answered`):
    each with what they were asked of it in this chain of replies, how it is computed or
    what it means (computed_terms), and with the question back it answers, there or in the
    turns before it (`before`, TermLearning._replied_before). What that question offered is
    told of a reply in words, as its asker may see it now (`turns`, answer_scope)."""
    before = list(before)
    asked_back = _asked_back(chain)
    formula_terms = formula_asked(asked_back)
    questions = questions_of(_asked_back(before)) | questions_of(asked_back)
    options = _offered([*before, *chain], turns)
    return [answered_word(term, formula_terms, questions, options) for term in terms]


def _offered(
    replies: Iterable[tuple[Question, Question]], turns: Iterable[Question]
) -> dict[str, list[str]]:
    """The options of the question back each word was answered to last, where it was answered in
    words: an option clicked needs none of the others."""
    seen = {turn.id: turn for turn in turns if not turn.withheld}
    found: dict[str, list[str]] = {}
    for holder, asked in replies:
        found |= {word: [] for word in options_of(_asked_back([(holder, asked)]))}
        reply, now = holder.term_answer, seen.get(asked.id)
        if reply is not None and reply.option is None and now is not None:
            found |= options_of(_asked_back([(holder, now)]))
    return found


def still_asked(turn: Question) -> bool:
    """Whether a question back is there for its asker to answer, as they are served it
    (answer_scope): neither withheld nor served without what it asked."""
    if turn.withheld:
        return False
    return not turn.projection_scope or _asked_back([(turn, turn)]) != []


def _asked_back(replies: Iterable[tuple[Question, Question]]) -> list[Clarification]:
    """The question back each reply answers."""
    return [
        asked.answer.clarification
        for _, asked in replies
        if asked.answer is not None and asked.answer.clarification is not None
    ]


def _read_with(
    snapshot: KnowledgeSnapshot, terms: Iterable[TermKnowledge]
) -> tuple[KnowledgeSnapshot, list[TermKnowledge]]:
    """`snapshot` with each of `terms`, and those it took: a word the knowledge defines as a
    concept stays as it defines it."""
    read: list[TermKnowledge] = []
    for term in terms:
        try:
            snapshot = apply_changes(snapshot, [TermAdd(term=term)])
        except EditError:
            continue
        read.append(term)
    return snapshot, read


def _add_term(terms: dict[str, TermKnowledge], term: TermKnowledge) -> None:
    before = terms.get(term.term)
    if before:
        term = term.model_copy(
            update={
                "meaning": f"{before.meaning} · {term.meaning}",
                "refers": [*before.refers, *(r for r in term.refers if r not in before.refers)],
                # The newest answer to a proposal of it stands; one agreed to before, unless
                # a later answer to a proposal replaces it.
                "assumption": term.assumption or before.assumption,
                # The newest reply's held definition stands, none if it was minted none: an
                # older structure is never applied over words that said otherwise since.
                "held": term.held,
                "documents": list(dict.fromkeys([*before.documents, *term.documents])),
            }
        )
    terms[term.term] = term


def proposed(
    changes: ChangeRepository,
    project_id: str,
    base_version: int,
    term: TermKnowledge,
    *,
    change_id: str = "",
) -> KnowledgeAdded:
    """`term` taught in a conversation, as a pending change set for review. `change_id`:
    the one id its teaching keeps (the agent's, from its turn), so a teaching repeated
    after a crash proposes it once; the change as it is then is left as it is. An answer
    to Knoria's proposals (an assumption of its conversation) is never taught: refused. A
    definition held of it (TermKnowledge.held) is the conversation's: kept on what was
    taught, never in the change set."""
    if term.assumption is not None:
        raise ValueError("An answer to a proposal is this conversation's alone, never taught")
    change = changes.get(project_id, change_id) if change_id else None
    if change is None:
        change = new_change_set(
            project_id,
            [TermAdd(term=term.model_copy(update={"held": None}))],
            title=f"대화에서 배운 용어: {term.term}",
            author=term.added_by,
            base_version=base_version,
            origin=term.source,
        ).model_copy(update={"read_with": documents_in(term)})
        if change_id:
            change = change.model_copy(update={"id": change_id})
        changes.put(change)
    return KnowledgeAdded.of(term, change_id=change.id)
