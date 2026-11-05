"""Who is calling. Every route except /health requires a principal."""

from dataclasses import dataclass
from typing import Annotated, Protocol

import jwt
from fastapi import Depends, HTTPException, Request

from application.settings import Settings


@dataclass(frozen=True)
class Principal:
    sub: str
    username: str
    # Set only from verified claims; bounds a realtime ticket's connection lifetime.
    expires_at: int | None = None


class Unauthenticated(Exception):
    pass


class Authenticator(Protocol):
    def authenticate(self, authorization: str) -> Principal: ...


class CognitoAuthenticator:
    """Verifies Cognito access tokens: signature, issuer, expiry, client and token use."""

    def __init__(self, settings: Settings) -> None:
        self._issuer = settings.cognito_issuer
        self._client_id = settings.cognito_client_id
        self._keys = jwt.PyJWKClient(f"{self._issuer}/.well-known/jwks.json", cache_keys=True)

    def authenticate(self, authorization: str) -> Principal:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise Unauthenticated("missing bearer token")
        try:
            key = self._keys.get_signing_key_from_jwt(token)
            # Access tokens carry no "aud"; the client is checked through "client_id" below.
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["RS256"],
                issuer=self._issuer,
                options={"require": ["exp", "iss", "sub", "token_use"], "verify_aud": False},
            )
        except (jwt.PyJWTError, jwt.PyJWKClientError) as error:
            raise Unauthenticated(str(error)) from error
        if claims["token_use"] != "access" or claims.get("client_id") != self._client_id:
            raise Unauthenticated("not an access token for this client")
        return Principal(
            sub=claims["sub"],
            username=claims.get("username", claims["sub"]),
            expires_at=int(claims["exp"]),
        )


class DevAuthenticator:
    """Local development only: every request is the same fixed user.

    `sub` lets a local API act as a real account against deployed data
    (`mise run dev-live`); it defaults to a user no deployed project knows.
    """

    def __init__(self, sub: str = "dev-user") -> None:
        self.principal = Principal(sub=sub, username="developer")

    def authenticate(self, authorization: str) -> Principal:
        return self.principal


def build_authenticator(settings: Settings) -> Authenticator:
    if settings.auth_mode == "dev":
        return DevAuthenticator(settings.dev_sub)
    return CognitoAuthenticator(settings)


def current_principal(request: Request) -> Principal:
    authenticator: Authenticator = request.app.state.authenticator
    try:
        principal = authenticator.authenticate(request.headers.get("authorization", ""))
        # The request log records only the verified opaque subject, never the token.
        request.state.actor = principal.sub
        return principal
    except Unauthenticated as error:
        raise HTTPException(401, "로그인이 필요합니다.") from error


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]
