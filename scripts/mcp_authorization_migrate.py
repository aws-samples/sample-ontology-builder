"""Import old MCP grants as inactive reconnect reminders, never as usable authorizations.

Run after the new table/app are deployed, while the MCP edge maintenance rule remains on.
Default is read-only. No Cognito clients are created or deleted by this command.
"""

import argparse
import json
import time
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

import boto3
from boto3.dynamodb.conditions import Attr
from botocore.exceptions import ClientError
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from adapters.persistence.mcp_oauth import DynamoOAuthState
from application.mcp_oauth.connections import (
    AUDIT_SECONDS,
    AuditContext,
    Connection,
    Connections,
    Scope,
    audit_change,
    connection_key,
    owner_key,
)
from application.mcp_oauth.state import Change, Key


class PreviousGrant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_id: str = Field(min_length=1, max_length=128)
    owner: str = Field(min_length=1, max_length=240)
    project_ids: list[str]
    created_at: AwareDatetime


def migrate_record(
    source_table: str,
    target: DynamoOAuthState,
    item: dict[str, Any],
    resource: str,
    actor: str,
    now: int,
    *,
    apply: bool,
) -> str:
    grant = PreviousGrant.model_validate_json(item["grant"])
    if item.get("PK") != f"MCP_CLIENT#{grant.client_id}" or item.get("SK") != "ACCESS":
        raise ValueError("The old grant identifier does not match its record.")
    scope = Scope(mode="selected", project_ids=tuple(sorted(set(grant.project_ids))))
    marker = Key(f"MIGRATED#{grant.client_id}")
    identifier = f"previous-{grant.client_id}"
    if target.read(marker) is not None or target.read(connection_key(identifier)) is not None:
        return "already_imported"
    if not apply:
        return "to_import"
    for _ in range(8):
        snapshot, owner = Connections(target, lambda: now).owner(grant.owner)
        reference = Connection(
            id=identifier,
            owner=grant.owner,
            client_id=grant.client_id,
            resource=resource,
            scope=scope,
            owner_epoch=owner.epoch,
            status="reauthorization_required",
            created_at=int(grant.created_at.timestamp()),
            expires_at=now + AUDIT_SECONDS,
            absolute_expires_at=now + AUDIT_SECONDS,
        )
        updated = owner.model_copy(
            update={"previous_connections": (*owner.previous_connections, identifier)}
        )
        changes = [
            Change(
                owner_key(owner.owner),
                snapshot.version if snapshot else None,
                updated.model_dump(mode="json"),
            ),
            Change(
                connection_key(identifier),
                None,
                reference.model_dump(mode="json"),
                now + AUDIT_SECONDS,
            ),
            Change(marker, None, {"at": now}),
            audit_change(
                now,
                AuditContext(
                    actor_type="system", actor_id=actor, request_id=f"migration-{grant.client_id}"
                ),
                "connection.migration_reference",
                reference,
            ),
        ]
        try:
            target.table.meta.client.transact_write_items(
                TransactItems=[
                    {
                        "ConditionCheck": {
                            "TableName": source_table,
                            "Key": {"PK": item["PK"], "SK": "ACCESS"},
                            "ConditionExpression": "#grant = :original",
                            "ExpressionAttributeNames": {"#grant": "grant"},
                            "ExpressionAttributeValues": {":original": item["grant"]},
                        }
                    },
                    *target.transaction_items(changes),
                ]
            )
            return "imported"
        except ClientError as error:
            if error.response["Error"]["Code"] != "TransactionCanceledException":
                raise
            if target.read(marker) is not None:
                return "already_imported"
            source = (
                boto3.resource("dynamodb")
                .Table(source_table)
                .get_item(Key={"PK": item["PK"], "SK": "ACCESS"}, ConsistentRead=True)
                .get("Item")
            )
            if not source or source.get("grant") != item["grant"]:
                return "source_changed"
    raise RuntimeError("The owner record kept changing; rerun the migration.")


def maintenance(resource: str) -> None:
    origin = urlsplit(resource)
    if origin.scheme != "https" or origin.path != "/api/mcp" or origin.query or origin.fragment:
        raise ValueError("Use the canonical HTTPS MCP resource URL.")
    for url in [resource, f"https://{origin.netloc}/.well-known/oauth-protected-resource/api/mcp"]:
        try:
            urllib.request.urlopen(url, timeout=10).close()
        except urllib.error.HTTPError as error:
            if error.code == 503 and error.headers.get("x-knoria-mcp-maintenance") == "1":
                continue
            raise RuntimeError("MCP edge maintenance is not confirmed.") from error
        raise RuntimeError("MCP edge maintenance must be enabled before --apply.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-table", required=True)
    parser.add_argument("--target-table", required=True)
    parser.add_argument("--resource", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.source_table == args.target_table:
        parser.error("The new authorization table must be separate from project data.")
    if args.apply:
        maintenance(args.resource)
    source = boto3.resource("dynamodb").Table(args.source_table)
    target = DynamoOAuthState(args.target_table)
    query: dict[str, Any] = {
        "FilterExpression": Attr("PK").begins_with("MCP_CLIENT#") & Attr("SK").eq("ACCESS"),
        "ProjectionExpression": "PK, SK, #grant",
        "ExpressionAttributeNames": {"#grant": "grant"},
        "ConsistentRead": True,
    }
    items = []
    while True:
        page = source.scan(**query)
        items.extend(page["Items"])
        if "LastEvaluatedKey" not in page:
            break
        query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    # Validate every source before the first write.
    for item in items:
        grant = PreviousGrant.model_validate_json(item["grant"])
        Scope(mode="selected", project_ids=tuple(sorted(set(grant.project_ids))))
        if item["PK"] != f"MCP_CLIENT#{grant.client_id}":
            raise ValueError("A source grant has an invalid client identifier.")
    actor = boto3.client("sts").get_caller_identity()["Arn"] if args.apply else "dry-run"
    results: dict[str, int] = {}
    for item in items:
        result = migrate_record(
            args.source_table,
            target,
            item,
            args.resource,
            actor,
            int(time.time()),
            apply=args.apply,
        )
        results[result] = results.get(result, 0) + 1
    print(json.dumps({"dry_run": not args.apply, "counts": results}))


if __name__ == "__main__":
    main()
