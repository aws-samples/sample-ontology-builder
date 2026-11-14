"""Cognito access tokens explicitly bound to this MCP resource, not API token passthrough."""

import asyncio
import os
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import jwt
from mcp.server.auth.provider import AccessToken

from application.mcp_connections import McpGrantStore


def _url(value: str, name: str, *, local: bool = False) -> str:
    value = value.rstrip("/")
    parsed = urlsplit(value)
    if (
        not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or (
            parsed.scheme != "https"
            and not (
                local
                and parsed.scheme == "http"
                and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            )
        )
    ):
        raise ValueError(f"{name} must be a configured HTTPS URL (loopback HTTP is local only).")
    return value


@dataclass(frozen=True)
class AuthConfig:
    issuer: str
    resource_url: str
    client_id: str
    scope: str
    allowed_hosts: tuple[str, ...] = ()
    allowed_origins: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if _url(self.issuer, "MCP issuer") != self.issuer:
            raise ValueError(
                "The MCP issuer must use its exact canonical URL without a trailing slash."
            )
        _url(self.resource_url, "MCP resource", local=True)
        if not self.client_id or not self.scope or any(c.isspace() for c in self.scope):
            raise ValueError("MCP client ID and one required OAuth scope must be configured.")
        if self.resource_url.endswith("/") or not urlsplit(self.resource_url).path:
            raise ValueError(
                "The MCP resource must name its endpoint path without a trailing slash."
            )
        for host in self.allowed_hosts:
            if not host or any(c in host for c in "/*\\ \r\n"):
                raise ValueError("MCP allowed hosts must be explicit host[:port] values.")
        for origin in self.allowed_origins:
            _url(origin, "MCP origin", local=True)
            if urlsplit(origin).path or "*" in origin:
                raise ValueError(
                    "MCP allowed origins must be exact origins without paths or wildcards."
                )

    @classmethod
    def from_env(cls) -> AuthConfig:
        return cls(
            issuer=os.environ.get("KNORIA_MCP_ISSUER", ""),
            resource_url=os.environ.get("KNORIA_MCP_RESOURCE_URL", ""),
            client_id=os.environ.get("KNORIA_MCP_CLIENT_ID", ""),
            scope=os.environ.get("KNORIA_MCP_SCOPE", ""),
            allowed_hosts=tuple(
                filter(None, os.environ.get("KNORIA_MCP_ALLOWED_HOSTS", "").split(","))
            ),
            allowed_origins=tuple(
                filter(None, os.environ.get("KNORIA_MCP_ALLOWED_ORIGINS", "").split(","))
            ),
        )

    @property
    def path(self) -> str:
        return urlsplit(self.resource_url).path

    @property
    def hosts(self) -> list[str]:
        return list(dict.fromkeys([urlsplit(self.resource_url).netloc, *self.allowed_hosts]))

    @property
    def origins(self) -> list[str]:
        return list(dict.fromkeys(self.allowed_origins))


class CognitoTokenVerifier:
    def __init__(
        self, config: AuthConfig, keys: Any = None, grants: McpGrantStore | None = None
    ) -> None:
        self.config = config
        self.grants = grants
        self.keys = keys or jwt.PyJWKClient(
            f"{config.issuer}/.well-known/jwks.json",
            cache_keys=False,
            cache_jwk_set=True,
            lifespan=300,
            timeout=5,
        )

    async def verify_token(self, token: str) -> AccessToken | None:
        # JWT key discovery is blocking; it must not hold other authenticated requests.
        return await asyncio.to_thread(self._verify, token)

    def _verify(self, token: str) -> AccessToken | None:
        if not token or len(token) > 16_000:
            return None
        try:
            key = self.keys.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["RS256"],
                issuer=self.config.issuer,
                audience=self.config.resource_url,
                options={"require": ["exp", "iss", "sub", "aud", "token_use", "client_id"]},
            )
            if (
                claims["token_use"] != "access"
                or not isinstance(claims["client_id"], str)
                or claims["aud"] != self.config.resource_url
                or not isinstance(claims["sub"], str)
                or not 1 <= len(claims["sub"]) <= 240
                or not isinstance(claims.get("scope", ""), str)
            ):
                return None
            project_ids = None
            if claims["client_id"] != self.config.client_id:
                grant = self.grants.get(claims["client_id"]) if self.grants else None
                if (
                    grant is None
                    or grant.client_id != claims["client_id"]
                    or grant.owner != claims["sub"]
                    or not grant.project_ids
                ):
                    return None
                project_ids = grant.project_ids
            return AccessToken(
                token=token,
                client_id=claims["client_id"],
                subject=claims["sub"],
                scopes=claims.get("scope", "").split(),
                expires_at=int(claims["exp"]),
                resource=self.config.resource_url,
                claims={
                    "iss": claims["iss"],
                    "username": claims.get("username", claims["sub"]),
                    **({"project_ids": project_ids} if project_ids is not None else {}),
                },
            )
        except jwt.PyJWTError, jwt.PyJWKClientError, ValueError, KeyError, TypeError:
            # Neither the token nor provider diagnostics enter a tool result or the log.
            return None
