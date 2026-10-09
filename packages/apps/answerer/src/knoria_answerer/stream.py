"""A data question answered while its person watches: taken in as the API takes it
(question_intake), answered by the worker's own answer loop (QuestionRunner.run) here,
each step streamed as it happens, the answer kept where the API reads it.

The events, each JSON for the screen, in this order:
- accepted: the question recorded (its id, and the question as the API returns it), and
  the model it is answered with (model_id; model_fell_back: the one asked for is not
  among the choices, so the default answers it);
- stage: the path now trying, its step and the paths tried before it, as the progress
  card shows them, each time they change;
- working: nothing new for a while (CloudFront closes a silent response);
- text: what the answer says in words (a reply, a question asked back, a refusal);
- answer: the question as stored, its answer in it (what GET returns), and the answer;
- done: the stream ends.
An error event, coded, ends a stream that could not take the question in or lost it.

A stop is asked for in a payload of its own ({"action": "cancel", "project_id",
"question_id"}): recorded on the question (question_intake.cancel_question), which its
answer loop reads at its next path or query; answered with a cancelled event (the
question as it is then) and done. A stream that closes stops nothing: the answer, begun,
runs to its end (_begun).
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any, Literal, Self

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError, model_validator

from application.knowledge.knowledge_store import KnowledgeRepository
from application.projects.repository import ProjectRepository
from application.questions.answer_scope import within_scope
from application.questions.question_intake import (
    ClarificationReply,
    ModelId,
    QuestionInput,
    asked,
    cancel_question,
    replied,
)
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import (
    ConversationRepository,
    Question,
    QuestionRepository,
)
from application.refusals import Refused
from knoria_api.streaming import HEARTBEAT, beating

log = logging.getLogger(__name__)

# The codes an error event carries: the request not read, refused (not a member, no
# knowledge yet, a reply to nothing asked back), or the answer lost while it ran.
INVALID = "answerer.invalid"
REFUSED = "answerer.refused"
FAILED = "answerer.failed"


def _idle() -> Callable[[], None]:
    return lambda: None


@dataclass
class Services:
    projects: ProjectRepository
    knowledge: KnowledgeRepository
    conversations: ConversationRepository
    questions: QuestionRepository
    runner: QuestionRunner
    # Said when an answer begins, the call it returns when it ends: AgentCore keeps a
    # session busy while one runs, though its stream has closed.
    busy: Callable[[], Callable[[], None]] = _idle
    # Seconds of silence after which the stream says it is still working.
    heartbeat: float = HEARTBEAT
    # Whether a person may stop a question while it runs (Settings.stop_questions).
    stop_questions: bool = False


class AskInput(BaseModel):
    """A question asked (`question`, in `conversation_id` or a new conversation), or a
    question asked back answered (`reply_to`, with `reply`)."""

    project_id: str
    question: str | None = None
    conversation_id: str | None = None
    reply_to: str | None = None
    reply: ClarificationReply | None = None
    # The model its asker picked (QuestionRunner.choices); none, or one not listed: the
    # default (a reply: the one its question was asked with).
    model_id: ModelId | None = None

    @model_validator(mode="after")
    def _one_of(self) -> Self:
        if (self.question is None) == (self.reply_to is None):
            raise ValueError("question or reply_to, one of them")
        if self.reply_to is not None and self.reply is None:
            raise ValueError("reply_to needs its reply")
        return self


class CancelInput(BaseModel):
    """A stop asked for: the question, by its id, in its project."""

    action: Literal["cancel"]
    project_id: str
    question_id: str


def _taken_in(services: Services, request: AskInput, user: str, model_id: str) -> Question:
    if request.reply_to is not None and request.reply is not None:
        return replied(
            services.projects,
            services.conversations,
            services.questions,
            request.project_id,
            request.reply_to,
            user,
            request.reply,
            model_id,
        )
    return asked(
        services.projects,
        services.knowledge,
        services.conversations,
        services.questions,
        request.project_id,
        user,
        QuestionInput.model_validate(
            {"question": request.question, "conversation_id": request.conversation_id}
        ),
        model_id,
    )


def _seen_now(services: Services, user: str, question: Question) -> Question:
    """The question as stored now, as `user` may see it: held to their scope as it is
    (answer_scope), as the API serves it."""
    stored = services.questions.get(question.project_id, question.id) or question
    return within_scope(stored, services.projects.scope_of(question.project_id, user))


def _shown(question: Question) -> dict[str, Any]:
    """The question as the API returns it."""
    return question.model_dump(mode="json")


# Answers under way, held so that one whose stream closed is answered to its end.
_ANSWERING: set[asyncio.Task[dict[str, Any]]] = set()


def _begun(
    services: Services, question: Question
) -> tuple[asyncio.Task[dict[str, Any]], asyncio.Queue[dict[str, Any] | None]]:
    """The answer loop started in a thread of its own, held apart from the stream: once
    begun, the answer is run and kept whether or not anyone reads its steps. Begun before
    the question is said accepted, so a stream closed on that first event still answers."""
    loop = asyncio.get_running_loop()
    steps: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    def watch(live: dict[str, Any]) -> None:
        loop.call_soon_threadsafe(steps.put_nowait, {"type": "stage", **live})

    ended = services.busy()

    async def answer() -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                services.runner.run,
                {"project_id": question.project_id, "question_id": question.id},
                watch,
            )
        finally:
            steps.put_nowait(None)
            ended()

    task = asyncio.create_task(answer())
    _ANSWERING.add(task)
    task.add_done_callback(_ANSWERING.discard)
    return task, steps


async def _answering(
    task: asyncio.Task[dict[str, Any]], steps: asyncio.Queue[dict[str, Any] | None]
) -> AsyncIterator[dict[str, Any]]:
    """A begun answer's steps, as stage events, until it ends."""
    while (step := await steps.get()) is not None:
        yield step
    # Shielded: a stream closed while it ends leaves the answer running to its end.
    await asyncio.shield(task)


async def ask(
    services: Services, user: str, payload: dict[str, Any]
) -> AsyncIterator[dict[str, Any]]:
    """Take the person's question in and answer it, or stop one (`action` cancel); every
    event is JSON for the screen."""
    if payload.get("action") == "cancel":
        async for said in _cancel(services, user, payload):
            yield said
        return
    fell_back = False
    try:
        request = AskInput.model_validate(payload)
        if request.model_id or request.reply_to is None:
            picked = services.runner.pick(request.model_id)
            model_id, fell_back = picked.model_id, picked.fell_back
        else:
            model_id = ""  # a reply: its question's model
        question = await asyncio.to_thread(_taken_in, services, request, user, model_id)
    except ValidationError as error:
        yield {"type": "error", "code": INVALID, "message": str(error)[:500], "status": 422}
        return
    except (HTTPException, Refused) as error:
        yield {
            "type": "error",
            "code": REFUSED,
            "message": error.detail,
            "status": error.status_code,
        }
        return
    begun = _begun(services, question) if question.status == "running" else None
    if fell_back:
        log.info("answerer.model_fell_back question=%s", question.id)
    yield {
        "type": "accepted",
        "question_id": question.id,
        "question": _shown(question),
        "model_id": question.model_id,
        "model_fell_back": fell_back,
    }
    if begun is not None:
        try:
            async for event in beating(_answering(*begun), services.heartbeat):
                yield {"type": "working"} if event is None else event
        except Exception as error:
            log.exception("answerer.answer_failed question=%s", question.id)
            yield {
                "type": "error",
                "code": FAILED,
                "message": f"{type(error).__name__}: {error}"[:1000],
                "status": 500,
                "question_id": question.id,
            }
            return
    stored = await asyncio.to_thread(_seen_now, services, user, question)
    found = stored.answer
    if found is not None and found.message:
        yield {"type": "text", "text": found.message}
    yield {
        "type": "answer",
        "question_id": stored.id,
        "answer": found.model_dump(mode="json") if found is not None else None,
        "question": _shown(stored),
    }
    yield {"type": "done", "question_id": stored.id}


async def _cancel(
    services: Services, user: str, payload: dict[str, Any]
) -> AsyncIterator[dict[str, Any]]:
    """A stop recorded on the question its payload names (cancel_question)."""
    try:
        request = CancelInput.model_validate(payload)
        if not services.stop_questions:
            raise HTTPException(409, "질문 중지가 아직 켜지지 않았습니다.")
        question = await asyncio.to_thread(
            cancel_question,
            services.projects,
            services.questions,
            request.project_id,
            request.question_id,
            user,
        )
    except ValidationError as error:
        yield {"type": "error", "code": INVALID, "message": str(error)[:500], "status": 422}
        return
    except (HTTPException, Refused) as error:
        yield {
            "type": "error",
            "code": REFUSED,
            "message": error.detail,
            "status": error.status_code,
        }
        return
    seen = within_scope(question, services.projects.scope_of(question.project_id, user))
    yield {"type": "cancelled", "question_id": question.id, "question": _shown(seen)}
    yield {"type": "done", "question_id": question.id}
