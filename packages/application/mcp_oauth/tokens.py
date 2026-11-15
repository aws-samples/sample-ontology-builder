"""One-use authorization codes and rotating opaque refresh tokens with durable replay detection."""

import hashlib
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from application.mcp_oauth.connections import (
    ACCESS_SECONDS,
    AUDIT_SECONDS,
    CODE_SECONDS,
    REFRESH_IDLE_SECONDS,
    AuditContext,
    ConcurrentState,
    Connection,
    Connections,
    IdentityStatusStale,
    Record,
    Scope,
    audit_change,
    connection_key,
    owner_key,
)
from application.mcp_oauth.key_policy import retired_keys
from application.mcp_oauth.state import Change, Key, Snapshot, StateStore

SCOPE = "mcp:access"


class InvalidGrant(Exception):
    pass


class Signer(Protocol):
    def sign(self, claims: dict[str, Any]) -> str: ...


class Code(Record):
    connection_id: str
    client_id: str
    redirect_uri: str
    challenge: str
    resource: str
    expires_at: int
    used: bool = False


class Refresh(Record):
    connection_id: str
    client_id: str
    resource: str
    generation: int
    expires_at: int
    used: bool = False


@dataclass(frozen=True)
class Issued:
    access_token: str
    refresh_token: str | None
    expires_in: int


def secret_digest(secret: str) -> str:
    if not 1 <= len(secret) <= 256:
        raise InvalidGrant
    return hashlib.sha256(secret.encode()).hexdigest()


def code_key(code: str) -> Key:
    return Key(f"CODE#{secret_digest(code)}")


def refresh_key(token: str) -> Key:
    return Key(f"REFRESH#{secret_digest(token)}")


class Tokens:
    def __init__(
        self,
        store: StateStore,
        signer: Signer,
        now: Callable[[], int],
        issuer: str,
        resource: str,
        signing_kid: str | None = None,
    ) -> None:
        self.store, self.signer, self.now = store, signer, now
        self.issuer, self.resource = issuer, resource
        self.signing_kid = signing_kid
        self.connections = Connections(store, now)

    def approve(
        self,
        owner: str,
        client_id: str,
        redirect_uri: str,
        challenge: str,
        scope: Scope,
        context: AuditContext,
        *,
        consent_changes: list[Change],
        client_name: str = "",
        client_source: Literal["first_party", "cimd", "dcr"] = "dcr",
        client_metadata: dict[str, Any] | None = None,
    ) -> str:
        """Only the consent handler calls this, after login, CSRF and membership checks."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge):
            raise ValueError("S256 challenge is required.")
        if not consent_changes:
            raise ValueError("A one-use consent must be consumed with the authorization code.")
        raw_code = secrets.token_urlsafe(32)

        def code_changes(connection: Connection) -> list[Change]:
            code = Code(
                connection_id=connection.id,
                client_id=client_id,
                redirect_uri=redirect_uri,
                challenge=challenge,
                resource=self.resource,
                expires_at=self.now() + CODE_SECONDS,
            )
            return [
                Change(
                    code_key(raw_code),
                    None,
                    code.model_dump(mode="json"),
                    self.now() + AUDIT_SECONDS,
                )
            ]

        self.connections.reserve(
            owner,
            client_id,
            self.resource,
            scope,
            context,
            additional=consent_changes,
            build_changes=code_changes,
            client_name=client_name,
            client_source=client_source,
            client_metadata=client_metadata,
        )
        return raw_code

    def code(self, raw: str, client_id: str) -> tuple[Snapshot, Code] | None:
        snapshot = self.store.read(code_key(raw))
        if snapshot is None:
            return None
        code = Code.model_validate(snapshot.value)
        return (snapshot, code) if code.client_id == client_id else None

    def refresh(self, raw: str, client_id: str) -> tuple[Snapshot, Refresh] | None:
        snapshot = self.store.read(refresh_key(raw))
        if snapshot is None:
            return None
        token = Refresh.model_validate(snapshot.value)
        return (snapshot, token) if token.client_id == client_id else None

    def _claims(self, connection: Connection, expires: int) -> dict[str, Any]:
        now = self.now()
        return {
            "iss": self.issuer,
            "aud": self.resource,
            "sub": connection.owner,
            "client_id": connection.client_id,
            "connection_id": connection.id,
            "connection_version": connection.generation,
            "owner_epoch": connection.owner_epoch,
            "scope": SCOPE,
            "iat": now,
            "nbf": now,
            "exp": expires,
            "jti": secrets.token_urlsafe(24),
        }

    def exchange_code(
        self,
        raw: str,
        client_id: str,
        resource: str,
        context: AuditContext,
        *,
        allow_refresh: bool = True,
    ) -> Issued:
        """Invoked by the SDK provider only after redirect and PKCE verification.

        Resource is also checked here: the SDK's token handler does not bind it for us.
        """
        return self._exchange(
            raw, client_id, resource, context, is_refresh=False, allow_refresh=allow_refresh
        )

    def exchange_refresh(
        self, raw: str, client_id: str, resource: str, context: AuditContext
    ) -> Issued:
        return self._exchange(raw, client_id, resource, context, is_refresh=True)

    def _exchange(
        self,
        raw: str,
        client_id: str,
        resource: str,
        context: AuditContext,
        *,
        is_refresh: bool,
        allow_refresh: bool = True,
    ) -> Issued:
        if resource != self.resource:
            raise InvalidGrant
        for _ in range(8):
            loaded = self.refresh(raw, client_id) if is_refresh else self.code(raw, client_id)
            if loaded is None:
                raise InvalidGrant
            snapshot, credential = loaded
            if credential.resource != resource:
                raise InvalidGrant
            pair = self.connections.get(credential.connection_id)
            if pair is None:
                raise InvalidGrant
            connection_snapshot, connection = pair
            if connection.client_id != client_id or connection.resource != resource:
                raise InvalidGrant
            if credential.used:
                self.connections.revoke(
                    connection.owner,
                    connection.id,
                    context,
                    reason="refresh_reuse" if is_refresh else "code_reuse",
                )
                raise InvalidGrant
            if (
                credential.expires_at <= self.now()
                or connection.status != ("active" if is_refresh else "pending")
                or connection.expires_at <= self.now()
                or connection.absolute_expires_at <= self.now()
            ):
                raise InvalidGrant
            if is_refresh and (
                connection.refresh_digest != secret_digest(raw)
                or not isinstance(credential, Refresh)
                or credential.generation != connection.refresh_generation
            ):
                raise InvalidGrant
            owner_snapshot, owner = self.connections.owner(connection.owner)
            if (
                owner_snapshot is None
                or not owner.active
                or owner.epoch != connection.owner_epoch
                or connection.id not in owner.connections
            ):
                raise InvalidGrant
            if owner.identity_checked_at < self.now() - 300:
                raise IdentityStatusStale
            now = self.now()
            raw_refresh = secrets.token_urlsafe(32) if allow_refresh else None
            generation = connection.refresh_generation + 1 if allow_refresh else 0
            refresh_expiry = min(
                now + (REFRESH_IDLE_SECONDS if allow_refresh else ACCESS_SECONDS),
                connection.absolute_expires_at,
            )
            updated = connection.model_copy(
                update={
                    "status": "active",
                    "expires_at": refresh_expiry,
                    "refresh_digest": secret_digest(raw_refresh) if raw_refresh else None,
                    "refresh_generation": generation,
                }
            )
            replacement = Refresh(
                connection_id=connection.id,
                client_id=client_id,
                resource=resource,
                generation=generation,
                expires_at=refresh_expiry,
            )
            access_expiry = min(now + ACCESS_SECONDS, refresh_expiry)
            # A signing failure does not consume a code/refresh token. If the following
            # CAS loses, this signed token is discarded and never returned.
            if self.signing_kid in retired_keys(self.store):
                raise RuntimeError("The configured signing key has been retired.")
            registration_changes: list[Change] = []
            registered = self.store.read(
                Key(f"CLIENT#{hashlib.sha256(client_id.encode()).hexdigest()}")
            )
            if (
                registered
                and registered.value.get("kind") == "dcr"
                and int(registered.value["expires_at"]) < now + 7 * 86400
            ):
                until = now + 30 * 86400
                registration_changes.append(
                    Change(
                        registered.key,
                        registered.version,
                        {**registered.value, "expires_at": until},
                        until + 86400,
                    )
                )
            access = self.signer.sign(self._claims(updated, access_expiry))
            if self.store.commit(
                [
                    Change(
                        snapshot.key,
                        snapshot.version,
                        credential.model_copy(update={"used": True}).model_dump(mode="json"),
                        connection.absolute_expires_at + AUDIT_SECONDS,
                    ),
                    Change(
                        connection_key(connection.id),
                        connection_snapshot.version,
                        updated.model_dump(mode="json"),
                        connection.absolute_expires_at + AUDIT_SECONDS,
                    ),
                    *registration_changes,
                    # Also guard concurrent owner-wide revocation/disable.
                    Change(
                        owner_key(owner.owner),
                        owner_snapshot.version,
                        owner.model_dump(mode="json"),
                    ),
                    *(
                        [
                            Change(
                                refresh_key(raw_refresh),
                                None,
                                replacement.model_dump(mode="json"),
                                connection.absolute_expires_at + AUDIT_SECONDS,
                            )
                        ]
                        if raw_refresh
                        else []
                    ),
                    audit_change(
                        now, context, "token.refreshed" if is_refresh else "token.issued", updated
                    ),
                ]
            ):
                return Issued(access, raw_refresh, access_expiry - now)
        raise ConcurrentState
