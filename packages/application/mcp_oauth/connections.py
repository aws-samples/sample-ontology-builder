"""Connections belong to people and individual app authorizations, not Cognito clients."""

import secrets
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from application.mcp_oauth.state import Change, Key, Snapshot, StateStore

ACTIVE_LIMIT = 50
CODE_SECONDS = 60
ACCESS_SECONDS = 600
REFRESH_IDLE_SECONDS = 7 * 86400
CONNECTION_SECONDS = 30 * 86400
AUDIT_SECONDS = 90 * 86400


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Scope(Record):
    mode: Literal["selected", "all"]
    project_ids: tuple[str, ...] = ()

    @model_validator(mode="after")
    def bounded(self) -> Scope:
        if self.mode == "all" and self.project_ids:
            raise ValueError("An all-projects scope must not carry a project list.")
        if self.mode == "selected" and not 1 <= len(self.project_ids) <= 100:
            raise ValueError("Select between one and 100 projects.")
        if any(not project or len(project) > 240 for project in self.project_ids):
            raise ValueError("Invalid project identifier.")
        if len(set(self.project_ids)) != len(self.project_ids):
            raise ValueError("A project may be selected only once.")
        return self


class Owner(Record):
    owner: str
    upstream_username: str | None = None
    identity_checked_at: int = 0
    upstream_revision: int | None = None
    active: bool = True
    epoch: int = Field(default=1, ge=1)
    connections: tuple[str, ...] = Field(default=(), max_length=ACTIVE_LIMIT)
    previous_connections: tuple[str, ...] = ()


class Connection(Record):
    id: str
    owner: str
    client_id: str
    client_name: str = ""
    client_metadata: dict[str, Any] | None = None
    client_source: Literal["first_party", "cimd", "dcr"] = "dcr"
    resource: str
    scope: Scope
    owner_epoch: int
    generation: int = 1
    status: Literal["pending", "active", "revoked", "expired", "reauthorization_required"] = (
        "pending"
    )
    created_at: int
    expires_at: int
    absolute_expires_at: int
    revoked_at: int | None = None
    refresh_generation: int = 0
    refresh_digest: str | None = None


class AuditContext(Record):
    actor_type: Literal["user", "client", "system", "anonymous"]
    actor_id: str | None = None
    request_id: str
    # Only an HMAC of the trusted ingress address, not a raw address from request headers.
    ip_fingerprint: str | None = None


class ConnectionLimit(Exception):
    def __init__(self) -> None:
        super().__init__("connection_limit_reached")
        self.limit = ACTIVE_LIMIT


class ConcurrentState(Exception):
    pass


class AccountDisabled(Exception):
    pass


class IdentityStatusStale(Exception):
    pass


class AccountStatus(Record):
    subject: str
    username: str
    enabled: bool
    revision: int


def owner_key(owner: str) -> Key:
    return Key(f"OWNER#{owner}")


def connection_key(connection_id: str) -> Key:
    return Key(f"CONNECTION#{connection_id}")


def audit_change(
    now: int,
    context: AuditContext,
    event: str,
    connection: Connection | None,
    *,
    owner: str | None = None,
    reason: str = "success",
    client_id: str | None = None,
    owner_epoch: int | None = None,
    affected_connections: tuple[str, ...] = (),
) -> Change:
    identifier = secrets.token_urlsafe(24)
    return Change(
        Key(f"AUDIT#{identifier}"),
        None,
        {
            "event_id": identifier,
            "at": now,
            "event": event,
            **context.model_dump(mode="json"),
            "owner": connection.owner if connection else owner,
            "client_id": connection.client_id if connection else client_id,
            "connection_id": connection.id if connection else None,
            "scope": connection.scope.model_dump(mode="json") if connection else None,
            "generation": connection.generation if connection else None,
            "result": reason,
            "owner_epoch": connection.owner_epoch if connection else owner_epoch,
            "affected_connections": list(affected_connections),
        },
        now + AUDIT_SECONDS,
    )


class Connections:
    def __init__(self, store: StateStore, now: Callable[[], int]) -> None:
        self.store = store
        self.now = now

    def owner(self, owner: str) -> tuple[Snapshot | None, Owner]:
        if not owner or len(owner) > 240:
            raise ValueError("Invalid owner.")
        snapshot = self.store.read(owner_key(owner))
        found = Owner.model_validate(snapshot.value) if snapshot else Owner(owner=owner)
        if found.owner != owner:
            raise ValueError("Owner record mismatch.")
        return snapshot, found

    def get(self, connection_id: str) -> tuple[Snapshot, Connection] | None:
        snapshot = self.store.read(connection_key(connection_id))
        if snapshot is None:
            return None
        connection = Connection.model_validate(snapshot.value)
        if connection.id != connection_id:
            raise ValueError("Connection record mismatch.")
        return snapshot, connection

    def active(self, connection_id: str) -> Connection | None:
        found = self.get(connection_id)
        if not found:
            return None
        _, connection = found
        if connection.status != "active" or connection.expires_at <= self.now():
            return None
        if connection.absolute_expires_at <= self.now():
            return None
        snapshot, owner = self.owner(connection.owner)
        if (
            snapshot is None
            or not owner.active
            or owner.epoch != connection.owner_epoch
            or connection.id not in owner.connections
        ):
            return None
        return connection

    def reserve(
        self,
        owner_id: str,
        client_id: str,
        resource: str,
        scope: Scope,
        context: AuditContext,
        *,
        additional: list[Change] | None = None,
        build_changes: Callable[[Connection], list[Change]] | None = None,
        client_name: str = "",
        client_source: Literal["first_party", "cimd", "dcr"] = "dcr",
        client_metadata: dict[str, Any] | None = None,
    ) -> Connection:
        """After verified consent. Optional changes consume that consent in the same commit.

        The caller binds its authorization code to the returned pending connection before
        returning it to the client; an abandoned reservation expires with the code window.
        """
        self.expire(owner_id, context)
        for _ in range(8):
            snapshot, owner = self.owner(owner_id)
            if not owner.active:
                raise AccountDisabled
            if len(owner.connections) >= ACTIVE_LIMIT:
                # A denial has no state transition but still has an audit record.
                if not self.store.commit(
                    [
                        audit_change(
                            self.now(),
                            context,
                            "connection.limit",
                            None,
                            owner=owner_id,
                            reason="connection_limit_reached",
                        )
                    ]
                ):
                    raise ConcurrentState
                raise ConnectionLimit
            now = self.now()
            connection = Connection(
                id=secrets.token_urlsafe(24),
                owner=owner_id,
                client_id=client_id,
                client_name=client_name[:120] or client_id,
                client_source=client_source,
                client_metadata=client_metadata,
                resource=resource,
                scope=scope,
                owner_epoch=owner.epoch,
                created_at=now,
                expires_at=now + CODE_SECONDS,
                absolute_expires_at=now + CONNECTION_SECONDS,
            )
            updated = owner.model_copy(update={"connections": (*owner.connections, connection.id)})
            if snapshot is None:
                updated = updated.model_copy(update={"identity_checked_at": now})
            changes = [
                Change(
                    owner_key(owner_id),
                    snapshot.version if snapshot else None,
                    updated.model_dump(mode="json"),
                ),
                Change(
                    connection_key(connection.id),
                    None,
                    connection.model_dump(mode="json"),
                    now + CONNECTION_SECONDS + AUDIT_SECONDS,
                ),
                audit_change(now, context, "connection.consent", connection),
                *(additional or []),
                *(build_changes(connection) if build_changes else []),
            ]
            if self.store.commit(changes):
                return connection
            if additional:
                # An already-consumed consent cannot be retried as a fresh authorization.
                raise ConcurrentState
        raise ConcurrentState

    def revoke(
        self,
        owner_id: str,
        connection_id: str,
        context: AuditContext,
        *,
        reason: str = "owner",
        expired: bool = False,
    ) -> bool:
        for _ in range(8):
            found = self.get(connection_id)
            if found is None or found[1].owner != owner_id:
                return False
            snapshot, connection = found
            owner_snapshot, owner = self.owner(owner_id)
            if owner_snapshot is None:
                raise ValueError("Connection owner is missing.")
            if connection.status in {"revoked", "expired"}:
                return True
            if expired and connection.expires_at > self.now():
                return False
            now = self.now()
            retired = connection.model_copy(
                update={
                    "status": "expired" if expired else "revoked",
                    "generation": connection.generation + 1,
                    "revoked_at": now,
                }
            )
            updated = owner.model_copy(
                update={
                    "connections": tuple(c for c in owner.connections if c != connection.id),
                    "previous_connections": tuple(
                        c for c in owner.previous_connections if c != connection.id
                    ),
                }
            )
            if self.store.commit(
                [
                    Change(
                        owner_key(owner_id), owner_snapshot.version, updated.model_dump(mode="json")
                    ),
                    Change(
                        snapshot.key,
                        snapshot.version,
                        retired.model_dump(mode="json"),
                        now + AUDIT_SECONDS,
                    ),
                    audit_change(
                        now,
                        context,
                        "connection.expired" if expired else "connection.revoked",
                        retired,
                        reason=reason,
                    ),
                ]
            ):
                return True
        raise ConcurrentState

    def expire(self, owner_id: str, context: AuditContext) -> None:
        _, owner = self.owner(owner_id)
        for connection_id in owner.connections:
            if self.get(connection_id) is None:
                self._forget_missing(owner_id, connection_id, context)
            else:
                self.revoke(owner_id, connection_id, context, reason="expired", expired=True)

    def _forget_missing(self, owner_id: str, connection_id: str, context: AuditContext) -> None:
        # TTL may already have removed a long-expired connection. IDs are never reused,
        # so removing its stale index entry cannot free an active connection's slot.
        for _ in range(8):
            if self.get(connection_id) is not None:
                return
            snapshot, owner = self.owner(owner_id)
            if snapshot is None or connection_id not in owner.connections:
                return
            updated = owner.model_copy(
                update={"connections": tuple(c for c in owner.connections if c != connection_id)}
            )
            if self.store.commit(
                [
                    Change(owner_key(owner_id), snapshot.version, updated.model_dump(mode="json")),
                    audit_change(
                        self.now(), context, "connection.index_reconciled", None, owner=owner_id
                    ),
                ]
            ):
                return
        raise ConcurrentState

    def listed(self, owner_id: str, context: AuditContext) -> list[Connection]:
        self.expire(owner_id, context)
        _, owner = self.owner(owner_id)
        found = [self.get(identifier) for identifier in owner.connections]
        return [
            pair[1]
            for pair in found
            if pair
            and pair[1].owner == owner_id
            and pair[1].owner_epoch == owner.epoch
            and pair[1].status in {"pending", "active"}
            and pair[1].expires_at > self.now()
        ]

    def previous(self, owner_id: str) -> list[Connection]:
        _, owner = self.owner(owner_id)
        found = [self.get(identifier) for identifier in owner.previous_connections]
        return [
            pair[1]
            for pair in found
            if pair
            and pair[1].owner == owner_id
            and pair[1].status == "reauthorization_required"
            and pair[1].expires_at > self.now()
        ]

    def revoke_all(
        self,
        owner_id: str,
        context: AuditContext,
        *,
        disable: bool = False,
        additional: list[Change] | None = None,
    ) -> None:
        for _ in range(8):
            snapshot, owner = self.owner(owner_id)
            updated = owner.model_copy(
                update={
                    "epoch": owner.epoch + 1,
                    "connections": (),
                    "previous_connections": (),
                    "active": False if disable else owner.active,
                    "identity_checked_at": self.now() if disable else owner.identity_checked_at,
                }
            )
            if self.store.commit(
                [
                    Change(
                        owner_key(owner_id),
                        snapshot.version if snapshot else None,
                        updated.model_dump(mode="json"),
                    ),
                    audit_change(
                        self.now(),
                        context,
                        "owner.disabled" if disable else "owner.connections_revoked",
                        None,
                        owner=owner_id,
                        owner_epoch=updated.epoch,
                        affected_connections=(*owner.connections, *owner.previous_connections),
                    ),
                    *(additional or []),
                ]
            ):
                return
            if additional and all(self.store.read(change.key) is not None for change in additional):
                return
        raise ConcurrentState

    def synchronize_identity(
        self, owner_id: str, context: AuditContext, *, enabled: bool, revision: int | None
    ) -> None:
        """A status or upstream revision change invalidates grants, even after a quick re-enable."""
        for _ in range(8):
            snapshot, owner = self.owner(owner_id)
            if snapshot is None:
                return
            if (
                owner.upstream_revision is not None
                and revision is not None
                and revision < owner.upstream_revision
            ):
                # A response started before a newer login/reconciliation must not
                # roll the identity revision back or invalidate its fresh grants.
                return
            changed = owner.active != enabled or (
                owner.upstream_revision is not None
                and revision is not None
                and owner.upstream_revision != revision
            )
            updated = owner.model_copy(
                update={
                    "active": enabled,
                    "epoch": owner.epoch + 1 if changed else owner.epoch,
                    "connections": () if changed else owner.connections,
                    "previous_connections": () if changed else owner.previous_connections,
                    "identity_checked_at": self.now(),
                    "upstream_revision": revision
                    if revision is not None
                    else owner.upstream_revision,
                }
            )
            changes = [Change(snapshot.key, snapshot.version, updated.model_dump(mode="json"))]
            if changed:
                changes.append(
                    audit_change(
                        self.now(),
                        context,
                        "owner.identity_changed",
                        None,
                        owner=owner_id,
                        owner_epoch=updated.epoch,
                        affected_connections=(*owner.connections, *owner.previous_connections),
                        reason="upstream_revision"
                        if owner.active == enabled
                        else "upstream_status",
                    )
                )
            if self.store.commit(changes):
                return
        raise ConcurrentState

    def enable(self, owner_id: str, context: AuditContext) -> None:
        self.synchronize_identity(owner_id, context, enabled=True, revision=None)
