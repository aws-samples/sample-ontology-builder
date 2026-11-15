"""Configuration for Knoria-issued, connection-bound MCP access tokens."""

import os
from dataclasses import dataclass
from urllib.parse import urlsplit

from application.mcp_oauth.tokens import SCOPE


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
    allowed_key_ids: tuple[str, ...]
    scope: str = SCOPE
    allowed_hosts: tuple[str, ...] = ()
    allowed_origins: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if _url(self.issuer, "MCP issuer") != self.issuer:
            raise ValueError(
                "The MCP issuer must use its exact canonical URL without a trailing slash."
            )
        _url(self.resource_url, "MCP resource", local=True)
        if not self.allowed_key_ids or self.scope != SCOPE or urlsplit(self.issuer).path:
            raise ValueError("Knoria issuer, signing keys and MCP scope must be configured.")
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
            allowed_key_ids=tuple(
                filter(None, os.environ.get("KNORIA_MCP_SIGNING_KIDS", "").split(","))
            ),
            scope=os.environ.get("KNORIA_MCP_SCOPE", SCOPE),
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
