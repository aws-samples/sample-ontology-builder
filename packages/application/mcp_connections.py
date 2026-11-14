"""Project limits attached to a dedicated OAuth client, including its refreshed tokens."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Protocol

from pydantic import BaseModel

from application.refusals import Refused

# Each scope is its own Cognito app client, and the user pool's app clients are shared by
# every account: kept well within the pool's quota (1,000 by default). A person revokes
# the ones they no longer use (revoke_connection), which frees both.
MAX_SCOPED_CONNECTIONS = 20
# Every client this service makes is named so; only those may ever be removed by it.
CLIENT_NAME_PREFIX = "knoria-projects-"


class McpConnectionGrant(BaseModel):
    client_id: str
    owner: str
    project_ids: list[str]
    created_at: datetime

    @property
    def scope_key(self) -> str:
        return scope_key(self.owner, self.project_ids)


class OwnedConnection(BaseModel):
    """A grant as its owner lists it. `revoked_at` marks one whose grant is already gone
    (no token of its client is accepted) while its OAuth client may still exist: a revoke
    that stopped between the two finishes when asked again."""

    grant: McpConnectionGrant
    revoked_at: datetime | None = None


def scope_key(owner: str, project_ids: list[str]) -> str:
    return hashlib.sha256(
        json.dumps([owner, sorted(set(project_ids))], ensure_ascii=False).encode()
    ).hexdigest()


def capacity_refused() -> Refused:
    return Refused(
        429,
        f"프로젝트별 MCP 연결은 계정당 {MAX_SCOPED_CONNECTIONS}개까지 만들 수 있습니다. "
        "사용하지 않는 연결을 철회하거나 전체 프로젝트 연결을 사용하세요.",
    )


class McpGrantStore(Protocol):
    def get(self, client_id: str) -> McpConnectionGrant | None: ...
    def find(self, owner: str, project_ids: list[str]) -> McpConnectionGrant | None: ...
    def put_if_absent(self, grant: McpConnectionGrant) -> bool: ...
    def ensure_capacity(self, owner: str) -> None: ...
    def used(self, owner: str) -> int: ...
    def owned(self, owner: str) -> list[OwnedConnection]: ...
    def revoke(self, owner: str, client_id: str, at: datetime) -> bool: ...
    def revoking(self, owner: str, client_id: str) -> bool: ...
    def forget(self, owner: str, client_id: str) -> None: ...


class McpClientIssuer(Protocol):
    def create(self, name: str) -> str: ...
    def delete(self, client_id: str) -> None:
        """Removes a client this service made; one already gone is not an error."""
        ...


class InMemoryMcpGrantStore:
    def __init__(self) -> None:
        self.clients: dict[str, McpConnectionGrant] = {}
        self.scopes: dict[str, str] = {}
        self.listed: dict[str, dict[str, OwnedConnection]] = {}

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
        self.listed.setdefault(grant.owner, {})[grant.client_id] = OwnedConnection(grant=grant)
        return True

    def ensure_capacity(self, owner: str) -> None:
        if self.used(owner) >= MAX_SCOPED_CONNECTIONS:
            raise capacity_refused()

    def used(self, owner: str) -> int:
        return sum(grant.owner == owner for grant in self.clients.values())

    def owned(self, owner: str) -> list[OwnedConnection]:
        return sorted(
            self.listed.get(owner, {}).values(),
            key=lambda owned: (owned.grant.created_at, owned.grant.client_id),
        )

    def revoke(self, owner: str, client_id: str, at: datetime) -> bool:
        grant = self.clients.get(client_id)
        if grant is None or grant.owner != owner:
            return False
        del self.clients[client_id]
        del self.scopes[grant.scope_key]
        self.listed.setdefault(owner, {})[client_id] = OwnedConnection(grant=grant, revoked_at=at)
        return True

    def revoking(self, owner: str, client_id: str) -> bool:
        owned = self.listed.get(owner, {}).get(client_id)
        return owned is not None and owned.revoked_at is not None

    def forget(self, owner: str, client_id: str) -> None:
        if self.revoking(owner, client_id):
            del self.listed[owner][client_id]


class InMemoryMcpClientIssuer:
    """The local in-memory API's stand-in for Cognito (no table, dev sign-in): client IDs
    that no authorization server knows, so the screens' flows run end to end offline."""

    def __init__(self) -> None:
        self.clients: dict[str, str] = {}

    def create(self, name: str) -> str:
        if not name.startswith(CLIENT_NAME_PREFIX):
            raise ValueError("Project MCP clients are named with their prefix.")
        client_id = f"local-{hashlib.sha256(name.encode()).hexdigest()[:20]}-{len(self.clients)}"
        self.clients[client_id] = name
        return client_id

    def delete(self, client_id: str) -> None:
        self.clients.pop(client_id, None)


def scoped_client(
    store: McpGrantStore, issuer: McpClientIssuer, owner: str, project_ids: list[str]
) -> McpConnectionGrant:
    projects = sorted(set(project_ids))
    if not projects:
        raise ValueError("At least one project is required.")
    if found := store.find(owner, projects):
        return found
    store.ensure_capacity(owner)
    client_id = issuer.create(f"{CLIENT_NAME_PREFIX}{scope_key(owner, projects)[:32]}")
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


def revoke_connection(
    store: McpGrantStore, issuer: McpClientIssuer, owner: str, client_id: str
) -> bool:
    """Removes the owner's connection: False when they have none by that client ID (another
    person's included, never told apart).

    The grant goes first, in one transaction with its scope and the owner's count, leaving
    the owner's listing entry marked revoked: from then on the MCP server rejects every
    token of that client (it reads the grant on each request), already-issued access
    tokens included, which deleting the Cognito client alone would not do. The client is
    deleted next, and the marked entry last. A stop between the steps leaves a client no
    token can use, still listed as the owner's, so the same call again finishes it; a
    client already deleted counts as deleted. The reverse order would leave a grant that
    still authorizes the deleted client's unexpired tokens until a retry."""
    if not store.revoke(owner, client_id, datetime.now(UTC)) and not store.revoking(
        owner, client_id
    ):
        return False
    issuer.delete(client_id)
    store.forget(owner, client_id)
    return True
