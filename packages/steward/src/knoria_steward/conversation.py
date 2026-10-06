"""One turn of a conversation with the steward, as events the person's screen shows while
it happens: the words as they come, each tool as it is used, each measurement, and the
conversation as recorded once the turn ends.

The conversation is recorded where the API reads it: what people see in the table, the
model's side of the exchange in S3. Accepting or applying a proposal goes through the API.
"""

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, StringConstraints, ValidationError
from strands.types.exceptions import MaxTokensReachedException

from knoria_api import cost_metrics
from knoria_api.access import Role, require
from knoria_api.artifacts import ArtifactStore
from knoria_api.change_store import ChangeRepository
from knoria_api.chat_store import (
    ChatAbout,
    ChatMessage,
    ChatProposal,
    ChatRepository,
    KnowledgeChat,
    load_transcript,
    save_transcript,
)
from knoria_api.document_store import DocumentRepository
from knoria_api.local_time import LOCAL_ZONE
from knoria_api.question_store import Question, QuestionRepository
from knoria_api.repository import ProjectRepository
from knoria_core.bedrock import tokens_of
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.knowledge.steward import Check, MeasureInput
from knoria_core.query.firewall import EVERYTHING
from knoria_core.query.notes import texts
from knoria_steward.agent import steward_agent
from knoria_steward.desk import Desk

log = logging.getLogger(__name__)

STALE = timedelta(minutes=15)
HEARTBEAT = 15.0
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class TurnAbout(BaseModel):
    kind: Literal["question", "document", "concept"]
    id: str


class TurnInput(BaseModel):
    project_id: str
    message: Text
    # Continues this conversation; a new one starts without it.
    chat_id: str | None = None
    # What a new conversation is about.
    about: TurnAbout | None = None


@dataclass
class Services:
    projects: ProjectRepository
    chats: ChatRepository
    changes: ChangeRepository
    documents: DocumentRepository
    questions: QuestionRepository
    artifacts: ArtifactStore
    files: ArtifactStore
    snapshot: Callable[[str, str], KnowledgeSnapshot]
    measurer: Callable[[str, str], Callable[[MeasureInput], Check]]
    model_id: str
    region: str
    # A scripted model, in tests; Bedrock otherwise.
    model: Any = None


def _question_context(question: Question) -> str:
    """What the conversation starts from: the question and how it was read."""
    answer = question.answer
    if answer is None:
        return f"질문: {question.question}"
    spec = answer.spec
    parts = [f"질문: {question.question}", f"지식 v{answer.knowledge_version}로 답함."]
    if spec:
        parts.append("해석(QuerySpec): " + spec.model_dump_json(exclude_defaults=True))
    if answer.notes:
        parts.append("답에 붙은 설명: " + " / ".join(texts(answer.notes)))
    if answer.columns:
        rows = answer.rows[:5]
        parts.append(f"결과: {json.dumps([answer.columns, *rows], ensure_ascii=False)}")
    if answer.message:
        parts.append(f"메시지: {answer.message}")
    return "\n".join(parts)


def _about(services: Services, project_id: str, user: str, about: TurnAbout) -> ChatAbout:
    if about.kind == "question":
        question = services.questions.get(project_id, about.id)
        if question is None or question.asked_by != user:
            raise HTTPException(404, "질문을 찾을 수 없습니다.")
        return ChatAbout(kind="question", id=question.id, title=question.question)
    if about.kind == "concept":
        snapshot = services.snapshot(project_id, user)
        concept = next((c for c in snapshot.concepts if c.name == about.id), None)
        if concept is None:
            raise HTTPException(404, "개념을 찾을 수 없습니다.")
        return ChatAbout(kind="concept", id=concept.name, title=concept.label)
    # Documents describe every table: a member kept to part of the data is not shown
    # one, nor its name, as the API refuses them (require_whole_data).
    if services.projects.scope_of(project_id, user) != EVERYTHING:
        raise HTTPException(403, "데이터 일부만 볼 수 있는 멤버는 문서를 볼 수 없습니다.")
    document = services.documents.get(project_id, about.id)
    if document is None:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    return ChatAbout(kind="document", id=document.id, title=document.name)


def _opening(services: Services, chat: KnowledgeChat) -> str:
    """What the steward is told the conversation is about, before its first turn."""
    about = chat.about
    if about is None:
        return ""
    if about.kind == "question":
        question = services.questions.get(chat.project_id, about.id)
        return _question_context(question) if question else f"질문: {about.title}"
    if about.kind == "concept":
        return (
            f"이 대화는 개념 '{about.title}'({about.id})에서 시작했습니다. 사람은 이 개념을 넓히려 "
            "합니다. look_up concept로 지금 아는 것(어디에 묶였는지, 관계)을 읽고, 문서와 대기 "
            "변경에서 이 개념에 대해 말한 것을 찾아, 더할 수 있는 관계·용어·지표를 근거와 함께 "
            "제안하세요."
        )
    return (
        f"이 대화는 문서 '{about.title}'(id {about.id})에서 시작했습니다. 사람은 이 문서의 "
        "분석과 이 문서에서 온 대기 변경을 검토하려 합니다. 먼저 look_up document로 "
        "읽고, pending_changes로 이 문서와 다른 곳에서 기다리는 것을 함께 보세요."
    )


def _chat(services: Services, request: TurnInput, user: str, now: datetime) -> KnowledgeChat:
    said = ChatMessage(role="user", text=request.message, at=now)
    if request.chat_id:
        chat = services.chats.get(request.project_id, request.chat_id)
        if chat is None or chat.started_by != user:
            raise HTTPException(404, "대화를 찾을 수 없습니다.")
        # A turn that ended without recording itself (the runtime stopped) holds no longer.
        if chat.status == "thinking" and now - chat.updated_at < STALE:
            raise HTTPException(409, "앞의 말에 아직 답하는 중입니다.")
        return chat.model_copy(update={"messages": [*chat.messages, said], "updated_at": now})
    about = _about(services, request.project_id, user, request.about) if request.about else None
    return KnowledgeChat(
        id=f"chat-{now:%Y%m%d%H%M%S%f}-{uuid.uuid4().hex[:6]}",
        project_id=request.project_id,
        started_by=user,
        started_at=now,
        updated_at=now,
        title=(about.title if about else request.message)[:80],
        about=about,
        messages=[said],
    )


async def _beating(events: AsyncIterator[dict], every: float) -> AsyncIterator[dict | None]:
    """The events, with None whenever `every` seconds pass without one: a measurement or a
    long tool call is silent, and CloudFront closes a response that stays silent.

    One task reads the stream to its end: the agent keeps context (its trace) across
    steps, which a new task per step would break."""
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

    async def read() -> None:
        try:
            async for event in events:
                await queue.put(("event", event))
        except Exception as error:
            await queue.put(("error", error))
        else:
            await queue.put(("end", None))

    reader = asyncio.create_task(read())
    try:
        while True:
            try:
                kind, value = await asyncio.wait_for(queue.get(), timeout=every)
            except TimeoutError:
                yield None
                continue
            if kind == "end":
                return
            if kind == "error":
                raise value
            yield value
    finally:
        reader.cancel()


def _failed(chat: KnowledgeChat, error: str) -> KnowledgeChat:
    return chat.model_copy(
        update={"status": "failed", "error": error, "updated_at": datetime.now(UTC)}
    )


def _text(message: dict[str, Any]) -> str:
    return "\n".join(b["text"] for b in message.get("content", []) if "text" in b).strip()


async def turn(services: Services, user: str, payload: dict[str, Any]) -> AsyncIterator[dict]:
    """Answer the person's message; every event is JSON for the screen."""
    try:
        request = TurnInput.model_validate(payload)
        require(services.projects, request.project_id, user, Role.VIEWER)
        now = datetime.now(UTC)
        chat = _chat(services, request, user, now)
    except ValidationError as error:
        yield {"type": "error", "message": str(error)[:500]}
        return
    except HTTPException as error:
        yield {"type": "error", "message": error.detail, "status": error.status_code}
        return

    thinking = chat.model_copy(update={"status": "thinking", "error": ""})
    services.chats.put(thinking)
    yield {"type": "chat", "chat": thinking.model_dump(mode="json")}
    try:
        # The words its person taught and still waits for review count here too.
        snapshot = services.snapshot(chat.project_id, user)
        desk = Desk(
            project_id=chat.project_id,
            user=user,
            snapshot=snapshot,
            changes=services.changes,
            documents=services.documents,
            artifacts=services.artifacts,
            files=services.files,
            measurer=services.measurer(chat.project_id, user),
            whole=services.projects.scope_of(chat.project_id, user) == EVERYTHING,
        )
        transcript = load_transcript(services.artifacts, chat)
        message = request.message
        if not transcript and (opening := _opening(services, chat)):
            message = f"{opening}\n\n사용자: {message}"
        agent = steward_agent(
            desk,
            model_id=services.model_id,
            region=services.region,
            today=datetime.now(LOCAL_ZONE).date(),
            source=f"chat:{chat.id}",
            messages=transcript,
            model=services.model,
        )
        told: set[str] = set()
        shown = 0
        async for event in _beating(agent.stream_async(message), HEARTBEAT):
            if event is None:
                yield {"type": "working"}
                continue
            if text := event.get("data"):
                yield {"type": "text", "text": text}
            use = event.get("current_tool_use") or {}
            if use.get("toolUseId") and use["toolUseId"] not in told:
                told.add(use["toolUseId"])
                yield {"type": "tool", "name": use.get("name", "")}
            while shown < len(desk.checks):
                yield {"type": "check", "check": desk.checks[shown].model_dump(mode="json")}
                shown += 1
        save_transcript(services.artifacts, chat, agent.messages)
        # What the turn cost, every model call of it: one line of the Knoria metrics.
        cost_metrics.question(
            tokens_of(dict(agent.event_loop_metrics.accumulated_usage)), engine="steward"
        )
        last = next((m for m in reversed(agent.messages) if m["role"] == "assistant"), {})
        proposal = desk.proposal
        reply = ChatMessage(
            role="assistant",
            text=_text(last),
            at=datetime.now(UTC),
            checks=desk.checks,
            proposal=ChatProposal(**proposal.model_dump()) if proposal else None,
            questions=desk.questions,
        )
        answered = chat.model_copy(
            update={
                "status": "idle",
                "messages": [*chat.messages, reply],
                "knowledge_version": snapshot.version,
                "updated_at": datetime.now(UTC),
            }
        )
    except MaxTokensReachedException:
        log.exception("steward turn ran out of room")
        answered = _failed(chat, "답이 너무 길어져 멈췄습니다. 범위를 좁혀 다시 물어 주세요.")
    except Exception as error:
        log.exception("steward turn failed")
        answered = _failed(chat, f"{type(error).__name__}: {error}"[:1000])
    services.chats.put(answered)
    yield {"type": "done", "chat": answered.model_dump(mode="json")}
