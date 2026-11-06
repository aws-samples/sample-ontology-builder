"""First-party chat uses MCP; underlying question routes remain the service boundary.

Only conversational operations are forwarded. Knowledge approval, uploads, evaluations
and other editorial screens keep their existing, separately authorized API routes.
"""

import logging
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from mcp_contract.client import ProjectClient
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from application.questions.answer_wording import AnswerWording
from application.questions.question_intake import ClarificationReply, QuestionInput
from application.questions.question_store import Question
from core.response_language import ResponseLanguage
from knoria_api.auth import CurrentPrincipal
from knoria_api.mcp_bridge import project_client
from knoria_api.questions import ConversationList, QuestionList, QuestionOptions

router = APIRouter(prefix="/projects/{project_id}/chat", tags=["chat"])


async def connection(
    project_id: str, request: Request, principal: CurrentPrincipal
) -> AsyncIterator[ProjectClient]:
    async with project_client(request.app, principal, project_id) as client:
        yield client


Chat = Annotated[ProjectClient, Depends(connection)]


@router.get("/conversations")
async def conversations(client: Chat) -> ConversationList:
    return ConversationList.model_validate(await client.data("conversations"))


@router.get("/conversations/{conversation_id}/questions", response_model=QuestionList)
async def history(conversation_id: str, client: Chat) -> JSONResponse:
    return JSONResponse(await client.data("conversation", conversation_id))


@router.get("/question-options")
async def options(client: Chat) -> QuestionOptions:
    return QuestionOptions.model_validate(await client.data("question_options"))


@router.get("/questions/{question_id}", response_model=Question)
async def question(question_id: str, client: Chat) -> JSONResponse:
    # MCP data is the canonical API's scoped public JSON, verified by its digest.
    # Reconstructing Question would discard computed fields such as revision;
    # assigning that public revision to its private CAS token is not necessary.
    return JSONResponse(await client.data("question", question_id))


@router.post("/questions", status_code=202, response_model=Question)
async def ask(body: QuestionInput, client: Chat) -> JSONResponse:
    return JSONResponse(await client.ask(body), status_code=202)


@router.post("/questions/{question_id}/reply", status_code=202, response_model=Question)
async def reply(question_id: str, body: ClarificationReply, client: Chat) -> JSONResponse:
    return JSONResponse(await client.reply(question_id, body), status_code=202)


@router.post("/questions/{question_id}/cancel", response_model=Question)
async def cancel(question_id: str, client: Chat) -> JSONResponse:
    return JSONResponse(await client.cancel(question_id))


class WordingRequest(BaseModel):
    language: ResponseLanguage


@router.post("/questions/{question_id}/wording")
async def wording(
    question_id: str, body: WordingRequest, request: Request, client: Chat
) -> AnswerWording:
    if not request.app.state.answer_translation_enabled:
        raise HTTPException(404, "Answer translation is not enabled")
    # Read through MCP again before cache/model access: ownership and current source
    # permissions apply even when this answer's wording was translated before.
    question = Question.model_validate(await client.data("question", question_id))
    if question.withheld:
        raise HTTPException(403, "Answer is no longer available within your access scope")
    if question.status not in {"answered", "chat"} or question.answer is None:
        raise HTTPException(409, "Answer is not ready for translation")
    try:
        return await run_in_threadpool(request.app.state.answer_translator, question, body.language)
    except Exception as error:
        logging.getLogger(__name__).exception("answer.wording_failed question=%s", question_id)
        raise HTTPException(503, "Answer translation is temporarily unavailable") from error
