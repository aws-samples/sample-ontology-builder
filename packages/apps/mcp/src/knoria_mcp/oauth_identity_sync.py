"""Cognito status events revoke grants; periodic enumeration catches missed events."""

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from adapters.mcp_oauth_accounts import OAuthAccounts
from adapters.persistence.mcp_oauth import DynamoOAuthState
from application.mcp_oauth.connections import AuditContext, Connections, Owner
from application.mcp_oauth.state import Change, Key
from application.mcp_oauth.tokens import secret_digest
from application.settings import get_settings


def handler(event: dict[str, Any], _context: Any) -> None:
    settings = get_settings()
    state = DynamoOAuthState(settings.mcp_auth_table_name)

    def now() -> int:
        return int(time.time())

    connections = Connections(state, now)
    accounts = OAuthAccounts(settings.mcp_auth_table_name, settings.cognito_user_pool_id)
    username = None
    detail = event.get("detail", {})
    action = detail.get("eventName")
    if event.get("source") == "aws.cognito-idp":
        params = detail.get("requestParameters") or {}
        if params.get("userPoolId") != settings.cognito_user_pool_id:
            return
        if action not in {"AdminDisableUser", "AdminEnableUser", "AdminDeleteUser"}:
            return
        username = params.get("username")
        if not isinstance(username, str) or not username:
            username = None
        else:
            username = accounts.canonical_username(username)
    elif event.get("source") != "aws.events":
        raise ValueError("Only Cognito events or scheduled reconciliation are accepted.")
    event_id = str(detail.get("eventID") or event.get("id", "scheduled"))
    audit = AuditContext(
        actor_type="system",
        actor_id=str((detail.get("userIdentity") or {}).get("arn") or "cognito-reconciliation"),
        request_id=event_id,
    )
    scheduled = event.get("source") == "aws.events"
    checkpoint_key = Key("SYNC#COGNITO" if scheduled else f"SYNC#COGNITO#{secret_digest(event_id)}")
    checkpoint = state.read(checkpoint_key)
    cursor = checkpoint.value.get("cursor") if checkpoint else None

    def reconcile(owner: Owner) -> None:
        if not owner.upstream_username:
            return
        status = accounts.status(owner)
        connections.synchronize_identity(
            owner.owner,
            audit,
            enabled=status is not None and status.enabled,
            revision=status.revision if status else None,
        )

    deadline = time.monotonic() + 45
    while True:
        owners, after = accounts.page(username=username, cursor=cursor)
        with ThreadPoolExecutor(max_workers=4) as workers:
            # Consume every result. Failures retry without skipping a user's status.
            list(workers.map(reconcile, owners))
        if not username:
            if not state.commit(
                [
                    Change(
                        checkpoint_key,
                        checkpoint.version if checkpoint else None,
                        {"cursor": after},
                        None if scheduled else now() + 86400,
                    )
                ]
            ):
                raise RuntimeError("The identity reconciliation cursor changed concurrently.")
            checkpoint = state.read(checkpoint_key)
        if after is None or time.monotonic() >= deadline:
            return
        cursor = after
