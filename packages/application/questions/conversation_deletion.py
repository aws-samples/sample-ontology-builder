"""A conversation deleted: its history gone, what it taught the project kept.

History is the conversation, its agent turns (the checkpoints of each turn are the turn's
own record) and the questions it holds with their answers. What the project learned from
it is knowledge and stays: an example an editor confirmed from one of its answers
(VerifiedQuery), a reference case saved from one (ReferenceCase.origin_question), and a
word it taught (a change set, `conversation:{id}` its origin). A question one of those
names is kept too, taken out of the conversation, so that what names it still finds it.

In this order, so that a deletion stopped anywhere leaves at worst a conversation no one
lists, half purged, and never a listed one that fails to read:

1. Hidden: the conversation's record replaced by its tombstone in one write
   (ConversationDeletions.hide). No release lists the tombstone's key.
2. Kept questions taken out of it (their conversation_id cleared).
3. The others deleted, each with its body; then its turns, each with its request.
4. Finished: what is left of the bodies deleted.

Run again, it starts from the tombstone and does what is left: a retry finishes the job.
"""

import builtins
from datetime import UTC, datetime
from typing import Protocol

from pydantic import BaseModel

from application.knowledge.evaluation_store import EvaluationRepository
from application.projects.access import Role, require
from application.projects.repository import ProjectRepository
from application.questions.agent_models import ENDED, AgentTurn
from application.questions.agent_store import InMemoryTurnRepository, TurnRepository
from application.questions.question_store import (
    Conversation,
    ConversationRepository,
    InMemoryConversationRepository,
    InMemoryQuestionRepository,
    Question,
    QuestionRepository,
    update,
)
from application.questions.verified_store import VerifiedRepository
from application.refusals import Refused

# A turn not ended is still running until its deadline and this much after it: the time
# the agent's slot is held past the deadline (adapters.persistence.agent_store).
TURN_GRACE_SECONDS = 120


class ConversationKept(BaseModel):
    """What a deleted conversation leaves to the project, by id."""

    # Questions an example or a reference case names: taken out of the conversation.
    questions: list[str] = []
    # Examples confirmed from its answers (verified queries).
    verified: list[str] = []
    # Reference cases saved from its answers (evaluation).
    references: list[str] = []
    # Change sets of the words it taught, pending or applied.
    knowledge_changes: list[str] = []


class DeletedConversation(BaseModel):
    """A conversation's tombstone: what it was and what its deletion keeps."""

    conversation: Conversation
    question_ids: list[str] = []
    deleted_by: str
    deleted_at: datetime
    kept: ConversationKept = ConversationKept()
    finished_at: datetime | None = None


class ConversationDeleted(BaseModel):
    """The answer to a deletion: what this call deleted, and what is kept."""

    id: str
    questions_deleted: int
    turns_deleted: int
    kept: ConversationKept


class ConversationChanged(Exception):
    """The conversation was written between its reading and its hiding (a question asked)."""


class ConversationDeletions(Protocol):
    def deleted(self, project_id: str, conversation_id: str) -> DeletedConversation | None:
        """Its tombstone, once hidden."""

    def hide(self, deleted: DeletedConversation) -> DeletedConversation:
        """The conversation's record replaced by `deleted` in one write: listed nowhere
        from then. Its question_ids are what the record holds as well as `deleted`'s.
        ConversationChanged when the record changed since it was read; hidden already,
        the tombstone as it is."""

    def drop_question(self, project_id: str, question_id: str, conversation_id: str) -> bool:
        """The question deleted with its body, while it is still `conversation_id`'s.
        Whether it was there to delete."""

    def drop_turn(self, turn: AgentTurn) -> None:
        """The turn deleted, its request first (so a retry still finds the turn)."""

    def finish(self, deleted: DeletedConversation) -> None:
        """What is left of its questions' bodies deleted; the tombstone marked finished."""


class InMemoryConversationDeletions:
    """The DynamoDB store's stand-in for tests, held to it by test_store_contract.py."""

    def __init__(
        self,
        conversations: InMemoryConversationRepository,
        questions: InMemoryQuestionRepository,
        turns: InMemoryTurnRepository,
    ) -> None:
        self._conversations = conversations
        self._questions = questions
        self._turns = turns
        self._deleted: dict[tuple[str, str], DeletedConversation] = {}

    def deleted(self, project_id: str, conversation_id: str) -> DeletedConversation | None:
        return self._deleted.get((project_id, conversation_id))

    def hide(self, deleted: DeletedConversation) -> DeletedConversation:
        key = (deleted.conversation.project_id, deleted.conversation.id)
        if key in self._deleted:
            return self._deleted[key]
        if self._conversations.get(*key) != deleted.conversation:
            raise ConversationChanged()
        self._conversations.remove(*key)
        self._deleted[key] = deleted
        return deleted

    def drop_question(self, project_id: str, question_id: str, conversation_id: str) -> bool:
        found = self._questions.get(project_id, question_id)
        if found is None or found.conversation_id != conversation_id:
            return False
        self._questions.remove(project_id, question_id)
        return True

    def drop_turn(self, turn: AgentTurn) -> None:
        self._turns.remove(turn.project_id, turn.id)

    def finish(self, deleted: DeletedConversation) -> None:
        key = (deleted.conversation.project_id, deleted.conversation.id)
        self._deleted[key] = deleted.model_copy(update={"finished_at": datetime.now(UTC)})


def _running(question: Question) -> bool:
    """Whether a run may still write for the question: its answer, its comparison, or the file
    of its whole result (left behind, were the question gone before it)."""
    return "running" in {
        question.status,
        question.ontop.status if question.ontop is not None else "",
        question.full_result.status if question.full_result is not None else "",
    }


def _turn_running(turn: AgentTurn, now: datetime) -> bool:
    return turn.status not in ENDED and now.timestamp() < (
        turn.deadline.timestamp() + TURN_GRACE_SECONDS
    )


def _kept(
    held: builtins.list[Question],
    verified: VerifiedRepository,
    evaluations: EvaluationRepository,
    project_id: str,
) -> ConversationKept:
    ids = {q.id for q in held}
    examples = [v for v in verified.list(project_id) if v.question_id in ids]
    references = [c for c in evaluations.cases(project_id) if c.origin_question in ids]
    taught = {
        added.change_id
        for q in held
        for added in (q.knowledge_added, q.applied_answer)
        if added is not None and added.change_id
    }
    return ConversationKept(
        questions=sorted(
            {v.question_id for v in examples} | {c.origin_question for c in references}
        ),
        verified=sorted(v.id for v in examples),
        references=sorted(c.id for c in references),
        knowledge_changes=sorted(taught),
    )


def delete_conversation(
    projects: ProjectRepository,
    conversations: ConversationRepository,
    questions: QuestionRepository,
    turns: TurnRepository,
    verified: VerifiedRepository,
    evaluations: EvaluationRepository,
    deletions: ConversationDeletions,
    project_id: str,
    conversation_id: str,
    user: str,
) -> ConversationDeleted:
    """The conversation deleted by the person who started it or an owner of the project
    (403 for another member), refused (409) while a question or a turn of it runs."""
    _, role = require(projects, project_id, user, Role.VIEWER)
    now = datetime.now(UTC)
    deleted = deletions.deleted(project_id, conversation_id)
    conversation = (
        deleted.conversation if deleted else conversations.get(project_id, conversation_id)
    )
    if conversation is None:
        raise Refused(404, "대화를 찾을 수 없습니다.")
    if conversation.created_by != user and not role.allows(Role.OWNER):
        raise Refused(403, "대화를 시작한 사람이나 프로젝트 소유자만 대화를 삭제할 수 있습니다.")
    its_turns = turns.list(project_id, conversation_id, conversation.created_by)
    ids = set(deleted.question_ids if deleted else ())
    ids |= {q.id for q in questions.in_conversation(project_id, conversation_id)}
    for turn in its_turns:
        ids |= {turn.id, *turn.question_ids, *(c.question_id for c in turn.calls if c.question_id)}
    held = [
        q
        for q in (questions.get(project_id, i) for i in sorted(ids))
        if q is not None and q.conversation_id == conversation_id
    ]
    if any(_running(q) for q in held) or any(_turn_running(t, now) for t in its_turns):
        raise Refused(
            409, "답을 만드는 중인 대화는 삭제할 수 없습니다. 끝나거나 중지한 뒤 삭제하세요."
        )
    if deleted is None:
        try:
            deleted = deletions.hide(
                DeletedConversation(
                    conversation=conversation,
                    question_ids=sorted(q.id for q in held),
                    deleted_by=user,
                    deleted_at=now,
                    kept=_kept(held, verified, evaluations, project_id),
                )
            )
        except ConversationChanged as error:
            raise Refused(409, "대화가 방금 바뀌었습니다. 다시 삭제하세요.") from error
    keep = set(deleted.kept.questions)
    for question_id in sorted(keep & {q.id for q in held}):
        update(
            questions,
            project_id,
            question_id,
            lambda q: (
                q.model_copy(update={"conversation_id": ""})
                if q.conversation_id == conversation_id
                else None
            ),
        )
    gone = sum(
        deletions.drop_question(project_id, q.id, conversation_id) for q in held if q.id not in keep
    )
    for turn in its_turns:
        deletions.drop_turn(turn)
    deletions.finish(deleted)
    return ConversationDeleted(
        id=conversation_id, questions_deleted=gone, turns_deleted=len(its_turns), kept=deleted.kept
    )
