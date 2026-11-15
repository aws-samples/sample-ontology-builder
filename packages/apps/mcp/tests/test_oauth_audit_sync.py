import json
from types import SimpleNamespace

from application.mcp_oauth.connections import (
    AuditContext,
    Connections,
    Scope,
    audit_change,
    owner_key,
)
from application.mcp_oauth.state import Change, MemoryStateStore
from knoria_mcp import oauth_audit, oauth_identity_sync


def test_audit_delivery_never_logs_arbitrary_state_or_extra_secret_fields(capsys):
    event = audit_change(
        1000,
        AuditContext(actor_type="user", actor_id="alice", request_id="a"),
        "owner.connections_revoked",
        None,
        owner="alice",
        owner_epoch=2,
        affected_connections=("one",),
    )

    def record(pk, value, seq):
        return {
            "eventName": "INSERT",
            "dynamodb": {
                "SequenceNumber": seq,
                "NewImage": {"PK": {"S": pk}, "value": {"S": json.dumps(value)}},
            },
        }

    response = oauth_audit.handler(
        {
            "Records": [
                record("CODE#secret", {"code": "never-log"}, "1"),
                record(event.key.pk, event.value, "2"),
                record("AUDIT#malformed", event.value | {"token": "never-log"}, "3"),
            ]
        },
        None,
    )
    output = capsys.readouterr().out
    assert "never-log" not in output
    assert json.loads(output)["affected_connections"] == ["one"]
    assert response == {"batchItemFailures": [{"itemIdentifier": "3"}]}


def test_disable_and_reenable_never_restore_old_grants_and_duplicate_events_are_idempotent(
    monkeypatch,
):
    state = MemoryStateStore()
    connections = Connections(state, lambda: 1000)
    context = AuditContext(actor_type="user", actor_id="alice", request_id="a")
    connection = connections.reserve(
        "alice", "app", "https://knoria.example/api/mcp", Scope(mode="all"), context
    )
    snap, owner = connections.owner("alice")
    state.commit(
        [
            Change(
                owner_key("alice"),
                snap.version,
                owner.model_copy(update={"upstream_username": "Alice"}).model_dump(mode="json"),
            )
        ]
    )
    enabled = [False]

    class Accounts:
        def canonical_username(self, username):
            return username

        def __init__(self, *_):
            pass

        def page(self, **_):
            return [connections.owner("alice")[1]], None

        def status(self, _):
            return SimpleNamespace(enabled=enabled[0], revision=1000)

    monkeypatch.setattr(oauth_identity_sync, "DynamoOAuthState", lambda _: state)
    monkeypatch.setattr(oauth_identity_sync, "OAuthAccounts", Accounts)
    monkeypatch.setattr(
        oauth_identity_sync,
        "get_settings",
        lambda: SimpleNamespace(mcp_auth_table_name="table", cognito_user_pool_id="pool"),
    )
    monkeypatch.setattr(oauth_identity_sync.time, "time", lambda: 1000)
    event = {
        "id": "event",
        "source": "aws.cognito-idp",
        "detail": {
            "eventID": "disable-1",
            "eventName": "AdminDisableUser",
            "requestParameters": {"userPoolId": "pool", "username": "Alice"},
        },
    }
    oauth_identity_sync.handler(event, None)
    disabled = connections.owner("alice")[1]
    assert not disabled.active and disabled.connections == ()
    oauth_identity_sync.handler(event, None)
    assert connections.owner("alice")[1].epoch == disabled.epoch
    enabled[0] = True
    oauth_identity_sync.handler({"source": "aws.events", "id": "tick"}, None)
    reopened = connections.owner("alice")[1]
    assert (
        reopened.active and reopened.connections == () and reopened.epoch > connection.owner_epoch
    )


def test_event_scan_has_its_own_checkpoint_and_cannot_skip_scheduled_accounts(monkeypatch):
    from application.mcp_oauth.state import Key
    from application.mcp_oauth.tokens import secret_digest

    state = MemoryStateStore()
    scheduled = Key("SYNC#COGNITO")
    assert state.commit([Change(scheduled, None, {"cursor": "scheduled-page"})])
    seen = []

    class Accounts:
        def __init__(self, *_):
            pass

        def page(self, **kwargs):
            seen.append(kwargs["cursor"])
            return [], "event-next-page"

    monkeypatch.setattr(oauth_identity_sync, "DynamoOAuthState", lambda _: state)
    monkeypatch.setattr(oauth_identity_sync, "OAuthAccounts", Accounts)
    monkeypatch.setattr(
        oauth_identity_sync,
        "get_settings",
        lambda: SimpleNamespace(mcp_auth_table_name="table", cognito_user_pool_id="pool"),
    )
    ticks = iter([0, 46, 100, 146, 200, 246])
    monkeypatch.setattr(oauth_identity_sync.time, "monotonic", lambda: next(ticks))
    event = {
        "source": "aws.cognito-idp",
        "id": "redacted-event",
        "detail": {"eventName": "AdminDisableUser", "requestParameters": {"userPoolId": "pool"}},
    }
    oauth_identity_sync.handler(event, None)
    assert seen == [None]
    assert state.read(scheduled).value["cursor"] == "scheduled-page"
    event_key = Key(f"SYNC#COGNITO#{secret_digest('redacted-event')}")
    assert state.read(event_key).value["cursor"] == "event-next-page"
    oauth_identity_sync.handler(event, None)
    assert seen[-1] == "event-next-page"
    oauth_identity_sync.handler({"source": "aws.events", "id": "tick"}, None)
    assert seen[-1] == "scheduled-page"
