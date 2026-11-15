"""Asynchronous identity-status reconciliation; token requests make no Cognito admin calls."""

import hashlib
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from application.mcp_oauth.connections import AccountStatus, Owner

RUNS_AS = {
    "OAuthAccounts": ("mcp_identity_sync",),
    "CognitoUserStatus": ("mcp_auth", "mcp_identity_sync"),
}


class CognitoUserStatus:
    def __init__(self, pool_id: str, client: Any = None) -> None:
        self.pool_id = pool_id
        self.client = client or boto3.client("cognito-idp")

    def read(self, username: str) -> AccountStatus | None:
        try:
            result = self.client.admin_get_user(UserPoolId=self.pool_id, Username=username)
        except ClientError as error:
            if error.response["Error"]["Code"] in {
                "UserNotFoundException",
                "InvalidParameterException",
            }:
                return None
            raise
        subject = next((v["Value"] for v in result["UserAttributes"] if v["Name"] == "sub"), None)
        if not subject:
            raise ValueError("An upstream user must have a subject.")
        return AccountStatus(
            subject=subject,
            username=result["Username"],
            enabled=result.get("Enabled") is True,
            revision=int(result["UserLastModifiedDate"].timestamp() * 1000),
        )


class OAuthAccounts:
    def __init__(self, table_name: str, pool_id: str) -> None:
        self.table = boto3.resource("dynamodb").Table(table_name)
        self.users = CognitoUserStatus(pool_id)
        self.pool_id = pool_id

    def page(
        self, *, username: str | None = None, cursor: dict[str, Any] | None = None
    ) -> tuple[list[Owner], dict[str, Any] | None]:
        query: dict[str, Any] = {
            "IndexName": "Owners",
            "KeyConditionExpression": Key("GSI1PK").eq("OWNERS"),
            "Limit": 250,
        }
        if username:
            query.update(
                IndexName="Usernames",
                KeyConditionExpression=Key("GSI2PK").eq(
                    f"USERNAME#{hashlib.sha256(username.encode()).hexdigest()}"
                ),
            )
        if cursor:
            query["ExclusiveStartKey"] = cursor
        result = self.table.query(**query)
        return (
            [Owner.model_validate_json(row["value"]) for row in result["Items"]],
            result.get("LastEvaluatedKey"),
        )

    def status(self, owner: Owner) -> AccountStatus | None:
        if not owner.upstream_username:
            raise ValueError("An upstream-verified username is required.")
        status = self.users.read(owner.upstream_username)
        return status if status and status.subject == owner.owner else None

    def enabled(self, owner: Owner) -> bool:
        status = self.status(owner)
        return status is not None and status.enabled

    def canonical_username(self, supplied: str) -> str | None:
        status = self.users.read(supplied)
        return status.username if status else None
