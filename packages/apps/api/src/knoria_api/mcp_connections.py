"""Create, list and revoke a person's project-limited OAuth clients, only from an
authenticated web session."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from application.mcp_connections import (
    MAX_SCOPED_CONNECTIONS,
    McpGrantStore,
    revoke_connection,
    scoped_client,
)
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


class ConnectionProject(BaseModel):
    id: str
    # None for a project the caller can no longer see (left, removed or deleted).
    name: str | None


class OwnedConnectionOut(BaseModel):
    client_id: str
    projects: list[ConnectionProject]
    created_at: datetime
    # Its grant is gone (no token is accepted); revoking again removes its OAuth client.
    revoking: bool


class OwnedConnections(BaseModel):
    connections: list[OwnedConnectionOut]
    count: int
    limit: int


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


@router.get("")
def list_connections(
    project_id: str, request: Request, principal: CurrentPrincipal, projects: Repository
) -> OwnedConnections:
    """The caller's own project-limited connections, never another person's."""
    require(projects, project_id, principal.sub, Role.VIEWER)
    grants: McpGrantStore = request.app.state.mcp_grants
    names = {project.id: project.name for project, _ in projects.list_for(principal.sub)}
    return OwnedConnections(
        connections=[
            OwnedConnectionOut(
                client_id=owned.grant.client_id,
                projects=[
                    ConnectionProject(id=project, name=names.get(project))
                    for project in owned.grant.project_ids
                ],
                created_at=owned.grant.created_at,
                revoking=owned.revoked_at is not None,
            )
            for owned in grants.owned(principal.sub)
        ],
        count=grants.used(principal.sub),
        limit=MAX_SCOPED_CONNECTIONS,
    )


@router.delete("/{client_id}", status_code=204)
def delete_connection(
    project_id: str,
    client_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: Repository,
) -> None:
    """Revokes the caller's connection: 404 alike for another person's and for none."""
    require(projects, project_id, principal.sub, Role.VIEWER)
    issuer = request.app.state.mcp_client_issuer
    if issuer is None:
        raise HTTPException(503, "Project-limited MCP connections are not enabled.")
    if not revoke_connection(request.app.state.mcp_grants, issuer, principal.sub, client_id):
        raise HTTPException(404, "MCP connection not found.")
