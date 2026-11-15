"""MCP authorization state in its own table; conditional writes include the audit outbox."""

import hashlib
import json
import random
import time
from typing import Any

import boto3
from botocore.exceptions import ClientError

from application.mcp_oauth.state import Change, Key, Snapshot, validate_changes

RUNS_AS = {"DynamoOAuthState": ("mcp_auth", "mcp", "mcp_identity_sync", "mcp_management")}


class DynamoOAuthState:
    def __init__(self, table_name: str) -> None:
        self.table = boto3.resource("dynamodb").Table(table_name)

    def read(self, key: Key) -> Snapshot | None:
        item = self.table.get_item(Key={"PK": key.pk, "SK": key.sk}, ConsistentRead=True).get(
            "Item"
        )
        if item is None:
            return None
        return Snapshot(key, int(item["version"]), json.loads(item["value"]))

    def transaction_items(self, changes: list[Change]) -> list[dict[str, Any]]:
        validate_changes(changes)
        writes: list[dict[str, Any]] = []
        for change in changes:
            condition: dict[str, Any] = (
                {"ConditionExpression": "attribute_not_exists(PK)"}
                if change.expected is None
                else {
                    "ConditionExpression": "#version = :expected",
                    "ExpressionAttributeNames": {"#version": "version"},
                    "ExpressionAttributeValues": {":expected": change.expected},
                }
            )
            body = {"TableName": self.table.name, **condition}
            if change.check_only:
                writes.append(
                    {"ConditionCheck": {**body, "Key": {"PK": change.key.pk, "SK": change.key.sk}}}
                )
            elif change.value is None:
                writes.append(
                    {"Delete": {**body, "Key": {"PK": change.key.pk, "SK": change.key.sk}}}
                )
            else:
                item: dict[str, Any] = {
                    "PK": change.key.pk,
                    "SK": change.key.sk,
                    "version": (change.expected or 0) + 1,
                    "value": json.dumps(change.value, ensure_ascii=False, separators=(",", ":")),
                }
                if change.expires_at is not None:
                    item["expires_at"] = change.expires_at
                if change.key.pk.startswith("OWNER#"):
                    item.update(GSI1PK="OWNERS", GSI1SK=change.key.pk)
                    if username := change.value.get("upstream_username"):
                        item.update(
                            GSI2PK=f"USERNAME#{hashlib.sha256(username.encode()).hexdigest()}",
                            GSI2SK=change.key.pk,
                        )
                writes.append({"Put": {**body, "Item": item}})
        return writes

    def commit(self, changes: list[Change]) -> bool:
        writes = self.transaction_items(changes)
        try:
            self.table.meta.client.transact_write_items(TransactItems=writes)
        except ClientError as error:
            reasons = error.response.get("CancellationReasons", [])
            # A timeout, throttling, permissions failure or corrupted request is not an
            # optimistic conflict. In particular it must never authorize a retry fallback.
            if (
                error.response["Error"]["Code"] == "TransactionCanceledException"
                and any(
                    reason.get("Code") in {"ConditionalCheckFailed", "TransactionConflict"}
                    for reason in reasons
                )
                and all(
                    reason.get("Code") in {"None", "ConditionalCheckFailed", "TransactionConflict"}
                    for reason in reasons
                )
            ) or error.response["Error"]["Code"] == "TransactionConflictException":
                # Re-read the winner after a brief bounded jitter. Tokens then detect
                # consumption and revoke replay; throttling and timeouts still fail closed.
                time.sleep(random.uniform(0.005, 0.02))
                return False
            raise
        return True
