"""MCP SDK provider. SDK handles OAuth parsing/PKCE; Knoria owns binding and atomic state."""

import asyncio
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Literal

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    IdentityAssertionParams,
    RefreshToken,
    RegistrationError,
    TokenError,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl

from application.mcp_oauth.connections import AuditContext
from application.mcp_oauth.rate_limits import Limit, RateLimits, client_limit
from application.mcp_oauth.tokens import SCOPE, InvalidGrant, Tokens
from knoria_mcp.oauth_clients import Clients, RegisteredClient
from knoria_mcp.oauth_login import BadLogin, Logins
from knoria_mcp.oauth_names import ReservedName
from knoria_mcp.oauth_verifier import KnoriaTokenVerifier


@dataclass
class RequestContext:
    path: str
    parameters: dict[str, str]
    audit: AuditContext
    ip_fingerprint: str
    language: Literal["ko", "en", "ja"] = "en"
    project_hint: str | None = None
    browser_slot: int = 0
    charged_clients: set[str] = field(default_factory=set)
    invalid_counted: bool = False
    network_fingerprint: str | None = None


current_request: ContextVar[RequestContext] = ContextVar("mcp_authorization_request")


class BoundRefresh(RefreshToken):
    connection_id: str
    resource: str


class Provider:
    def __init__(
        self,
        clients: Clients,
        logins: Logins,
        tokens: Tokens,
        verifier: KnoriaTokenVerifier,
        limits: RateLimits,
    ) -> None:
        self.clients, self.logins, self.tokens = clients, logins, tokens
        self.verifier, self.limits = verifier, limits

    async def get_client(self, client_id: str) -> RegisteredClient | None:
        context = current_request.get()
        client = None
        if context.path.endswith(("/token", "/revoke")):
            client = await self._pinned_client(client_id, context)
        if client is None:
            try:
                client = await asyncio.to_thread(
                    self.clients.get,
                    client_id,
                    ip_fingerprint=context.ip_fingerprint,
                    network=context.network_fingerprint,
                    fetch_allowed=not context.path.endswith(("/token", "/revoke")),
                )
            except ValueError:
                return None
        if client and client_id not in context.charged_clients:
            await asyncio.to_thread(self.limits.charge, [client_limit(context.path, client_id)])
            context.charged_clients.add(client_id)
        return client

    async def _pinned_client(
        self, client_id: str, context: RequestContext
    ) -> RegisteredClient | None:
        params = context.parameters
        code = params.get("code") if params.get("grant_type") == "authorization_code" else None
        raw = code or params.get("refresh_token") or params.get("token")
        if not raw:
            return None
        try:
            loaded = await asyncio.to_thread(
                self.tokens.code if code else self.tokens.refresh, raw, client_id
            )
        except InvalidGrant:
            loaded = None  # A JWT is not an opaque refresh token; try bearer verification below.
        connection_id = loaded[1].connection_id if loaded else None
        if connection_id is None and context.path.endswith("/revoke"):
            access = await self.verifier.verify_token(raw)
            if access and access.client_id == client_id:
                connection_id = (access.claims or {}).get("connection_id")
        pair = (
            await asyncio.to_thread(self.tokens.connections.get, connection_id)
            if connection_id
            else None
        )
        if pair and pair[1].client_id == client_id and pair[1].client_metadata:
            client = self.clients.validate(RegisteredClient.model_validate(pair[1].client_metadata))
            return client if client.client_id == client_id else None
        return None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        try:
            await asyncio.to_thread(
                self.clients.register,
                client_info,
                current_request.get().audit,
                network=current_request.get().network_fingerprint,
            )
        except ReservedName as error:
            raise RegistrationError(
                "invalid_client_metadata",
                "This app name contains a reserved Knoria or Amazon Quick brand. "
                "Choose another server alias.",
            ) from error
        except ValueError as error:
            raise RegistrationError(
                "invalid_client_metadata",
                "Only public PKCE clients with valid callbacks are supported.",
            ) from error

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        context = current_request.get()
        if params.resource != self.tokens.resource:
            raise AuthorizeError("invalid_target", "The requested resource is not supported.")
        if context.parameters.get("code_challenge_method") != "S256" or not context.parameters.get(
            "redirect_uri"
        ):
            raise AuthorizeError(
                "invalid_request", "An explicit redirect URI and S256 are required."
            )
        if set(params.scopes or []) != {SCOPE}:
            raise AuthorizeError("invalid_scope", "The requested scope is not supported.")
        try:
            return await asyncio.to_thread(
                self.logins.create,
                RegisteredClient.model_validate(client.model_dump()),
                params,
                language=context.language,
                project_hint=context.project_hint,
                browser_slot=context.browser_slot,
            )
        except (BadLogin, ValueError) as error:
            raise AuthorizeError(
                "invalid_request", "The authorization request is invalid."
            ) from error

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        try:
            loaded = await asyncio.to_thread(self.tokens.code, authorization_code, client.client_id)
        except InvalidGrant:
            await self._invalid_grant()
            return None
        if loaded is None:
            await self._invalid_grant()
            return None
        _, code = loaded
        return AuthorizationCode(
            code=authorization_code,
            scopes=[SCOPE],
            # Used codes must still pass the SDK's PKCE/redirect checks before
            # the exchange detects replay, including after their original expiry.
            expires_at=max(code.expires_at, self.tokens.now() + 60)
            if code.used
            else code.expires_at,
            client_id=code.client_id,
            code_challenge=code.challenge,
            redirect_uri=AnyUrl(code.redirect_uri),
            redirect_uri_provided_explicitly=True,
            resource=code.resource,
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        context = current_request.get()
        resource = context.parameters.get("resource")
        if resource != self.tokens.resource or resource != authorization_code.resource:
            raise TokenError("invalid_target", "The requested resource is not supported.")
        try:
            issued = await asyncio.to_thread(
                self.tokens.exchange_code,
                authorization_code.code,
                client.client_id,
                resource,
                context.audit.model_copy(
                    update={"actor_type": "client", "actor_id": client.client_id}
                ),
                allow_refresh="refresh_token" in client.grant_types,
            )
        except InvalidGrant as error:
            await self._invalid_grant()
            raise TokenError(
                "invalid_grant", "The authorization code is no longer valid."
            ) from error
        return OAuthToken(
            access_token=issued.access_token,
            refresh_token=issued.refresh_token,
            expires_in=issued.expires_in,
            scope=SCOPE,
        )

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> BoundRefresh | None:
        try:
            loaded = await asyncio.to_thread(self.tokens.refresh, refresh_token, client.client_id)
        except InvalidGrant:
            await self._invalid_grant()
            return None
        if loaded is None:
            await self._invalid_grant()
            return None
        _, stored = loaded
        context = current_request.get()
        resource = context.parameters.get("resource", stored.resource)
        if stored.used and context.path.endswith("/token") and resource == stored.resource:
            # The SDK checks expiry before exchange_refresh_token. Detect a bound
            # replay here as well, while its retained tombstone still exists.
            try:
                await asyncio.to_thread(
                    self.tokens.exchange_refresh,
                    refresh_token,
                    client.client_id,
                    resource,
                    context.audit,
                )
            except InvalidGrant:
                await self._invalid_grant()
                return None
        return BoundRefresh(
            token=refresh_token,
            client_id=stored.client_id,
            scopes=[SCOPE],
            expires_at=stored.expires_at,
            connection_id=stored.connection_id,
            resource=stored.resource,
        )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: BoundRefresh, scopes: list[str]
    ) -> OAuthToken:
        context = current_request.get()
        resource = context.parameters.get("resource", refresh_token.resource)
        if resource != self.tokens.resource or resource != refresh_token.resource:
            raise TokenError("invalid_target", "The requested resource is not supported.")
        if set(scopes) != {SCOPE}:
            raise TokenError("invalid_scope", "The requested scope is not supported.")
        await asyncio.to_thread(
            self.limits.charge,
            [Limit("token-connection", refresh_token.connection_id, 12, 60, 4)],
        )
        try:
            issued = await asyncio.to_thread(
                self.tokens.exchange_refresh,
                refresh_token.token,
                client.client_id,
                resource,
                context.audit.model_copy(
                    update={"actor_type": "client", "actor_id": client.client_id}
                ),
            )
        except InvalidGrant as error:
            await self._invalid_grant()
            raise TokenError("invalid_grant", "The refresh token is no longer valid.") from error
        return OAuthToken(
            access_token=issued.access_token,
            refresh_token=issued.refresh_token,
            expires_in=issued.expires_in,
            scope=SCOPE,
        )

    async def _invalid_grant(self) -> None:
        context = current_request.get()
        if context.invalid_counted or not context.path.endswith("/token"):
            return
        context.invalid_counted = True
        await asyncio.to_thread(
            self.limits.charge,
            [Limit("token-invalid-ip", context.ip_fingerprint, 10, 60, 2)],
        )

    async def load_access_token(self, token: str) -> AccessToken | None:
        return await self.verifier.verify_token(token)

    async def revoke_token(self, token: AccessToken | BoundRefresh) -> None:
        context = current_request.get()
        owner: str | None
        identifier: str | None
        if isinstance(token, BoundRefresh):
            found = await asyncio.to_thread(self.tokens.connections.get, token.connection_id)
            if found is None or found[1].client_id != token.client_id:
                return
            owner, identifier = found[1].owner, token.connection_id
        else:
            owner = token.subject
            identifier = (token.claims or {}).get("connection_id")
            if not owner or not isinstance(identifier, str):
                return
        await asyncio.to_thread(
            self.tokens.connections.revoke, owner, identifier, context.audit, reason="oauth_revoke"
        )

    async def exchange_identity_assertion(
        self, client: OAuthClientInformationFull, params: IdentityAssertionParams
    ) -> OAuthToken:
        raise TokenError("unsupported_grant_type", "Identity assertion grants are not enabled.")
