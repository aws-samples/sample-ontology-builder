"""The same allowlisted service API behind remote MCP and the first-party MCP client.

The internal client is created after authentication, bound to a user and project for one
request/stream. It carries no bearer token and is never published as an unauthenticated
HTTP endpoint. The underlying question routes still own intake, admission and dispatch.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.routing import APIRoute
from mcp.client import Client

from adapters.execution.mcp.api import KnoriaApi
from adapters.execution.mcp.client import ProjectClient
from adapters.execution.mcp.server import build_server
from knoria_api import documents, knowledge, projects, question_progress, questions
from knoria_api.auth import Principal, current_principal

ENDPOINTS = (
    projects.list_projects,
    knowledge.active_knowledge,
    knowledge.list_versions,
    knowledge.knowledge_version,
    documents.list_documents,
    documents.get_document,
    documents.list_segments,
    documents.get_analysis,
    questions.ask,
    questions.reply,
    questions.get_question,
    questions.cancel,
    questions.list_conversations,
    questions.conversation_questions,
    questions.question_options,
    question_progress.get_progress,
)


def private_api(
    api: FastAPI, principal: Callable[[], Awaitable[Principal]], project_id: str | None = None
) -> FastAPI:
    private = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    private.state = api.state
    private.exception_handlers.update(api.exception_handlers)
    private.dependency_overrides[current_principal] = principal

    async def selected_project(project_id: str) -> None:
        if project_id != selected:
            raise HTTPException(403, "선택한 프로젝트에서만 사용할 수 있습니다.")

    selected = project_id
    for router in (
        projects.router,
        knowledge.router,
        documents.router,
        questions.router,
        question_progress.router,
    ):
        private.include_router(
            APIRouter(
                routes=[
                    route
                    for route in router.routes
                    if isinstance(route, APIRoute) and route.endpoint in ENDPOINTS
                ],
            ),
            dependencies=[Depends(selected_project)] if selected is not None else [],
        )
    return private


@asynccontextmanager
async def project_client(
    api: FastAPI, principal: Principal, project_id: str
) -> AsyncIterator[ProjectClient]:
    async def authenticated() -> Principal:
        return principal

    internal = private_api(api, authenticated, project_id)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=internal, raise_app_exceptions=False),
        base_url="http://knoria.internal",
        follow_redirects=False,
    ) as api_client:
        # Actual SDK client: tool validation, errors and resources are shared with HTTP MCP.
        # No cache may outlive a scope change; no elicitation may replay a mutating call.
        server = build_server(KnoriaApi(api_client), wait_s=0)
        failure: BaseException | None = None
        async with Client(server, cache=None, input_required_max_rounds=0) as client:
            try:
                yield ProjectClient(client, project_id)
            except BaseException as error:
                # Close normally before propagating a caller's refusal: the SDK's task
                # group otherwise wraps a 403/409/429 in an ExceptionGroup (HTTP 500).
                failure = error
        if failure is not None:
            raise failure
