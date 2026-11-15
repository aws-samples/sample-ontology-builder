import json
from io import BytesIO
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from adapters.mcp_management import McpManagement
from application.mcp_oauth.connections import AuditContext, Connections, Scope
from application.mcp_oauth.state import MemoryStateStore
from knoria_mcp.oauth_management import execute

CONTEXT = AuditContext(actor_type="user", actor_id="alice", request_id="management-test")


def test_private_management_can_list_and_revoke_but_cannot_create_or_widen_grants():
    service = Connections(MemoryStateStore(), lambda: 1000)
    alice = service.reserve("alice", "app", "https://example/api/mcp", Scope(mode="all"), CONTEXT)
    bob = service.reserve("bob", "app", "https://example/api/mcp", Scope(mode="all"), CONTEXT)
    command = {"kind": "mcp_connection_management", "owner": "alice", "request_id": "test"}
    assert (
        execute(command | {"action": "revoke", "connection_id": bob.id}, service)["result"] is False
    )
    assert execute(command | {"action": "list"}, service)["result"][0]["id"] == alice.id
    for forged in [
        {"action": "approve"},
        {"action": "enable"},
        {"action": "revoke_all", "scope": "all"},
        {"action": "revoke_all", "owner_epoch": 0},
        {"action": "list", "requestContext": {"http": {"method": "POST"}}},
    ]:
        with pytest.raises(ValidationError):
            execute(command | forged, service)
    execute(command | {"action": "revoke_all"}, service)
    assert service.listed("alice", CONTEXT) == []
    assert len(service.listed("bob", CONTEXT)) == 1


def test_api_adapter_uses_only_the_pinned_lambda_and_does_not_write_state():
    received = []

    def invoke(**kwargs):
        received.append(kwargs)
        return {"StatusCode": 200, "Payload": BytesIO(json.dumps({"result": True}).encode())}

    api = McpManagement("pinned-authority", SimpleNamespace(invoke=invoke))
    assert api.revoke("alice", "connection", CONTEXT)
    assert received[0]["FunctionName"] == "pinned-authority"
    assert json.loads(received[0]["Payload"]) == {
        "kind": "mcp_connection_management",
        "action": "revoke",
        "owner": "alice",
        "connection_id": "connection",
        "request_id": CONTEXT.request_id,
    }
    assert not hasattr(api, "store")


def test_management_handler_rejects_http_events_before_loading_any_runtime(monkeypatch):
    from knoria_mcp import oauth_management

    monkeypatch.setattr(
        oauth_management, "get_settings", lambda: pytest.fail("HTTP event reached runtime")
    )
    assert oauth_management.handler(
        {"requestContext": {"http": {"method": "POST"}}, "rawPath": "/oauth/mcp/token"}, None
    ) == {"error": "invalid_management_command"}


def test_management_writes_need_only_conditional_put_permission():
    class State(MemoryStateStore):
        def commit(self, changes):
            assert all(change.value is not None and not change.check_only for change in changes)
            return super().commit(changes)

    service = Connections(State(), lambda: 1000)
    connection = service.reserve(
        "alice", "app", "https://example/api/mcp", Scope(mode="all"), CONTEXT
    )
    command = {"kind": "mcp_connection_management", "owner": "alice", "request_id": "permissions"}
    assert execute(command | {"action": "list"}, service)["result"]
    assert execute(command | {"action": "revoke", "connection_id": connection.id}, service)[
        "result"
    ]
    execute(command | {"action": "previous"}, service)
    execute(command | {"action": "revoke_all"}, service)
