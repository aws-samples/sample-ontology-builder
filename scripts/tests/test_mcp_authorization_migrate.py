import json
import sys
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.mcp_oauth import DynamoOAuthState
from application.mcp_oauth.connections import AuditContext, Connections

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    from mcp_authorization_migrate import migrate_record
finally:
    sys.path.pop(0)


@pytest.fixture
def tables(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        for name in ["old-projects", "new-authorization"]:
            boto3.client("dynamodb").create_table(
                TableName=name,
                BillingMode="PAY_PER_REQUEST",
                AttributeDefinitions=[
                    {"AttributeName": key, "AttributeType": "S"} for key in ("PK", "SK")
                ],
                KeySchema=[
                    {"AttributeName": "PK", "KeyType": "HASH"},
                    {"AttributeName": "SK", "KeyType": "RANGE"},
                ],
            )
        source = boto3.resource("dynamodb").Table("old-projects")
        item = {
            "PK": "MCP_CLIENT#old-client",
            "SK": "ACCESS",
            "grant": json.dumps(
                {
                    "client_id": "old-client",
                    "owner": "alice",
                    "project_ids": ["one"],
                    "created_at": "2026-11-01T00:00:00Z",
                }
            ),
        }
        source.put_item(Item=item)
        yield source, DynamoOAuthState("new-authorization"), item


def test_migration_is_inactive_idempotent_and_does_not_restore_revoked_references(tables):
    source, target, item = tables
    args = (source.name, target, item, "https://knoria.example/api/mcp", "operator", 1000)
    assert migrate_record(*args, apply=False) == "to_import"
    connections = Connections(target, lambda: 1000)
    assert connections.previous("alice") == []
    assert migrate_record(*args, apply=True) == "imported"
    reference = connections.previous("alice")[0]
    assert reference.scope.project_ids == ("one",)
    assert reference.status == "reauthorization_required"
    assert connections.owner("alice")[1].connections == ()
    assert connections.active(reference.id) is None
    assert migrate_record(*args, apply=True) == "already_imported"
    connections.revoke(
        "alice",
        reference.id,
        AuditContext(actor_type="user", actor_id="alice", request_id="remove"),
    )
    assert connections.previous("alice") == []
    assert migrate_record(*args, apply=True) == "already_imported"
    assert source.get_item(Key={"PK": item["PK"], "SK": "ACCESS"})["Item"] == item


def test_source_changed_during_migration_never_creates_a_reference(tables):
    source, target, item = tables
    source.delete_item(Key={"PK": item["PK"], "SK": "ACCESS"})
    assert (
        migrate_record(
            source.name,
            target,
            item,
            "https://knoria.example/api/mcp",
            "operator",
            1000,
            apply=True,
        )
        == "source_changed"
    )
    assert Connections(target, lambda: 1000).previous("alice") == []
