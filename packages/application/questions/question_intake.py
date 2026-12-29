"""A question taken in: recorded in its conversation, a greeting or a thanks replied to at
once, a clarification's answer asked again as a new question.

Both ways of asking take a question in here, so what is stored is one shape: the API
records it and starts the worker (questions.py); the answerer records it and answers it
itself, streaming its steps (knoria_answerer).
"""

from datetime import UTC, date, datetime
from typing import Annotated, Self

from pydantic import BaseModel, Field, StrictInt, StringConstraints, model_validator

from application.knowledge.knowledge_store import KnowledgeRepository
from application.projects.access import Role, require
from application.projects.repository import ProjectRepository
from application.questions.answer_scope import Relations, within_scope
from application.questions.question_store import (
    Conversation,
    ConversationRepository,
    Question,
    QuestionChanged,
    QuestionRepository,
    TermAnswer,
    new_id,
    update,
)
from application.questions.verified_reference import asked_on
from application.refusals import Refused
from core.query.asker import stated_asker
from core.query.question_limit import QUESTION_CHARACTERS
from core.query.scope_selection import EXPLICIT_PARTS, selected_parts
from core.response_language import ResponseLanguage

# A question as the person wrote it, whole: past the limit it is refused, never cut.
Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=QUESTION_CHARACTERS)
]


# A model's id as a question names it (question_models.py): any other is read as the default.
ModelId = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]


class QuestionInput(BaseModel):
    response_language: ResponseLanguage | None = None
    question: Text
    conversation_id: str | None = None
    # The model its asker picked (QuestionRunner.choices); none, or one not listed: the
    # default.
    model_id: ModelId | None = None


class ClarificationReply(BaseModel):
    """One of the offered options, or the user's own words."""

    response_language: ResponseLanguage | None = None

    option: int | None = None
    text: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=QUESTION_CHARACTERS)]
        | None
    ) = None
    # Keep the answer as a term of the knowledge (waiting for review), for everyone.
    remember: bool = False
    # The model the question asked again is answered with; none: the one it was asked with.
    model_id: ModelId | None = None
    scope_selection_id: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")] | None = None
    selected_parts: list[StrictInt] | None = Field(
        default=None, min_length=1, max_length=EXPLICIT_PARTS
    )

    @model_validator(mode="after")
    def scope_reply(self) -> Self:
        if self.scope_selection_id is None and self.selected_parts is None:
            return self
        if self.scope_selection_id is None or self.selected_parts is None:
            raise ValueError(
                "A scope selection ID and selected query indices are required together"
            )
        if self.option is not None or self.text is not None or self.remember:
            raise ValueError("A query scope selection cannot also teach a term or answer in text")
        if len(set(self.selected_parts)) != len(self.selected_parts) or any(
            i < 0 for i in self.selected_parts
        ):
            raise ValueError("Select distinct nonnegative query indices")
        return self


def conversation_or_404(
    conversations: ConversationRepository, project_id: str, conversation_id: str, user: str
) -> Conversation:
    conversation = conversations.get(project_id, conversation_id)
    if conversation is None or conversation.created_by != user:
        raise Refused(404, "대화를 찾을 수 없습니다.")
    return conversation


def recorded(
    project_id: str,
    conversation_id: str,
    user: str,
    body: QuestionInput,
    model_id: str = "",
    *,
    question_id: str = "",
    agent_turn_id: str = "",
    reference_day: date | None = None,
    person_words: str = "",
    asked_as: str = "",
    now: datetime | None = None,
) -> Question:
    """The question as it is recorded when it is taken in: running, by no worker yet."""
    return Question(
        id=question_id or new_id("question"),
        project_id=project_id,
        conversation_id=conversation_id,
        question=body.question,
        response_language=body.response_language,
        asked_by=user,
        asked_at=now or datetime.now(UTC),
        status="running",
        model_id=model_id,
        agent_turn_id=agent_turn_id,
        reference_day=reference_day,
        person_words=person_words,
        asked_as=(asked_as or stated_asker(body.question))[:200],
    )


def asked(
    projects: ProjectRepository,
    knowledge: KnowledgeRepository,
    conversations: ConversationRepository,
    questions: QuestionRepository,
    project_id: str,
    user: str,
    body: QuestionInput,
    model_id: str = "",
    *,
    question_id: str = "",
    agent_turn_id: str = "",
    reference_day: date | None = None,
    person_words: str = "",
    asked_as: str = "",
) -> Question:
    """The question recorded, running, in its conversation (a new one without it); a
    greeting or a thanks alone recorded replied to, no worker, no model, no catalog.
    `model_id`: the model it is answered with, picked among the choices
    (QuestionRunner.pick) by the caller."""
    require(projects, project_id, user, Role.VIEWER)
    if question_id and (old := questions.get(project_id, question_id)) is not None:
        if (
            old.asked_by,
            old.question,
            old.conversation_id,
            old.model_id,
            old.agent_turn_id,
            old.reference_day,
        ) != (
            user,
            body.question,
            body.conversation_id or "",
            model_id,
            agent_turn_id,
            reference_day,
        ):
            raise Refused(409, "이 실행 ID는 다른 질문에 사용되었습니다.")
        return old
    if knowledge.active(project_id) is None:
        raise Refused(409, "아직 적용된 지식이 없습니다. 소스 분석이 끝난 뒤 질문하세요.")
    now = datetime.now(UTC)
    if body.conversation_id:
        conversation = conversation_or_404(conversations, project_id, body.conversation_id, user)
    else:
        conversation = Conversation(
            id=new_id("conversation"),
            project_id=project_id,
            title=body.question[:60],
            created_by=user,
            created_at=now,
            updated_at=now,
        )
    question = recorded(
        project_id,
        conversation.id,
        user,
        body,
        model_id,
        question_id=question_id,
        agent_turn_id=agent_turn_id,
        reference_day=reference_day,
        person_words=person_words,
        asked_as=asked_as,
        now=now,
    )
    questions.reserve(question)
    conversations.put(conversation.model_copy(update={"updated_at": now}))
    try:
        questions.put(question)
    except QuestionChanged:
        if not question_id:
            raise
        return asked(
            projects,
            knowledge,
            conversations,
            questions,
            project_id,
            user,
            body,
            model_id,
            question_id=question_id,
            agent_turn_id=agent_turn_id,
            reference_day=reference_day,
        )
    return question


def replied(
    projects: ProjectRepository,
    conversations: ConversationRepository,
    questions: QuestionRepository,
    project_id: str,
    question_id: str,
    user: str,
    body: ClarificationReply,
    model_id: str = "",
    *,
    names: Relations,
    again_id: str = "",
    agent_turn_id: str = "",
    reference_day: date | None = None,
) -> Question:
    """A clarification answered: the question asked back marked clarified, and the same
    question recorded again, running, with the answer it is to be answered with: by
    `model_id` (picked by the caller), else by the model it was asked with.

    The term waits for an editor's review before anyone else's questions use it, so a
    viewer may teach one too.
    """
    require(projects, project_id, user, Role.VIEWER)
    if again_id and (old := questions.get(project_id, again_id)) is not None:
        if (
            old.asked_by != user
            or old.term_answer is None
            or old.term_answer.question_id != question_id
            or old.agent_turn_id != agent_turn_id
        ):
            raise Refused(409, "이 실행 ID는 다른 질문에 사용되었습니다.")
        if (
            old.term_answer.scope_selection_id != body.scope_selection_id
            or old.term_answer.selected_parts
            != (sorted(body.selected_parts) if body.selected_parts is not None else None)
        ):
            raise Refused(409, "같은 실행 ID로 다른 조회 범위를 선택할 수 없습니다.")
        return old
    asked_back = questions.get(project_id, question_id)
    if asked_back is None or asked_back.asked_by != user:
        raise Refused(404, "질문을 찾을 수 없습니다.")
    # Answered as its asker may see it now (answer_scope): a clarification made within a
    # scope theirs no longer covers is withheld from them (its options name what they may
    # not read), and is not there to answer, as a question that is not theirs is not.
    seen = within_scope(asked_back, projects.scope_of(project_id, user), names)
    if seen.withheld:
        raise Refused(404, "질문을 찾을 수 없습니다.")
    clarification = seen.answer.clarification if seen.answer else None
    if asked_back.status != "needs_clarification" or clarification is None:
        raise Refused(409, "되묻는 중인 질문이 아닙니다.")
    # A relationship choice answered in words ("neither: …") is the person's answer in
    # words, as a word asked back takes them (join_selection reads only a pick).
    if body.selected_parts is not None:
        selection = seen.answer.scope_selection if seen.answer else None
        if selection is None:
            raise Refused(422, "이 질문은 조회 범위 선택을 기다리고 있지 않습니다.")
        if body.scope_selection_id != selection.id:
            raise Refused(409, "조회 범위 선택지가 바뀌었습니다. 다시 확인해 주세요.")
        try:
            selected_parts(selection, body.scope_selection_id, body.selected_parts)
        except ValueError as error:
            raise Refused(422, "제시된 조회 범위 중에서 선택해 주세요.") from error
    else:
        if body.option is None and not body.text:
            raise Refused(422, "선택지를 고르거나 직접 입력하세요.")
        if body.option is not None and not 0 <= body.option < len(clarification.options):
            raise Refused(422, "없는 선택지입니다.")
    now = datetime.now(UTC)
    again = Question(
        id=again_id or new_id("question"),
        project_id=project_id,
        conversation_id=asked_back.conversation_id,
        question=asked_back.question,
        response_language=body.response_language or asked_back.response_language,
        asked_by=user,
        asked_at=now,
        status="running",
        term_answer=TermAnswer(
            question_id=asked_back.id,
            option=body.option,
            text=body.text,
            remember=body.remember,
            scope_selection_id=body.scope_selection_id,
            selected_parts=sorted(body.selected_parts) if body.selected_parts is not None else None,
        ),
        model_id=model_id or asked_back.model_id,
        agent_turn_id=agent_turn_id,
        reference_day=reference_day or asked_on(asked_back),
        # The words it was asked with: the pick answers them (outside_default.picks).
        person_words=asked_back.person_words,
        asked_as=asked_back.asked_as,
    )
    # A refusal leaves the original clarification available to answer later.
    questions.reserve(again)
    clarified = update(
        questions,
        project_id,
        question_id,
        lambda q: (
            q.model_copy(update={"status": "clarified"})
            if q.status == "needs_clarification"
            else None
        ),
    )
    if clarified is None:
        raise Refused(409, "되묻는 중인 질문이 아닙니다.")
    conversation = conversations.get(project_id, asked_back.conversation_id)
    if conversation:
        conversations.put(conversation.model_copy(update={"updated_at": now}))
    questions.put(again)
    return again


def cancel_question(
    projects: ProjectRepository,
    questions: QuestionRepository,
    project_id: str,
    question_id: str,
    user: str,
) -> Question:
    """Stop a question while it is answered: its stop recorded on it (cancel_requested,
    written only while it runs), which its answer loop reads at its next path or query,
    stopping a query running then; the question ends cancelled. Asked by its asker, or
    by an owner of the project (who answers for what its questions scan); to anyone
    else it is not there. A question no longer running is returned as it is."""
    _, role = require(projects, project_id, user, Role.VIEWER)
    found = questions.get(project_id, question_id)
    if found is None or (found.asked_by != user and not role.allows(Role.OWNER)):
        raise Refused(404, "질문을 찾을 수 없습니다.")
    stopped = update(
        questions,
        project_id,
        question_id,
        lambda q: (
            q.model_copy(
                update={
                    "cancel_requested": True,
                    "pending_calculation": None,
                    "calculation_preview": None,
                }
            )
            if q.status == "running" and not q.cancel_requested
            else None
        ),
    )
    return stopped or questions.get(project_id, question_id) or found
