"""Cognito remains the upstream identity provider; its tokens never reach an MCP client."""

import hmac
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
import jwt

from application.mcp_oauth.connections import AccountStatus
from knoria_mcp.oauth_login import BadLogin, LoginIdentity


class CognitoIdentity:
    def __init__(
        self,
        issuer: str,
        domain: str,
        client_id: str,
        client_secret: Callable[[], str],
        callback: str,
        *,
        keys: Any = None,
        status: Callable[[str], AccountStatus | None] | None = None,
        post: Callable[..., httpx.Response] = httpx.post,
    ) -> None:
        for value in (issuer, domain, callback):
            parsed = urlsplit(value)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError("Cognito identity endpoints must be configured HTTPS URLs.")
        if urlsplit(domain).path not in {"", "/"}:
            raise ValueError("The Cognito domain must be an origin.")
        self.issuer, self.domain = issuer.rstrip("/"), domain.rstrip("/")
        self.client_id, self.client_secret, self.callback = client_id, client_secret, callback
        self.keys = keys or jwt.PyJWKClient(
            f"{self.issuer}/.well-known/jwks.json", cache_keys=False, lifespan=300, timeout=5
        )
        self.post = post
        self.status = status

    def authorize_url(self, state: str, nonce: str, challenge: str, language: str = "en") -> str:
        return f"{self.domain}/oauth2/authorize?" + urlencode(
            {
                # Managed login localises its pages by `lang` (ko, en, ja among them).
                "lang": language,
                "response_type": "code",
                "client_id": self.client_id,
                "redirect_uri": self.callback,
                "scope": "openid",
                "prompt": "login",
                "state": state,
                "nonce": nonce,
                "code_challenge_method": "S256",
                "code_challenge": challenge,
            }
        )

    def identity(self, code: str, verifier: str, nonce: str) -> LoginIdentity:
        if not code or len(code) > 4096:
            raise BadLogin
        try:
            response = self.post(
                f"{self.domain}/oauth2/token",
                data={
                    "grant_type": "authorization_code",
                    "client_id": self.client_id,
                    "redirect_uri": self.callback,
                    "code": code,
                    "code_verifier": verifier,
                },
                auth=httpx.BasicAuth(self.client_id, self.client_secret()),
                timeout=10,
                follow_redirects=False,
            )
            if response.status_code != 200 or len(response.content) > 65536:
                raise BadLogin
            id_token = response.json()["id_token"]
            if not isinstance(id_token, str) or len(id_token) > 16000:
                raise BadLogin
            header = jwt.get_unverified_header(id_token)
            if header.get("alg") != "RS256":
                raise BadLogin
            claims = jwt.decode(
                id_token,
                self.keys.get_signing_key_from_jwt(id_token).key,
                algorithms=["RS256"],
                issuer=self.issuer,
                audience=self.client_id,
                options={
                    "require": [
                        "iss",
                        "aud",
                        "sub",
                        "exp",
                        "iat",
                        "auth_time",
                        "nonce",
                        "token_use",
                    ]
                },
                leeway=30,
            )
            if (
                type(claims["auth_time"]) is not int
                or claims["auth_time"] > claims["iat"] + 30
                or claims["aud"] != self.client_id
                or claims["token_use"] != "id"
                or not isinstance(claims["nonce"], str)
                or not hmac.compare_digest(claims["nonce"].encode(), nonce.encode())
                or not isinstance(claims["sub"], str)
                or not 1 <= len(claims["sub"]) <= 240
            ):
                raise BadLogin
            username = claims.get("cognito:username", claims["sub"])
            if not isinstance(username, str) or not 1 <= len(username) <= 240:
                raise BadLogin
            if self.status:
                try:
                    status = self.status(username)
                except Exception as error:
                    raise BadLogin from error
                if status is None or not status.enabled or status.subject != claims["sub"]:
                    raise BadLogin
                return LoginIdentity(
                    subject=status.subject,
                    username=status.username,
                    revision=status.revision,
                    auth_time=claims["auth_time"],
                )
            return LoginIdentity(
                subject=claims["sub"], username=username, auth_time=claims["auth_time"]
            )
        except (httpx.HTTPError, jwt.PyJWTError, ValueError, KeyError, TypeError) as error:
            # No upstream token, response body or client secret becomes a browser error.
            raise BadLogin from error
