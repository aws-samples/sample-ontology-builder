import asyncio
import hashlib
import json
import time
from types import SimpleNamespace

from mcp.server.auth.provider import AccessToken


def event(user="alice", secret="s" * 48, id=1):
    return {
        "version": "2.0",
        "routeKey": "ANY /api/mcp",
        "rawPath": "/api/mcp",
        "rawQueryString": "",
        "headers": {
            "host": "knoria.example",
            "content-type": "application/json",
            "accept": "application/json, text/event-stream",
            "authorization": f"Bearer {user}",
            "x-knoria-origin": secret,
            "mcp-protocol-version": "2025-11-25",
        },
        "requestContext": {
            "http": {
                "method": "POST",
                "path": "/api/mcp",
                "protocol": "HTTP/1.1",
                "sourceIp": "127.0.0.1",
            },
            "stage": "$default",
        },
        "isBase64Encoded": False,
        "body": json.dumps(
            {
                "jsonrpc": "2.0",
                "id": id,
                "method": "tools/call",
                "params": {"name": "list_projects", "arguments": {}},
            }
        ),
    }


def test_warm_lambda_invocations_have_fresh_session_managers_and_independent_users(
    api_app, auth_config, monkeypatch
):
    from knoria_mcp import lambda_handler

    class Tokens:
        async def verify_token(self, user):
            return AccessToken(
                token=user,
                client_id="app",
                subject=user,
                resource=auth_config.resource_url,
                scopes=[auth_config.scope],
                expires_at=int(time.time()) + 300,
                claims={
                    "iss": auth_config.issuer,
                    "connection_id": "test-connection",
                    "project_ids": None,
                },
            )

    monkeypatch.setattr(
        lambda_handler,
        "get_settings",
        lambda: SimpleNamespace(
            origin_check="enforce", origin_digest=hashlib.sha256(("s" * 48).encode()).hexdigest()
        ),
    )
    monkeypatch.setattr(lambda_handler, "services", lambda: api_app)
    monkeypatch.setattr(lambda_handler, "verifier", lambda: Tokens())
    monkeypatch.setattr(lambda_handler.AuthConfig, "from_env", classmethod(lambda cls: auth_config))
    asyncio.set_event_loop(None)
    try:
        for index, (user, expected) in enumerate(
            [("alice", "alpha"), ("bob", "beta"), ("alice", "alpha")]
        ):
            response = lambda_handler.handler(event(user=user, id=index + 1), None)
            assert response["statusCode"] == 200, response
            result = json.loads(response["body"])["result"]
            assert [p["id"] for p in result["structuredContent"]["projects"]] == [expected]
    finally:
        asyncio.get_event_loop().close()
        asyncio.set_event_loop(None)


def test_origin_verification_happens_before_any_backend_is_built(monkeypatch):
    from knoria_mcp import lambda_handler

    monkeypatch.setattr(
        lambda_handler,
        "get_settings",
        lambda: SimpleNamespace(
            origin_check="enforce", origin_digest=hashlib.sha256(("s" * 48).encode()).hexdigest()
        ),
    )

    def forbidden():
        raise AssertionError("No backend access before origin verification")

    monkeypatch.setattr(lambda_handler, "services", forbidden)
    assert lambda_handler.handler(event(secret="wrong"), None)["statusCode"] == 403


def test_a_cold_start_imports_none_of_the_api_the_tools_call():
    """initialize and tools/list need none of it; it loads on the first tool call."""
    import subprocess
    import sys

    probe = (
        "import sys, knoria_mcp.lambda_handler; "
        "print(sorted(m for m in ('knoria_api.mcp_backend', 'knoria_api.mcp_bridge', "
        "'knoria_api.auth', 'knoria_api.app') if m in sys.modules))"
    )
    loaded = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
        env={**__import__("os").environ, "KNORIA_AUTH_MODE": "dev"},
    ).stdout.strip()
    assert loaded == "[]"


def test_a_request_is_logged_by_its_method_names_only():
    import base64
    import json

    from knoria_mcp.lambda_handler import request_shape

    body = json.dumps(
        [{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"secret": "x"}}]
    )
    shape = request_shape(
        {
            "requestContext": {"http": {"method": "POST"}},
            "body": base64.b64encode(body.encode()).decode(),
            "isBase64Encoded": True,
        }
    )
    assert shape == {"http_method": "POST", "rpc_methods": ["tools/call"]}
    assert request_shape({"requestContext": {"http": {"method": "GET"}}}) == {
        "http_method": "GET",
        "rpc_methods": [],
    }
    assert request_shape({"body": "{not json"})["rpc_methods"] == ["unparsed"]


def test_a_listen_is_answered_at_once_as_unsupported(monkeypatch):
    """Lambda cannot stream: a held listen ran 28 s and the client waited on it."""
    from knoria_mcp import lambda_handler

    monkeypatch.setattr(
        lambda_handler,
        "get_settings",
        lambda: SimpleNamespace(
            origin_check="enforce", origin_digest=hashlib.sha256(("s" * 48).encode()).hexdigest()
        ),
    )
    monkeypatch.setattr(
        lambda_handler,
        "create_app",
        lambda **_: (_ for _ in ()).throw(AssertionError("answered before the app")),
    )
    listen = event(id=7) | {
        "body": json.dumps({"jsonrpc": "2.0", "id": 7, "method": "subscriptions/listen"})
    }
    started = time.monotonic()
    response = lambda_handler.handler(listen, None)
    assert time.monotonic() - started < 1
    assert response["statusCode"] == 200
    assert json.loads(response["body"]) == {
        "jsonrpc": "2.0",
        "id": 7,
        "error": {"code": -32601, "message": "subscriptions/listen is not supported"},
    }
    # Origin is still checked first.
    assert lambda_handler.handler(listen | event(secret="wrong", id=7), None)["statusCode"] == 403
