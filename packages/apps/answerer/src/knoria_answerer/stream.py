"""The first-party chatbot: an MCP client emitting the existing UI event contract.

MCP owns intake and worker dispatch. This process observes durable progress and reads
the complete scoped result; it does not run a second answer loop. Closing the stream
closes this observer only. Reconnecting reads the same question, never resubmits it.
"""

import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any, Literal, Self

from fastapi import FastAPI
from mcp_contract.client import McpCallError, ProjectClient
from pydantic import BaseModel, ValidationError, model_validator

from application.questions.question_intake import ClarificationReply, ModelId, QuestionInput
from application.questions.question_store import Question
from core.response_language import ResponseLanguage
from knoria_api.auth import Principal
from knoria_api.mcp_bridge import project_client
from knoria_api.streaming import HEARTBEAT, beating

log = logging.getLogger(__name__)
INVALID = "answerer.invalid"
REFUSED = "answerer.refused"
FAILED = "answerer.failed"


def _idle() -> Callable[[], None]:
    return lambda: None


@dataclass
class Services:
    api: FastAPI
    busy: Callable[[], Callable[[], None]] = _idle
    heartbeat: float = HEARTBEAT
    poll_seconds: float = 0.5


class AskInput(BaseModel):
    """A question (every field of intake's QuestionInput) or a reply (ClarificationReply)."""

    response_language: ResponseLanguage | None = None

    project_id: str
    question: str | None = None
    conversation_id: str | None = None
    reply_to: str | None = None
    reply: ClarificationReply | None = None
    model_id: ModelId | None = None

    @model_validator(mode="after")
    def _one_of(self) -> Self:
        if (self.question is None) == (self.reply_to is None):
            raise ValueError("question or reply_to, one of them")
        if self.reply_to is not None and self.reply is None:
            raise ValueError("reply_to needs its reply")
        if self.reply_to is None:
            self.question = self.asked().question
        return self

    def asked(self) -> QuestionInput:
        return QuestionInput.model_validate(
            self.model_dump(include=set(QuestionInput.model_fields))
        )

    def replied(self) -> ClarificationReply:
        assert self.reply is not None
        return self.reply.model_copy(
            update={
                **({"model_id": self.model_id} if self.model_id is not None else {}),
                **(
                    {"response_language": self.response_language}
                    if self.response_language is not None
                    else {}
                ),
            }
        )


class CancelInput(BaseModel):
    action: Literal["cancel"]
    project_id: str
    question_id: str


def _receipt(question: dict[str, Any]) -> dict[str, Any]:
    """Accepted carries intake metadata. Data is emitted only by the final scoped read.

    A very fast worker may already have finished when MCP returns the ID. Publishing its
    result in accepted would expose it before the stream's final permission check and
    would make a single turn display its result twice.
    """
    if question["status"] == "chat":
        return question
    fields = (
        "id",
        "project_id",
        "conversation_id",
        "question",
        "asked_by",
        "asked_at",
        "term_answer",
        "model_id",
        "withheld",
    )
    return Question.model_validate(
        {name: question[name] for name in fields if name in question} | {"status": "running"}
    ).model_dump(mode="json")


async def _progress(
    client: ProjectClient, question_id: str, poll_seconds: float
) -> AsyncIterator[dict[str, Any]]:
    sequence = 0
    async with client.watch("question", question_id, poll_seconds) as changes:
        while True:
            progress = await client.data("question_progress", question_id)
            if progress.get("withheld"):
                return
            for event in progress["events"]:
                if event["sequence"] > sequence:
                    sequence = event["sequence"]
                    yield {
                        "type": "stage",
                        "stage": event["stage"],
                        "step": event["step"],
                        "tried": event["tried"],
                    }
            if progress["status"] != "running":
                return
            await changes.wait()


async def _events(
    services: Services, user: str, payload: dict[str, Any]
) -> AsyncIterator[dict[str, Any]]:
    question_id = ""
    try:
        if payload.get("action") == "cancel":
            cancel = CancelInput.model_validate(payload)
            async with project_client(
                services.api, Principal(user, user), cancel.project_id
            ) as client:
                question = await client.cancel(cancel.question_id)
                yield {"type": "cancelled", "question_id": question["id"], "question": question}
                yield {"type": "done", "question_id": question["id"]}
            return
        request = AskInput.model_validate(payload)
        async with project_client(
            services.api, Principal(user, user), request.project_id
        ) as client:
            if request.reply_to is not None and request.reply is not None:
                question = await client.reply(request.reply_to, request.replied())
                requested_model = request.model_id or request.reply.model_id
            else:
                question = await client.ask(request.asked())
                requested_model = request.model_id
            question_id = question["id"]
            yield {
                "type": "accepted",
                "question_id": question_id,
                "question": _receipt(question),
                "model_id": question.get("model_id", ""),
                "model_fell_back": bool(
                    requested_model and requested_model != question.get("model_id")
                ),
            }
            # Replay even when a fast worker finished before accepted was sent.
            async for event in _progress(client, question_id, services.poll_seconds):
                yield event
            stored = await client.data("question", question_id)
            answer = stored.get("answer")
            if answer and answer.get("message"):
                yield {"type": "text", "text": answer["message"]}
            yield {
                "type": "answer",
                "question_id": question_id,
                "answer": answer,
                "question": stored,
            }
            yield {"type": "done", "question_id": question_id}
    except ValidationError:
        yield {
            "type": "error",
            "code": INVALID,
            "status": 422,
            "message": "질문 또는 되묻기 응답을 확인해 주세요.",
        }
    except McpCallError as error:
        yield {
            "type": "error",
            "code": REFUSED if error.status < 500 else FAILED,
            "message": error.detail,
            "status": error.status,
            **({"question_id": question_id} if question_id else {}),
        }
    except Exception:
        log.exception("answerer.mcp_failed question=%s", question_id)
        yield {
            "type": "error",
            "code": FAILED,
            "status": 502,
            "message": "응답 연결이 끊겼습니다. 대화 이력에서 진행 상태를 확인해 주세요.",
            **({"question_id": question_id} if question_id else {}),
        }


async def ask(
    services: Services, user: str, payload: dict[str, Any]
) -> AsyncIterator[dict[str, Any]]:
    ended = services.busy()
    try:
        # One reader task owns the SDK context throughout, including cancellation.
        async for event in beating(_events(services, user, payload), services.heartbeat):
            yield {"type": "working"} if event is None else event
    finally:
        ended()
