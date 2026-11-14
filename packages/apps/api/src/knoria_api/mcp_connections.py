"""Create a project-limited OAuth client only from an authenticated web session."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from application.mcp_connections import scoped_client
from application.projects.access import Role, require
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository

router = APIRouter(prefix="/projects/{project_id}/mcp-connections", tags=["mcp"])


class ConnectionScope(BaseModel):
    mode: Literal["current", "selected", "all"] = "current"
    project_ids: list[str] = Field(default_factory=list, max_length=100)


class ScopedConnection(BaseModel):
    client_id: str
    project_ids: list[str] | None
    subject: str


@router.post("")
def create_connection(
    project_id: str,
    body: ConnectionScope,
    request: Request,
    principal: CurrentPrincipal,
    projects: Repository,
) -> ScopedConnection:
    require(projects, project_id, principal.sub, Role.VIEWER)
    template = request.app.state.mcp_template_client_id
    issuer = request.app.state.mcp_client_issuer
    if not template or issuer is None:
        raise HTTPException(503, "Project-limited MCP connections are not enabled.")
    if body.mode == "all":
        return ScopedConnection(client_id=template, project_ids=None, subject=principal.sub)
    selected = [project_id] if body.mode == "current" else sorted(set(body.project_ids))
    if not selected:
        raise HTTPException(422, "Select at least one project.")
    for selected_id in selected:
        require(projects, selected_id, principal.sub, Role.VIEWER)
    grant = scoped_client(request.app.state.mcp_grants, issuer, principal.sub, selected)
    return ScopedConnection(
        client_id=grant.client_id, project_ids=grant.project_ids, subject=principal.sub
    )
