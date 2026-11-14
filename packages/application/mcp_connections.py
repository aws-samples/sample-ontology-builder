"""Project limits attached to a dedicated OAuth client, including its refreshed tokens."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Protocol

from pydantic import BaseModel

from application.refusals import Refused

MAX_SCOPED_CONNECTIONS = 100


class McpConnectionGrant(BaseModel):
    client_id: str
    owner: str
    project_ids: list[str]
    created_at: datetime

    @property
    def scope_key(self) -> str:
        return scope_key(self.owner, self.project_ids)


def scope_key(owner: str, project_ids: list[str]) -> str:
    return hashlib.sha256(
        json.dumps([owner, sorted(set(project_ids))], ensure_ascii=False).encode()
    ).hexdigest()


class McpGrantStore(Protocol):
    def get(self, client_id: str) -> McpConnectionGrant | None: ...
    def find(self, owner: str, project_ids: list[str]) -> McpConnectionGrant | None: ...
    def put_if_absent(self, grant: McpConnectionGrant) -> bool: ...
    def ensure_capacity(self, owner: str) -> None: ...


class McpClientIssuer(Protocol):
    def create(self, name: str) -> str: ...
    def delete(self, client_id: str) -> None: ...


class InMemoryMcpGrantStore:
    def __init__(self) -> None:
        self.clients: dict[str, McpConnectionGrant] = {}
        self.scopes: dict[str, str] = {}

    def get(self, client_id: str) -> McpConnectionGrant | None:
        return self.clients.get(client_id)

    def find(self, owner: str, project_ids: list[str]) -> McpConnectionGrant | None:
        return self.get(self.scopes.get(scope_key(owner, project_ids), ""))

    def put_if_absent(self, grant: McpConnectionGrant) -> bool:
        if grant.scope_key in self.scopes:
            return False
        self.ensure_capacity(grant.owner)
        self.clients[grant.client_id] = grant
        self.scopes[grant.scope_key] = grant.client_id
        return True

    def ensure_capacity(self, owner: str) -> None:
        if sum(grant.owner == owner for grant in self.clients.values()) >= MAX_SCOPED_CONNECTIONS:
            raise Refused(
                429, "제한된 MCP 연결 범위가 너무 많습니다. 사용하지 않는 연결을 정리하세요."
            )


def scoped_client(
    store: McpGrantStore, issuer: McpClientIssuer, owner: str, project_ids: list[str]
) -> McpConnectionGrant:
    projects = sorted(set(project_ids))
    if not projects:
        raise ValueError("At least one project is required.")
    if found := store.find(owner, projects):
        return found
    store.ensure_capacity(owner)
    client_id = issuer.create(f"knoria-projects-{scope_key(owner, projects)[:32]}")
    grant = McpConnectionGrant(
        client_id=client_id, owner=owner, project_ids=projects, created_at=datetime.now(UTC)
    )
    try:
        if store.put_if_absent(grant):
            return grant
    except Exception:
        issuer.delete(client_id)
        raise
    issuer.delete(client_id)
    found = store.find(owner, projects)
    if found is None:
        raise RuntimeError("The project connection could not be saved.")
    return found
