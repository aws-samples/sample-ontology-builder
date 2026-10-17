"""First-party chat uses MCP; underlying question routes remain the service boundary.

Only conversational operations are forwarded. Knowledge approval, uploads, evaluations
and other editorial screens keep their existing, separately authorized API routes.
"""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from mcp_contract.client import ProjectClient

from application.questions.question_intake import ClarificationReply, QuestionInput
from application.questions.question_store import Question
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


@router.get("/conversations/{conversation_id}/questions")
async def history(conversation_id: str, client: Chat) -> QuestionList:
    return QuestionList.model_validate(await client.data("conversation", conversation_id))


@router.get("/question-options")
async def options(
    project_id: str, request: Request, principal: CurrentPrincipal, client: Chat
) -> QuestionOptions:
    from knoria_api.chat_capabilities import project_agent_enabled

    result = QuestionOptions.model_validate(await client.data("question_options"))
    return result.model_copy(
        update={
            "agent_chat": project_agent_enabled(request.app, project_id, principal.sub),
        }
    )


@router.get("/questions/{question_id}")
async def question(question_id: str, client: Chat) -> Question:
    return Question.model_validate(await client.data("question", question_id))


@router.post("/questions", status_code=202)
async def ask(body: QuestionInput, client: Chat) -> Question:
    return Question.model_validate(await client.ask(body))


@router.post("/questions/{question_id}/reply", status_code=202)
async def reply(question_id: str, body: ClarificationReply, client: Chat) -> Question:
    return Question.model_validate(await client.reply(question_id, body))


@router.post("/questions/{question_id}/cancel")
async def cancel(question_id: str, client: Chat) -> Question:
    return Question.model_validate(await client.cancel(question_id))
