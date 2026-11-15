"""External app registration, distinct from a user's consent and connection."""

import hashlib
import ipaddress
import json
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from mcp.shared.auth import OAuthClientInformationFull
from pydantic import AnyUrl

from application.mcp_oauth.connections import AuditContext, audit_change
from application.mcp_oauth.rate_limits import Limit, RateLimits
from application.mcp_oauth.state import Change, Key, StateStore
from application.mcp_oauth.tokens import SCOPE
from knoria_mcp.oauth_client_cache import ClientMetadataCache, MetadataUnavailable
from knoria_mcp.oauth_client_cache import cache_key as cache_key
from knoria_mcp.oauth_names import validate_name

REGISTRATION_SECONDS = 30 * 86400


def loopback(url: str) -> bool:
    parsed = urlsplit(url)
    return parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "::1"}


def valid_redirect(url: str, application_type: str) -> None:
    parsed = urlsplit(url)
    try:
        ipaddress.ip_address(parsed.hostname or "")
    except ValueError:
        if not re.fullmatch(r"[A-Za-z0-9.-]+", parsed.hostname or ""):
            raise ValueError("Invalid callback hostname.") from None
    if (
        not parsed.hostname
        or parsed.username
        or parsed.password
        or "#" in url
        or parsed.hostname.endswith(".")
        or len(url) > 2048
        or (
            parsed.scheme != "https"
            and not (
                application_type == "native"
                and parsed.scheme == "http"
                and parsed.hostname in {"127.0.0.1", "::1", "localhost"}
            )
        )
    ):
        raise ValueError("Unsupported redirect URI.")


class RegisteredClient(OAuthClientInformationFull):
    """Only native literal-loopback ports may vary. Host, scheme, path and query do not."""

    def validate_redirect_uri(self, redirect_uri: AnyUrl | None) -> AnyUrl:
        if redirect_uri is not None and self.application_type == "native":
            value = str(redirect_uri)
            valid_redirect(value, "native")
            parsed = urlsplit(value)
            for registered in self.redirect_uris or []:
                original = urlsplit(str(registered))
                if (
                    loopback(value)
                    and loopback(str(registered))
                    and parsed.hostname == original.hostname
                    and parsed.path == original.path
                    and parsed.query == original.query
                ):
                    return redirect_uri
        return super().validate_redirect_uri(redirect_uri)


def registration_key(client_id: str) -> Key:
    return Key(f"CLIENT#{hashlib.sha256(client_id.encode()).hexdigest()}")


def metadata_hash(client: RegisteredClient) -> str:
    return hashlib.sha256(
        json.dumps(client.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


class Clients:
    def __init__(
        self,
        store: StateStore,
        now: Callable[[], int],
        issuer: str,
        fetch: Callable[[str], dict[str, Any]],
        pre_registered: list[OAuthClientInformationFull] | None = None,
        *,
        metadata_hosts: set[str] | None = None,
        metadata_documents: set[str] | None = None,
    ) -> None:
        self.store, self.now, self.issuer, self.fetch = store, now, issuer, fetch
        self.limits = RateLimits(store, now)
        self.cache = ClientMetadataCache(store, now, metadata_hosts or set(), metadata_documents)
        self.first_party_ids = {client.client_id for client in pre_registered or []}
        self.pre_registered = {
            client.client_id: self.validate(client) for client in pre_registered or []
        }

    def validate(self, info: OAuthClientInformationFull) -> RegisteredClient:
        if (
            info.token_endpoint_auth_method != "none"
            or info.client_secret
            or info.application_type not in {"native", "web"}
            or not info.redirect_uris
            or not 1 <= len(info.redirect_uris) <= 8
            or not info.client_name
            or len(info.client_name) > 120
            or set(info.grant_types) - {"authorization_code", "refresh_token"}
            or "authorization_code" not in info.grant_types
            or info.response_types != ["code"]
            or (info.scope is not None and set(info.scope.split()) != {SCOPE})
        ):
            raise ValueError("Only registered public code/PKCE clients are supported.")
        validate_name(info.client_name, first_party=info.client_id in self.first_party_ids)
        for redirect in info.redirect_uris:
            valid_redirect(str(redirect), info.application_type)
            target = urlsplit(str(redirect))
            source = urlsplit(self.issuer)
            if (target.scheme, target.netloc) == (
                source.scheme,
                source.netloc,
            ) and info.client_id not in self.first_party_ids:
                raise ValueError("First-party callbacks require a pre-registered client.")
        return RegisteredClient.model_validate(
            {**info.model_dump(mode="json"), "scope": SCOPE, "issuer": self.issuer}
        )

    def register(
        self, info: OAuthClientInformationFull, context: AuditContext, *, network: str | None = None
    ) -> None:
        # DCR cannot install a URL client ID or overwrite an existing registration.
        if not info.client_id or len(info.client_id) > 128 or ":" in info.client_id:
            raise ValueError("Invalid assigned client identifier.")
        if info.client_id in self.pre_registered:
            raise ValueError("A pre-registered client cannot be replaced.")
        client = self.validate(info)
        expires = self.now() + REGISTRATION_SECONDS
        self.limits.charge(
            [
                Limit("register-global", "all", 1000, 86400, 100),
                *([Limit("register-network", network, 100, 86400, 10)] if network else []),
            ],
            changes=(
                Change(
                    registration_key(client.client_id),
                    None,
                    {
                        "client": client.model_dump(mode="json"),
                        "expires_at": expires,
                        "kind": "dcr",
                    },
                    expires + 86400,
                ),
                audit_change(
                    self.now(), context, "client.registered", None, client_id=client.client_id
                ),
            ),
        )

    def get(
        self,
        client_id: str,
        *,
        ip_fingerprint: str | None = None,
        network: str | None = None,
        fetch_allowed: bool = True,
    ) -> RegisteredClient | None:
        if not client_id or len(client_id) > 2048:
            return None
        if client_id in self.pre_registered:
            return self.pre_registered[client_id]
        if client_id.startswith("https://"):
            data = self.cache.get(
                client_id,
                lambda: self._fetch_client(client_id).model_dump(mode="json"),
                ip_fingerprint,
                network=network,
                fetch_allowed=fetch_allowed,
            )
            return self.validate(OAuthClientInformationFull.model_validate(data))
        snapshot = self.store.read(registration_key(client_id))
        if snapshot and int(snapshot.value["expires_at"]) > self.now():
            client = self.validate(
                OAuthClientInformationFull.model_validate(snapshot.value["client"])
            )
            if client.client_id != client_id:
                return None
            return client
        return None

    def _fetch_client(self, client_id: str) -> RegisteredClient:
        try:
            data = self.fetch(client_id)
        except ValueError as error:
            raise MetadataUnavailable from error
        if data.get("client_id") != client_id:
            raise ValueError("Client metadata identifier mismatch.")
        allowed_issuers = data.get("authorization_servers")
        if allowed_issuers is not None and (
            not isinstance(allowed_issuers, list) or self.issuer not in allowed_issuers
        ):
            raise ValueError("Client metadata is bound to another authorization server.")
        return self.validate(
            OAuthClientInformationFull.model_validate(
                {
                    **data,
                    "client_id": client_id,
                    "token_endpoint_auth_method": data.get("token_endpoint_auth_method", "none"),
                    "application_type": data.get("application_type", "native"),
                }
            )
        )
