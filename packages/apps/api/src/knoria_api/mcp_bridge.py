"""The same allowlisted service API behind remote MCP and the first-party MCP client.

The internal client is created after authentication, bound to a user and project for one
request/stream. It carries no bearer token and is never published as an unauthenticated
HTTP endpoint. The underlying question routes still own intake, admission and dispatch.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import cast

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.routing import APIRoute
from mcp.client import Client
from mcp_contract.api import KnoriaApi
from mcp_contract.client import ProjectClient
from mcp_contract.server import build_server

from application.observing import polling_watch
from knoria_api import (
    agent_intake,
    document_collections,
    documents,
    knowledge,
    knowledge_decisions,
    project_graph,
    projects,
    question_progress,
    questions,
    source_context,
)
from knoria_api.auth import Principal, current_principal
from knoria_api.realtime import Runtime

ENDPOINTS = (
    projects.list_projects,
    knowledge.knowledge_pages,
    knowledge.list_versions,
    knowledge_decisions.pending_definitions,
    project_graph.graph,
    project_graph.document_connections,
    project_graph.data_connections,
    source_context.effective,
    documents.list_documents,
    document_collections.list_collections,
    document_collections.read,
    document_collections.records,
    documents.search_document_meanings,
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
    api: FastAPI,
    principal: Callable[[], Awaitable[Principal]],
    project_id: str | None = None,
    agent: agent_intake.AgentBinding | None = None,
) -> FastAPI:
    private = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    private.state = api.state
    private.exception_handlers.update(api.exception_handlers)
    private.dependency_overrides[current_principal] = principal
    if agent is not None:
        private.dependency_overrides[agent_intake.binding] = lambda: agent
        # One scope per tool call: the turn's, as it records it (agent_intake.TurnScoped).
        private.dependency_overrides[projects.repository] = agent.projects

    async def selected_project(project_id: str) -> None:
        if project_id != selected:
            raise HTTPException(403, "선택한 프로젝트에서만 사용할 수 있습니다.")

    selected = project_id
    for router in (
        projects.router,
        knowledge.router,
        knowledge_decisions.router,
        project_graph.router,
        source_context.router,
        documents.router,
        document_collections.router,
        questions.router,
        question_progress.router,
        *([agent_intake.router] if agent is not None else []),
    ):
        private.include_router(
            APIRouter(
                routes=[
                    route
                    for route in router.routes
                    if isinstance(route, APIRoute)
                    and (
                        (
                            route.endpoint in ENDPOINTS
                            and not (
                                agent is not None
                                and route.endpoint in (questions.ask, questions.reply)
                            )
                        )
                        or (
                            agent is not None
                            and route.endpoint in (agent_intake.ask, agent_intake.reply)
                        )
                    )
                ],
            ),
            dependencies=[Depends(selected_project)] if selected is not None else [],
        )
    return private


@asynccontextmanager
async def project_client(
    api: FastAPI,
    principal: Principal,
    project_id: str,
    *,
    agent: agent_intake.AgentBinding | None = None,
) -> AsyncIterator[ProjectClient]:
    async def authenticated() -> Principal:
        return principal

    internal = private_api(api, authenticated, project_id, agent)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=internal, raise_app_exceptions=False),
        base_url="http://knoria.internal",
        follow_redirects=False,
    ) as api_client:
        # Actual SDK client: tool validation, errors and resources are shared with HTTP MCP.
        # No cache may outlive a scope change; no elicitation may replay a mutating call.
        server = build_server(KnoriaApi(api_client), wait_s=0, chat=agent is not None)
        realtime = cast(Runtime | None, getattr(api.state, "realtime", None))
        failure: BaseException | None = None
        async with Client(server, cache=None, input_required_max_rounds=0) as client:
            try:
                yield ProjectClient(
                    client,
                    project_id,
                    realtime.watch(principal, project_id) if realtime else polling_watch,
                )
            except BaseException as error:
                # Close normally before propagating a caller's refusal: the SDK's task
                # group otherwise wraps a 403/409/429 in an ExceptionGroup (HTTP 500).
                failure = error
        if failure is not None:
            raise failure
