"""A signed-in person manages their own MCP connections, even after leaving every project."""

import secrets
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from application.mcp_oauth.connections import ACTIVE_LIMIT, AuditContext, Connections
from application.mcp_oauth.management import (
    MANAGEMENT_LEASE_SECONDS,
    ManagementBusy,
    ManagementUnavailable,
)
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository


def admitted(request: Request, principal: CurrentPrincipal) -> Iterator[None]:
    try:
        with request.app.state.mcp_management_admission.hold(principal.sub):
            yield
    except ManagementBusy as error:
        raise HTTPException(
            429,
            "MCP connection management is busy.",
            headers={"Retry-After": str(error.retry_after)},
        ) from error
    except ManagementUnavailable as error:
        raise HTTPException(
            503,
            "MCP connection management is temporarily unavailable.",
            headers={"Retry-After": str(MANAGEMENT_LEASE_SECONDS) if error.uncertain else "2"},
        ) from error


router = APIRouter(
    prefix="/me/mcp-connections", tags=["mcp"], dependencies=[Depends(admitted, scope="function")]
)


class ConnectionProject(BaseModel):
    id: str
    name: str | None


class OwnedConnectionOut(BaseModel):
    id: str
    client_id: str
    client_name: str
    client_source: Literal["first_party", "cimd", "dcr"]
    mode: Literal["selected", "all"]
    projects: list[ConnectionProject]
    created_at: datetime
    expires_at: datetime
    status: Literal["pending", "active", "reauthorization_required"]


class OwnedConnections(BaseModel):
    connections: list[OwnedConnectionOut]
    count: int
    limit: int


def service(request: Request) -> Connections:
    found = request.app.state.mcp_connections
    if found is None:
        raise HTTPException(503, "MCP connections are not configured.")
    return cast(Connections, found)


def audit(subject: str) -> AuditContext:
    return AuditContext(actor_type="user", actor_id=subject, request_id=secrets.token_hex(16))


@router.get("")
def list_connections(
    request: Request, principal: CurrentPrincipal, projects: Repository
) -> OwnedConnections:
    connections = service(request).listed(principal.sub, audit(principal.sub))
    previous = service(request).previous(principal.sub)
    names = {project.id: project.name for project, _ in projects.list_for(principal.sub)}
    return OwnedConnections(
        connections=[
            OwnedConnectionOut(
                id=connection.id,
                client_id=connection.client_id,
                client_name=connection.client_name,
                client_source=connection.client_source,
                mode=connection.scope.mode,
                projects=[
                    ConnectionProject(id=id, name=names.get(id))
                    for id in connection.scope.project_ids
                ],
                created_at=datetime.fromtimestamp(connection.created_at, UTC),
                expires_at=datetime.fromtimestamp(connection.expires_at, UTC),
                status=cast(
                    Literal["pending", "active", "reauthorization_required"], connection.status
                ),
            )
            for connection in [*connections, *previous]
        ],
        count=len(connections),
        limit=ACTIVE_LIMIT,
    )


@router.delete("", status_code=204)
def revoke_all_connections(request: Request, principal: CurrentPrincipal) -> None:
    service(request).revoke_all(principal.sub, audit(principal.sub))


@router.delete("/{connection_id}", status_code=204)
def revoke_connection(connection_id: str, request: Request, principal: CurrentPrincipal) -> None:
    if not service(request).revoke(principal.sub, connection_id, audit(principal.sub)):
        raise HTTPException(404, "MCP connection not found.")
