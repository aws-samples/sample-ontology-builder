"""Scoped MCP grants, each kept in four items written and removed together:

    MCP_CLIENT#<client_id> / ACCESS        {grant}   what the MCP server reads per token
    MCP_SCOPE#<scope_key>  / ACCESS        {client_id}  the owner's one client per project set
    MCP_OWNER#<owner>      / ACCESS        {count}   the owner's grants, against the limit
    MCP_OWNER#<owner>      / CLIENT#<id>   {grant, revoked_at?}  the owner's list of them

A revoke deletes the first two and decrements the count in one transaction and marks the
listing entry revoked; the entry goes once the OAuth client is deleted too
(application.mcp_connections.revoke_connection). Grants written before the listing
entries existed are given theirs once by index_owners (knoria_ops mcp-owner-index)."""

from datetime import datetime
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from application.mcp_connections import (
    MAX_SCOPED_CONNECTIONS,
    McpConnectionGrant,
    OwnedConnection,
    capacity_refused,
    scope_key,
)

RUNS_AS = {"DynamoMcpGrantStore": ("api", "mcp"), "index_owners": ("operator",)}


def _client(client_id: str) -> dict[str, str]:
    return {"PK": f"MCP_CLIENT#{client_id}", "SK": "ACCESS"}


def _listed(owner: str, client_id: str) -> dict[str, str]:
    return {"PK": f"MCP_OWNER#{owner}", "SK": f"CLIENT#{client_id}"}


def _cancelled(error: ClientError) -> bool:
    return error.response["Error"]["Code"] in {
        "TransactionCanceledException",
        "ConditionalCheckFailedException",
    }


class DynamoMcpGrantStore:
    def __init__(self, table_name: str) -> None:
        self.table = boto3.resource("dynamodb").Table(table_name)

    def get(self, client_id: str) -> McpConnectionGrant | None:
        item = self.table.get_item(Key=_client(client_id), ConsistentRead=True).get("Item")
        return McpConnectionGrant.model_validate_json(item["grant"]) if item else None

    def find(self, owner: str, project_ids: list[str]) -> McpConnectionGrant | None:
        item = self.table.get_item(
            Key={"PK": f"MCP_SCOPE#{scope_key(owner, project_ids)}", "SK": "ACCESS"},
            ConsistentRead=True,
        ).get("Item")
        return self.get(item["client_id"]) if item else None

    def put_if_absent(self, grant: McpConnectionGrant) -> bool:
        stored = grant.model_dump_json()
        try:
            self.table.meta.client.transact_write_items(
                TransactItems=[
                    {
                        "Update": {
                            "TableName": self.table.name,
                            "Key": {"PK": f"MCP_OWNER#{grant.owner}", "SK": "ACCESS"},
                            "UpdateExpression": "ADD #count :one",
                            "ConditionExpression": (
                                "attribute_not_exists(#count) OR #count < :limit"
                            ),
                            "ExpressionAttributeNames": {"#count": "count"},
                            "ExpressionAttributeValues": {
                                ":one": 1,
                                ":limit": MAX_SCOPED_CONNECTIONS,
                            },
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.table.name,
                            "Item": {
                                "PK": f"MCP_SCOPE#{grant.scope_key}",
                                "SK": "ACCESS",
                                "client_id": grant.client_id,
                            },
                            "ConditionExpression": "attribute_not_exists(PK)",
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.table.name,
                            "Item": {**_client(grant.client_id), "grant": stored},
                            "ConditionExpression": "attribute_not_exists(PK)",
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.table.name,
                            "Item": {**_listed(grant.owner, grant.client_id), "grant": stored},
                            "ConditionExpression": "attribute_not_exists(PK)",
                        }
                    },
                ]
            )
            return True
        except ClientError as error:
            if error.response["Error"]["Code"] == "TransactionCanceledException" and self.find(
                grant.owner, grant.project_ids
            ):
                return False
            self.ensure_capacity(grant.owner)
            raise

    def ensure_capacity(self, owner: str) -> None:
        if self.used(owner) >= MAX_SCOPED_CONNECTIONS:
            raise capacity_refused()

    def used(self, owner: str) -> int:
        item = (
            self.table.get_item(
                Key={"PK": f"MCP_OWNER#{owner}", "SK": "ACCESS"},
                ConsistentRead=True,
            ).get("Item")
            or {}
        )
        return int(item.get("count", 0))

    def owned(self, owner: str) -> list[OwnedConnection]:
        query: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"MCP_OWNER#{owner}")
            & Key("SK").begins_with("CLIENT#"),
            "ConsistentRead": True,
        }
        found: list[OwnedConnection] = []
        while True:
            page = self.table.query(**query)
            found += [
                OwnedConnection(
                    grant=McpConnectionGrant.model_validate_json(item["grant"]),
                    revoked_at=item.get("revoked_at"),
                )
                for item in page["Items"]
            ]
            if "LastEvaluatedKey" not in page:
                break
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        return sorted(found, key=lambda owned: (owned.grant.created_at, owned.grant.client_id))

    def revoke(self, owner: str, client_id: str, at: datetime) -> bool:
        item = self.table.get_item(Key=_client(client_id), ConsistentRead=True).get("Item")
        if not item:
            return False
        grant = McpConnectionGrant.model_validate_json(item["grant"])
        if grant.owner != owner or grant.client_id != client_id:
            return False
        try:
            self.table.meta.client.transact_write_items(
                TransactItems=[
                    {
                        "Delete": {
                            "TableName": self.table.name,
                            "Key": _client(client_id),
                            # Exactly the grant read above: its owner is the caller.
                            "ConditionExpression": "#grant = :grant",
                            "ExpressionAttributeNames": {"#grant": "grant"},
                            "ExpressionAttributeValues": {":grant": item["grant"]},
                        }
                    },
                    {
                        "Delete": {
                            "TableName": self.table.name,
                            "Key": {"PK": f"MCP_SCOPE#{grant.scope_key}", "SK": "ACCESS"},
                            "ConditionExpression": "client_id = :client",
                            "ExpressionAttributeValues": {":client": client_id},
                        }
                    },
                    {
                        "Update": {
                            "TableName": self.table.name,
                            "Key": {"PK": f"MCP_OWNER#{owner}", "SK": "ACCESS"},
                            "UpdateExpression": "ADD #count :less",
                            "ConditionExpression": "#count >= :one",
                            "ExpressionAttributeNames": {"#count": "count"},
                            "ExpressionAttributeValues": {":less": -1, ":one": 1},
                        }
                    },
                    {
                        "Update": {
                            "TableName": self.table.name,
                            "Key": _listed(owner, client_id),
                            "UpdateExpression": "SET #grant = :grant, revoked_at = :at",
                            "ConditionExpression": "attribute_not_exists(revoked_at)",
                            "ExpressionAttributeNames": {"#grant": "grant"},
                            "ExpressionAttributeValues": {
                                ":grant": item["grant"],
                                ":at": at.isoformat(),
                            },
                        }
                    },
                ]
            )
        except ClientError as error:
            # Revoked meanwhile by another call: that one finishes it, or this one's caller
            # does (revoking).
            if _cancelled(error) and self.get(client_id) is None:
                return False
            raise
        return True

    def revoking(self, owner: str, client_id: str) -> bool:
        item = self.table.get_item(Key=_listed(owner, client_id), ConsistentRead=True).get("Item")
        return bool(item and "revoked_at" in item)

    def forget(self, owner: str, client_id: str) -> None:
        try:
            self.table.delete_item(
                Key=_listed(owner, client_id),
                ConditionExpression="attribute_exists(revoked_at)",
            )
        except ClientError as error:
            if not _cancelled(error):
                raise


def index_owners(table: Any, items: list[dict[str, Any]], *, apply: bool) -> dict[str, int]:
    """Each MCP_CLIENT grant among `items` (a scan's) written before its owner's listing
    entry existed given it: once, after the deploy that lists them, and again at no cost.
    Each entry is written only while its grant is still there as read, so a connection
    revoked meanwhile is not listed again. `apply` False only counts."""
    missing: list[tuple[McpConnectionGrant, str]] = []
    for item in items:
        if not str(item.get("PK", "")).startswith("MCP_CLIENT#") or item.get("SK") != "ACCESS":
            continue
        grant = McpConnectionGrant.model_validate_json(item["grant"])
        listed = table.get_item(Key=_listed(grant.owner, grant.client_id), ConsistentRead=True).get(
            "Item"
        )
        if not listed:
            missing.append((grant, item["grant"]))
    indexed = 0
    for grant, stored in missing if apply else []:
        try:
            table.meta.client.transact_write_items(
                TransactItems=[
                    {
                        "ConditionCheck": {
                            "TableName": table.name,
                            "Key": _client(grant.client_id),
                            "ConditionExpression": "#grant = :grant",
                            "ExpressionAttributeNames": {"#grant": "grant"},
                            "ExpressionAttributeValues": {":grant": stored},
                        }
                    },
                    {
                        "Put": {
                            "TableName": table.name,
                            "Item": {**_listed(grant.owner, grant.client_id), "grant": stored},
                            "ConditionExpression": "attribute_not_exists(PK)",
                        }
                    },
                ]
            )
            indexed += 1
        except ClientError as error:
            if not _cancelled(error):
                raise
    return {"unlisted": indexed if apply else len(missing)}
