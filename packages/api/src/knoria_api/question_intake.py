"""A question taken in: recorded in its conversation, a greeting or a thanks replied to at
once, a clarification's answer asked again as a new question.

Both ways of asking take a question in here, so what is stored is one shape: the API
records it and starts the worker (questions.py); the answerer records it and answers it
itself, streaming its steps (knoria_answerer).
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, StringConstraints

from knoria_api.access import Role, require
from knoria_api.knowledge_store import KnowledgeRepository
from knoria_api.question_store import (
    Conversation,
    ConversationRepository,
    Question,
    QuestionRepository,
    TermAnswer,
    new_id,
    update,
)
from knoria_api.repository import ProjectRepository
from knoria_api.small_talk import reply as small_talk_reply
from knoria_core.query.answer import Answer

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class QuestionInput(BaseModel):
    question: Text
    conversation_id: str | None = None


class ClarificationReply(BaseModel):
    """One of the offered options, or the user's own words."""

    option: int | None = None
    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None
    # Keep the answer as a term of the knowledge (waiting for review), for everyone.
    remember: bool = False


def conversation_or_404(
    conversations: ConversationRepository, project_id: str, conversation_id: str, user: str
) -> Conversation:
    conversation = conversations.get(project_id, conversation_id)
    if conversation is None or conversation.created_by != user:
        raise HTTPException(404, "대화를 찾을 수 없습니다.")
    return conversation


def asked(
    projects: ProjectRepository,
    knowledge: KnowledgeRepository,
    conversations: ConversationRepository,
    questions: QuestionRepository,
    project_id: str,
    user: str,
    body: QuestionInput,
) -> Question:
    """The question recorded, running, in its conversation (a new one without it); a
    greeting or a thanks alone recorded replied to, no worker, no model, no catalog."""
    require(projects, project_id, user, Role.VIEWER)
    if knowledge.active(project_id) is None:
        raise HTTPException(409, "아직 적용된 지식이 없습니다. 소스 분석이 끝난 뒤 질문하세요.")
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
    conversations.put(conversation.model_copy(update={"updated_at": now}))
    question = Question(
        id=new_id("question"),
        project_id=project_id,
        conversation_id=conversation.id,
        question=body.question,
        asked_by=user,
        asked_at=now,
        status="running",
    )
    said = small_talk_reply(body.question)
    if said is not None:
        active = knowledge.active(project_id)
        replied_to = Answer(
            question=body.question,
            status="chat",
            message=said,
            knowledge_version=active.version if active else 0,
        )
        question = question.model_copy(
            update={"status": "chat", "answer": replied_to, "error": said, "finished_at": now}
        )
    questions.put(question)
    return question


def replied(
    projects: ProjectRepository,
    conversations: ConversationRepository,
    questions: QuestionRepository,
    project_id: str,
    question_id: str,
    user: str,
    body: ClarificationReply,
) -> Question:
    """A clarification answered: the question asked back marked clarified, and the same
    question recorded again, running, with the answer it is to be answered with.

    The term waits for an editor's review before anyone else's questions use it, so a
    viewer may teach one too.
    """
    require(projects, project_id, user, Role.VIEWER)
    asked_back = questions.get(project_id, question_id)
    if asked_back is None or asked_back.asked_by != user:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")
    clarification = asked_back.answer.clarification if asked_back.answer else None
    if asked_back.status != "needs_clarification" or clarification is None:
        raise HTTPException(409, "되묻는 중인 질문이 아닙니다.")
    if body.option is None and not body.text:
        raise HTTPException(422, "선택지를 고르거나 직접 입력하세요.")
    if body.option is not None and not 0 <= body.option < len(clarification.options):
        raise HTTPException(422, "없는 선택지입니다.")
    now = datetime.now(UTC)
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
        raise HTTPException(409, "되묻는 중인 질문이 아닙니다.")
    conversation = conversations.get(project_id, asked_back.conversation_id)
    if conversation:
        conversations.put(conversation.model_copy(update={"updated_at": now}))
    again = Question(
        id=new_id("question"),
        project_id=project_id,
        conversation_id=asked_back.conversation_id,
        question=asked_back.question,
        asked_by=user,
        asked_at=now,
        status="running",
        term_answer=TermAnswer(
            question_id=asked_back.id, option=body.option, text=body.text, remember=body.remember
        ),
    )
    questions.put(again)
    return again
