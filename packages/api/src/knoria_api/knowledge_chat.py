"""Talking knowledge through with the steward: a conversation that ends in proposed changes.

A turn takes several model calls and measurements, longer than a request may last, so
posting a message records it and starts the worker; the client polls the conversation.
An accepted proposal becomes a pending change set like any other, applied with others
as one version after review.
"""

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Protocol

import boto3
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StringConstraints

from knoria_api.access import Role, require
from knoria_api.artifacts import ArtifactStore
from knoria_api.auth import CurrentPrincipal
from knoria_api.change_store import ChangeRepository, new_change_set
from knoria_api.chat_store import (
    ChatAbout,
    ChatMessage,
    ChatProposal,
    ChatRepository,
    KnowledgeChat,
    load_transcript,
    save_transcript,
)
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.question_store import Question, QuestionRepository
from knoria_api.questions import LOCAL_ZONE, QuestionRunner
from knoria_core.knowledge.steward import converse

router = APIRouter(prefix="/projects/{project_id}/knowledge/chats", tags=["knowledge"])


def _about(question: Question) -> str:
    """What the conversation starts from, for the steward: the question and how it was read."""
    answer = question.answer
    if answer is None:
        return f"질문: {question.question}"
    spec = answer.spec
    parts = [f"질문: {question.question}", f"지식 v{answer.knowledge_version}로 답함."]
    if spec:
        parts.append("해석(QuerySpec): " + spec.model_dump_json(exclude_defaults=True))
    if answer.notes:
        parts.append("답에 붙은 설명: " + " / ".join(answer.notes))
    if answer.columns:
        rows = answer.rows[:5]
        parts.append(f"결과: {json.dumps([answer.columns, *rows], ensure_ascii=False)}")
    if answer.message:
        parts.append(f"메시지: {answer.message}")
    return "\n".join(parts)


@dataclass
class ChatRunner:
    """Answers a conversation's newest message, in the worker (or inline, locally)."""

    chats: ChatRepository
    artifacts: ArtifactStore
    questions: QuestionRunner

    def run(self, event: dict[str, Any]) -> dict[str, Any]:
        chat = self.chats.get(event["project_id"], event["chat_id"])
        if chat is None:
            raise LookupError(f"chat {event['chat_id']} not found")
        try:
            answered = self._answer(chat)
        except Exception as error:
            # Recorded, not raised: a retried turn would measure and propose twice.
            answered = chat.model_copy(update={"status": "failed", "error": str(error)[:1000]})
        self.chats.put(answered.model_copy(update={"updated_at": datetime.now(UTC)}))
        return {"status": answered.status}

    def _answer(self, chat: KnowledgeChat) -> KnowledgeChat:
        message = chat.messages[-1].text
        transcript = load_transcript(self.artifacts, chat)
        if not transcript and chat.about:
            question = self.questions.questions.get(chat.project_id, chat.about.question_id)
            if question:
                message = f"{_about(question)}\n\n사용자: {message}"
        # The words its person taught and still waits for review count here too.
        snapshot = self.questions.snapshot(chat.project_id, chat.started_by)
        turn = converse(
            snapshot,
            transcript,
            message,
            client=self.questions.model_client(),
            model_id=self.questions.model_id,
            run_sql=self.questions.sql_runner(chat.project_id, snapshot),
            today=datetime.now(LOCAL_ZONE).date(),
            author=chat.started_by,
            source=f"chat:{chat.id}",
        )
        save_transcript(self.artifacts, chat, turn.transcript)
        reply = ChatMessage(
            role="assistant",
            text=turn.text,
            at=datetime.now(UTC),
            checks=turn.checks,
            proposal=(
                ChatProposal(summary=turn.proposal.summary, changes=turn.proposal.changes)
                if turn.proposal
                else None
            ),
        )
        return chat.model_copy(
            update={
                "status": "idle",
                "error": "",
                "messages": [*chat.messages, reply],
                "knowledge_version": snapshot.version,
            }
        )


class ChatStarter(Protocol):
    def start(self, chat: KnowledgeChat) -> None: ...


class LambdaChatStarter:
    def __init__(self, function_name: str) -> None:
        self._name = function_name
        self._lambda = boto3.client("lambda")

    def start(self, chat: KnowledgeChat) -> None:
        self._lambda.invoke(
            FunctionName=self._name,
            InvocationType="Event",
            Payload=json.dumps(
                {"action": "steward", "project_id": chat.project_id, "chat_id": chat.id}
            ),
        )


class InlineChatStarter:
    """Answers before returning. Local development and tests."""

    def __init__(self, runner: ChatRunner) -> None:
        self._runner = runner

    def start(self, chat: KnowledgeChat) -> None:
        self._runner.run({"project_id": chat.project_id, "chat_id": chat.id})


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class ChatStart(BaseModel):
    message: Text
    # The answer the conversation is about, if it starts from one.
    question_id: str | None = None


class ChatReply(BaseModel):
    message: Text


class ChatList(BaseModel):
    chats: list[KnowledgeChat]


def _chats(request: Request) -> ChatRepository:
    return request.app.state.knowledge_chats


def _starter(request: Request) -> ChatStarter:
    return request.app.state.chat_starter


def _questions(request: Request) -> QuestionRepository:
    return request.app.state.questions


def _changes(request: Request) -> ChangeRepository:
    return request.app.state.knowledge_changes


Chats = Annotated[ChatRepository, Depends(_chats)]
Starter = Annotated[ChatStarter, Depends(_starter)]
Questions = Annotated[QuestionRepository, Depends(_questions)]
Changes = Annotated[ChangeRepository, Depends(_changes)]


def _mine(chats: ChatRepository, project_id: str, chat_id: str, user: str) -> KnowledgeChat:
    chat = chats.get(project_id, chat_id)
    if chat is None or chat.started_by != user:
        raise HTTPException(404, "대화를 찾을 수 없습니다.")
    return chat


def _start(chats: ChatRepository, starter: ChatStarter, chat: KnowledgeChat) -> KnowledgeChat:
    thinking = chat.model_copy(update={"status": "thinking", "error": ""})
    chats.put(thinking)
    starter.start(thinking)
    return chats.get(chat.project_id, chat.id) or thinking


@router.get("")
def list_chats(
    project_id: str, principal: CurrentPrincipal, projects: ProjectRepo, chats: Chats
) -> ChatList:
    require(projects, project_id, principal.sub, Role.VIEWER)
    return ChatList(chats=chats.list(project_id, principal.sub))


@router.post("", status_code=202)
def start_chat(
    project_id: str,
    body: ChatStart,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    chats: Chats,
    questions: Questions,
    starter: Starter,
) -> KnowledgeChat:
    """A conversation with the steward, about an answer or about anything in the knowledge."""
    require(projects, project_id, principal.sub, Role.VIEWER)
    about = None
    if body.question_id:
        question = questions.get(project_id, body.question_id)
        if question is None or question.asked_by != principal.sub:
            raise HTTPException(404, "질문을 찾을 수 없습니다.")
        spec = question.answer.spec if question.answer else None
        about = ChatAbout(
            question_id=question.id,
            question=question.question,
            reading=spec.reason if spec else "",
        )
    now = datetime.now(UTC)
    chat = KnowledgeChat(
        id=f"chat-{now:%Y%m%d%H%M%S%f}-{uuid.uuid4().hex[:6]}",
        project_id=project_id,
        started_by=principal.sub,
        started_at=now,
        updated_at=now,
        title=(about.question if about else body.message)[:80],
        about=about,
        messages=[ChatMessage(role="user", text=body.message, at=now)],
    )
    return _start(chats, starter, chat)


@router.get("/{chat_id}")
def get_chat(
    project_id: str, chat_id: str, principal: CurrentPrincipal, projects: ProjectRepo, chats: Chats
) -> KnowledgeChat:
    require(projects, project_id, principal.sub, Role.VIEWER)
    return _mine(chats, project_id, chat_id, principal.sub)


@router.post("/{chat_id}/messages", status_code=202)
def send_message(
    project_id: str,
    chat_id: str,
    body: ChatReply,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    chats: Chats,
    starter: Starter,
) -> KnowledgeChat:
    require(projects, project_id, principal.sub, Role.VIEWER)
    chat = _mine(chats, project_id, chat_id, principal.sub)
    if chat.status == "thinking":
        raise HTTPException(409, "앞의 말에 아직 답하는 중입니다.")
    now = datetime.now(UTC)
    said = ChatMessage(role="user", text=body.message, at=now)
    return _start(
        chats,
        starter,
        chat.model_copy(update={"messages": [*chat.messages, said], "updated_at": now}),
    )


@router.post("/{chat_id}/messages/{index}/accept")
def accept_proposal(
    project_id: str,
    chat_id: str,
    index: int,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    chats: Chats,
    changes: Changes,
) -> KnowledgeChat:
    """The steward's proposal becomes a pending change set: reviewed and applied with others."""
    require(projects, project_id, principal.sub, Role.VIEWER)
    chat = _mine(chats, project_id, chat_id, principal.sub)
    if not 0 <= index < len(chat.messages) or chat.messages[index].proposal is None:
        raise HTTPException(404, "제안을 찾을 수 없습니다.")
    message = chat.messages[index]
    proposal = message.proposal
    if proposal.change_id:
        return chat
    change = new_change_set(
        project_id,
        proposal.changes,
        title=f"지식 담당과의 대화: {proposal.summary}"[:120],
        author=principal.sub,
        base_version=chat.knowledge_version or 0,
        origin=f"chat:{chat.id}",
    )
    changes.put(change)
    accepted = message.model_copy(
        update={"proposal": proposal.model_copy(update={"change_id": change.id})}
    )
    updated = chat.model_copy(
        update={
            "messages": [*chat.messages[:index], accepted, *chat.messages[index + 1 :]],
            "updated_at": datetime.now(UTC),
        }
    )
    chats.put(updated)
    return updated
