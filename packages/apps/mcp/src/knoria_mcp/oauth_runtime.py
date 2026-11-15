"""Production authorization server composition. It has one upstream Cognito login client."""

import json
import os
import time
from functools import cache
from urllib.parse import urlsplit

from mcp.shared.auth import OAuthClientInformationFull
from pydantic import AnyUrl
from starlette.applications import Starlette

from adapters.mcp_oauth_accounts import CognitoUserStatus
from adapters.mcp_oauth_keys import KmsLoginCipher, KmsOAuthSigner
from adapters.mcp_oauth_metadata import fetch_client_metadata
from adapters.mcp_oauth_secrets import OAuthSecrets
from adapters.persistence.mcp_oauth import DynamoOAuthState
from adapters.persistence.repository import DynamoProjectRepository
from application.mcp_oauth.rate_limits import RateLimits
from application.mcp_oauth.tokens import SCOPE, Tokens
from application.settings import get_settings
from knoria_mcp.auth import AuthConfig
from knoria_mcp.oauth_clients import Clients
from knoria_mcp.oauth_http import create_http_app
from knoria_mcp.oauth_identity import CognitoIdentity
from knoria_mcp.oauth_login import Logins
from knoria_mcp.oauth_provider import Provider
from knoria_mcp.oauth_public_keys import PublicKeys
from knoria_mcp.oauth_verifier import KnoriaTokenVerifier


def required(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise ValueError(f"{name} is required.")
    return value


@cache
def create_app() -> Starlette:
    settings = get_settings()
    config = AuthConfig.from_env()
    if not settings.mcp_auth_table_name or not settings.table_name:
        raise ValueError("The authorization and project tables are required.")
    if not settings.origin_digest:
        raise ValueError("The authorization origin digest is required.")
    key_arns = json.loads(required("KNORIA_MCP_PUBLIC_KEYS"))
    if (
        not isinstance(key_arns, dict)
        or set(key_arns) != set(config.allowed_key_ids)
        or not all(isinstance(value, str) for value in key_arns.values())
    ):
        raise ValueError("The publishing and verification key rings must match.")
    kid = required("KNORIA_MCP_SIGNING_KID")
    if kid not in key_arns:
        raise ValueError("The signing key must be published before use.")
    signer = KmsOAuthSigner(key_arns[kid], kid)
    cipher = KmsLoginCipher(required("KNORIA_MCP_LOGIN_ENCRYPTION_KEY"))
    login_client = required("KNORIA_MCP_LOGIN_CLIENT_ID")
    secrets = OAuthSecrets(required("KNORIA_MCP_AUTH_SECRET_ARN"), login_client)
    domain = required("KNORIA_MCP_LOGIN_DOMAIN")
    identity = CognitoIdentity(
        settings.cognito_issuer,
        domain,
        login_client,
        secrets.client_secret,
        f"{config.issuer}/oauth/mcp/callback",
        status=CognitoUserStatus(settings.cognito_user_pool_id).read,
    )
    state = DynamoOAuthState(settings.mcp_auth_table_name)

    def now() -> int:
        return int(time.time())

    public_keys = PublicKeys(key_arns)
    tokens = Tokens(state, signer, now, config.issuer, config.resource_url, signing_kid=kid)
    callbacks = json.loads(os.environ.get("KNORIA_MCP_QUICK_CALLBACKS", "[]"))
    callbacks = list(dict.fromkeys([f"{config.issuer}/mcp/callback", *callbacks]))
    quick = OAuthClientInformationFull(
        client_id="knoria-quick",
        client_name="Knoria / Amazon Quick",
        application_type="native",
        redirect_uris=[AnyUrl(url) for url in callbacks],
        token_endpoint_auth_method="none",
        grant_types=["authorization_code"],
        scope=SCOPE,
    )
    hosts = json.loads(os.environ.get("KNORIA_MCP_CIMD_HOSTS", "[]"))
    if not isinstance(hosts, list) or not all(isinstance(host, str) for host in hosts):
        raise ValueError("CIMD hosts must be an explicit JSON list.")
    documents = json.loads(os.environ.get("KNORIA_MCP_CIMD_DOCUMENTS", "[]"))
    if not isinstance(documents, list) or not all(isinstance(url, str) for url in documents):
        raise ValueError("CIMD documents must be an explicit JSON list.")
    clients = Clients(
        state,
        now,
        config.issuer,
        fetch_client_metadata,
        [quick],
        metadata_hosts=set(hosts),
        metadata_documents=set(documents),
    )
    logins = Logins(
        state,
        tokens,
        clients,
        DynamoProjectRepository(settings.table_name),
        identity,
        cipher,
        now,
        config.issuer,
    )
    verifier = KnoriaTokenVerifier(
        config.issuer,
        config.resource_url,
        set(key_arns),
        tokens.connections,
        keys=public_keys,
        now=now,
    )
    provider = Provider(clients, logins, tokens, verifier, RateLimits(state, now))
    return create_http_app(
        provider,
        config.issuer,
        domain,
        secrets.ip_hmac_key,
        lambda: public_keys.document,
        allowed_hosts={urlsplit(config.issuer).netloc, *config.allowed_hosts},
    )
