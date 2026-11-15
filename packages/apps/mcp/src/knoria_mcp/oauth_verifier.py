"""Knoria-issued access tokens only, with a live connection and owner check on every call."""

import asyncio
from collections.abc import Callable
from typing import Any

import jwt
from mcp.server.auth.provider import AccessToken
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from application.mcp_oauth.connections import Connections
from application.mcp_oauth.key_policy import retired_keys
from application.mcp_oauth.tokens import SCOPE
from knoria_mcp.oauth_public_keys import KeyUnavailable


class AccessClaims(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    iss: str
    aud: str
    sub: str = Field(min_length=1, max_length=240)
    client_id: str = Field(min_length=1, max_length=2048)
    connection_id: str = Field(min_length=1, max_length=128)
    connection_version: int = Field(ge=1)
    owner_epoch: int = Field(ge=1)
    scope: str
    iat: int
    nbf: int
    exp: int
    jti: str = Field(min_length=1, max_length=128)


class KnoriaTokenVerifier:
    def __init__(
        self,
        issuer: str,
        resource: str,
        kids: set[str],
        connections: Connections,
        *,
        keys: Any,
        now: Callable[[], int],
    ) -> None:
        if not kids:
            raise ValueError("The allowed signing keys must be explicitly configured.")
        self.issuer, self.resource, self.kids = issuer, resource, frozenset(kids)
        self.connections, self.now = connections, now
        self.keys = keys

    async def verify_token(self, token: str) -> AccessToken | None:
        return await asyncio.to_thread(self._verify, token)

    def _verify(self, token: str) -> AccessToken | None:
        if not token or len(token) > 16_000:
            return None
        try:
            header = jwt.get_unverified_header(token)
            if (
                header.get("alg") != "RS256"
                or header.get("typ") != "at+jwt"
                or header.get("kid") not in self.kids
                or set(header) - {"alg", "typ", "kid"}
            ):
                return None
            try:
                key = self.keys.get_signing_key_from_jwt(token).key
            except jwt.PyJWKClientConnectionError as error:
                raise KeyUnavailable("Public signing key is unavailable.") from error
            payload = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                issuer=self.issuer,
                audience=self.resource,
                options={"require": list(AccessClaims.model_fields)},
                leeway=30,
            )
            claims = AccessClaims.model_validate(payload)
            if (
                claims.aud != self.resource
                or claims.scope != SCOPE
                or claims.exp <= self.now()
                or not 0 < claims.exp - claims.iat <= 600
                or claims.nbf > self.now() + 30
                or claims.iat > self.now() + 30
            ):
                return None
        except jwt.PyJWTError, ValueError, TypeError, KeyError, ValidationError:
            return None

        # Never cache a positive grant. Store outages propagate to the HTTP service's
        # unavailable handler; they are not converted to account-wide access or logout.
        if header["kid"] in retired_keys(self.connections.store):
            return None
        connection = self.connections.active(claims.connection_id)
        if connection is None or (
            connection.owner != claims.sub
            or connection.client_id != claims.client_id
            or connection.resource != claims.aud
            or connection.generation != claims.connection_version
            or connection.owner_epoch != claims.owner_epoch
        ):
            return None
        return AccessToken(
            token=token,
            client_id=claims.client_id,
            subject=claims.sub,
            scopes=[SCOPE],
            expires_at=claims.exp,
            resource=self.resource,
            claims={
                "iss": self.issuer,
                "connection_id": connection.id,
                "project_ids": (
                    list(connection.scope.project_ids)
                    if connection.scope.mode == "selected"
                    else None
                ),
            },
        )
