"""Questions: asked through the API, answered in the worker.

A question takes a model call and an Athena query, often longer than an HTTP request
may last, so POST records it and starts the worker; the client polls GET.
Each question is answered against the knowledge version active when it runs, with
the words its asker taught that still wait for review: a word taught in a
conversation is a pending change for everyone else, applied with others as one
version by an editor.
"""

import logging
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StringConstraints

from knoria_api.access import Role, require
from knoria_api.auth import CurrentPrincipal
from knoria_api.deadlines import START_FAILED
from knoria_api.fallthroughs import FallthroughReport, report
from knoria_api.knowledge import Knowledge
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.question_runner import QuestionRunner
from knoria_api.question_starters import QuestionStarter, comparing
from knoria_api.question_store import (
    Conversation,
    ConversationRepository,
    OntopRun,
    Question,
    QuestionRepository,
    TermAnswer,
    new_id,
    update,
)
from knoria_api.small_talk import reply as small_talk_reply
from knoria_api.verified_store import VerifiedQuery
from knoria_core.query.answer import Answer
from knoria_core.query.evaluate import NotReadOnly, read_only_tables
from knoria_core.query.shapes import merge_shapes
from knoria_core.query.terms import term_from_assumption

log = logging.getLogger(__name__)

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


class QuestionList(BaseModel):
    questions: list[Question]


class ConversationList(BaseModel):
    conversations: list[Conversation]


def _questions(request: Request) -> QuestionRepository:
    return request.app.state.questions


def _conversations(request: Request) -> ConversationRepository:
    return request.app.state.conversations


def _starter(request: Request) -> QuestionStarter:
    return request.app.state.question_starter


Questions = Annotated[QuestionRepository, Depends(_questions)]

Conversations = Annotated[ConversationRepository, Depends(_conversations)]

Starter = Annotated[QuestionStarter, Depends(_starter)]

router = APIRouter(prefix="/projects/{project_id}", tags=["questions"])


def _start(questions: QuestionRepository, starter: QuestionStarter, question: Question) -> Question:
    questions.put(question)
    try:
        starter.start(question)
    except Exception:
        log.exception("_start failed")
        update(
            questions,
            question.project_id,
            question.id,
            lambda q: q.model_copy(update={"status": "failed", "error": START_FAILED}),
        )
        raise
    return questions.get(question.project_id, question.id) or question


def _conversation_or_404(
    conversations: ConversationRepository, project_id: str, conversation_id: str, user: str
) -> Conversation:
    conversation = conversations.get(project_id, conversation_id)
    if conversation is None or conversation.created_by != user:
        raise HTTPException(404, "대화를 찾을 수 없습니다.")
    return conversation


@router.get("/conversations")
def list_conversations(
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    conversations: Conversations,
) -> ConversationList:
    require(projects, project_id, principal.sub, Role.VIEWER)
    return ConversationList(conversations=conversations.of_user(project_id, principal.sub))


@router.get("/conversations/{conversation_id}/questions")
def conversation_questions(
    project_id: str,
    conversation_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    conversations: Conversations,
    questions: Questions,
) -> QuestionList:
    require(projects, project_id, principal.sub, Role.VIEWER)
    _conversation_or_404(conversations, project_id, conversation_id, principal.sub)
    return QuestionList(questions=questions.in_conversation(project_id, conversation_id))


@router.post("/questions", status_code=202)
def ask(
    project_id: str,
    body: QuestionInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    questions: Questions,
    conversations: Conversations,
    starter: Starter,
) -> Question:
    require(projects, project_id, principal.sub, Role.VIEWER)
    if knowledge.active(project_id) is None:
        raise HTTPException(409, "아직 적용된 지식이 없습니다. 소스 분석이 끝난 뒤 질문하세요.")
    now = datetime.now(UTC)
    if body.conversation_id:
        conversation = _conversation_or_404(
            conversations, project_id, body.conversation_id, principal.sub
        )
    else:
        conversation = Conversation(
            id=new_id("conversation"),
            project_id=project_id,
            title=body.question[:60],
            created_by=principal.sub,
            created_at=now,
            updated_at=now,
        )
    conversations.put(conversation.model_copy(update={"updated_at": now}))
    question = Question(
        id=new_id("question"),
        project_id=project_id,
        conversation_id=conversation.id,
        question=body.question,
        asked_by=principal.sub,
        asked_at=now,
        status="running",
    )
    said = small_talk_reply(body.question)
    if said is not None:
        # A greeting or a thanks alone: replied to here, no worker, no model, no catalog.
        active = knowledge.active(project_id)
        replied = Answer(
            question=body.question,
            status="chat",
            message=said,
            knowledge_version=active.version if active else 0,
        )
        question = question.model_copy(
            update={"status": "chat", "answer": replied, "error": said, "finished_at": now}
        )
        questions.put(question)
        return question
    return _start(questions, starter, question)


@router.post("/questions/{question_id}/reply", status_code=202)
def reply(
    project_id: str,
    question_id: str,
    body: ClarificationReply,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    conversations: Conversations,
    starter: Starter,
) -> Question:
    """Answer a clarification: the answer becomes a term, and the question is asked again.

    The term waits for an editor's review before anyone else's questions use it, so a
    viewer may teach one too.
    """
    require(projects, project_id, principal.sub, Role.VIEWER)
    asked = questions.get(project_id, question_id)
    if asked is None or asked.asked_by != principal.sub:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")
    clarification = asked.answer.clarification if asked.answer else None
    if asked.status != "needs_clarification" or clarification is None:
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
    conversation = conversations.get(project_id, asked.conversation_id)
    if conversation:
        conversations.put(conversation.model_copy(update={"updated_at": now}))
    again = Question(
        id=new_id("question"),
        project_id=project_id,
        conversation_id=asked.conversation_id,
        question=asked.question,
        asked_by=principal.sub,
        asked_at=now,
        status="running",
        term_answer=TermAnswer(
            question_id=asked.id, option=body.option, text=body.text, remember=body.remember
        ),
    )
    return _start(questions, starter, again)


class RememberInput(BaseModel):
    assumption: int


def _runner(request: Request) -> QuestionRunner:
    return request.app.state.question_runner


@router.post("/questions/{question_id}/remember")
def remember(
    project_id: str,
    question_id: str,
    body: RememberInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    runner: Annotated[QuestionRunner, Depends(_runner)],
) -> Question:
    """Confirm how an answer read one of the question's words: it becomes a term, for review."""
    require(projects, project_id, principal.sub, Role.VIEWER)
    question = questions.get(project_id, question_id)
    if question is None or question.asked_by != principal.sub:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")
    spec = question.answer.spec if question.answer else None
    assumed = spec.assumed_terms if spec else []
    if not 0 <= body.assumption < len(assumed):
        raise HTTPException(422, "없는 판단입니다.")
    if body.assumption in question.remembered:
        return question
    snapshot = runner.snapshot(project_id)
    term = term_from_assumption(
        assumed[body.assumption],
        snapshot,
        source=f"conversation:{question.conversation_id}",
        added_by=principal.sub,
    )
    learned = runner.learn(snapshot, term)  # once: it proposes the term for review
    remembered = update(
        questions,
        project_id,
        question_id,
        lambda q: (
            None
            if body.assumption in q.remembered
            else q.model_copy(
                update={
                    "remembered": [*q.remembered, body.assumption],
                    "knowledge_added": learned,
                }
            )
        ),
    )
    return remembered or questions.get(project_id, question_id) or question


@router.post("/questions/{question_id}/compare", status_code=202)
def compare(
    project_id: str,
    question_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    starter: Starter,
) -> Question:
    """Answer an answered question through Ontop as well, to see the two engines side by side."""
    require(projects, project_id, principal.sub, Role.VIEWER)
    question = questions.get(project_id, question_id)
    if question is None or question.asked_by != principal.sub:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")
    if question.status != "answered":
        raise HTTPException(409, "답이 나온 질문만 비교할 수 있습니다.")
    if comparing(question):
        return question
    asked = OntopRun(status="running", started_at=datetime.now(UTC))
    running = update(
        questions,
        project_id,
        question_id,
        lambda q: None if comparing(q) else q.model_copy(update={"ontop": asked}),
    )
    if running is None:
        return questions.get(project_id, question_id) or question
    try:
        starter.compare(running)
    except Exception:
        log.exception("compare failed to start")
        failed = OntopRun(status="failed", message=START_FAILED)
        update(questions, project_id, question_id, lambda q: q.model_copy(update={"ontop": failed}))
        raise
    return questions.get(project_id, question_id) or running


@router.post("/questions/{question_id}/verify")
def verify(
    project_id: str,
    question_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    runner: Annotated[QuestionRunner, Depends(_runner)],
) -> Question:
    """An editor confirms an answer is right: its question and SQL become an example that
    questions alike are answered with, when the model writes their SQL."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    question = questions.get(project_id, question_id)
    if question is None:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")
    found = question.answer
    if question.status != "answered" or found is None or not found.sql:
        raise HTTPException(409, "SQL로 답한 질문만 예시로 남깁니다.")
    if question.verified_id:
        return question
    try:
        tables = sorted(read_only_tables(found.sql))
    except NotReadOnly as error:
        raise HTTPException(409, f"예시로 남길 수 없는 SQL입니다: {error}") from error
    kept = VerifiedQuery(
        id=new_id("verified"),
        project_id=project_id,
        question=question.question,
        sql=found.sql,
        tables=tables,
        engine=found.engine,
        question_id=question.id,
        confirmed_by=principal.sub,
        confirmed_at=datetime.now(UTC),
        knowledge_version=found.knowledge_version,
    )
    runner.verified.put(kept)
    confirmed = update(
        questions,
        project_id,
        question_id,
        lambda q: None if q.verified_id else q.model_copy(update={"verified_id": kept.id}),
    )
    return confirmed or questions.get(project_id, question_id) or question


class VerifiedList(BaseModel):
    verified: list[VerifiedQuery]


@router.get("/verified")
def list_verified(
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    runner: Annotated[QuestionRunner, Depends(_runner)],
) -> VerifiedList:
    require(projects, project_id, principal.sub, Role.EDITOR)
    return VerifiedList(verified=runner.verified.list(project_id))


@router.delete("/verified/{verified_id}", status_code=204)
def delete_verified(
    project_id: str,
    verified_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    runner: Annotated[QuestionRunner, Depends(_runner)],
) -> None:
    """An example that no longer holds (the knowledge changed under it) is taken away."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    if runner.verified.get(project_id, verified_id) is None:
        raise HTTPException(404, "예시를 찾을 수 없습니다.")
    runner.verified.delete(project_id, verified_id)


# The newest questions a report of the ones passed on reads.
_REPORTED = 500


@router.get("/fallthroughs")
def fallthroughs(
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    runner: Annotated[QuestionRunner, Depends(_runner)],
    merge: bool = False,
) -> FallthroughReport:
    """The questions the QuerySpec passed on, gathered by why. Editors: it shows other
    members' questions. `merge`: shape names that mean one shape gathered by the model."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    return report(
        questions.list(project_id, _REPORTED),
        merge=(lambda shapes: merge_shapes(shapes, runner.model_client(), runner.model_id))
        if merge
        else None,
    )


@router.get("/questions/{question_id}")
def get_question(
    project_id: str,
    question_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
) -> Question:
    require(projects, project_id, principal.sub, Role.VIEWER)
    question = questions.get(project_id, question_id)
    if question is None or question.asked_by != principal.sub:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")
    return question
