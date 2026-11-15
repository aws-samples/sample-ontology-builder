"""The web API can invoke only connection listing/revocation, never write OAuth state."""

import json
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from application.mcp_oauth.connections import AuditContext, Connection
from application.mcp_oauth.management import ManagementUnavailable

RUNS_AS = {"McpManagement": ("api",)}


class McpManagement:
    def __init__(self, function_name: str, client: Any = None) -> None:
        self.function_name = function_name
        self.client = client or boto3.client(
            "lambda", config=Config(connect_timeout=2, read_timeout=15, retries={"max_attempts": 0})
        )

    def _call(self, action: str, owner: str, request_id: str, identifier: str | None = None) -> Any:
        try:
            response = self.client.invoke(
                FunctionName=self.function_name,
                InvocationType="RequestResponse",
                Payload=json.dumps(
                    {
                        "kind": "mcp_connection_management",
                        "action": action,
                        "owner": owner,
                        "request_id": request_id,
                        "connection_id": identifier,
                    }
                ).encode(),
            )
        except ClientError as error:
            not_started = error.response["Error"]["Code"] in {
                "TooManyRequestsException",
                "AccessDeniedException",
                "ResourceNotFoundException",
                "InvalidParameterValueException",
            }
            raise ManagementUnavailable(
                "MCP connection management is unavailable.", uncertain=not not_started
            ) from error
        except BotoCoreError as error:
            raise ManagementUnavailable(
                "MCP connection management is unavailable.", uncertain=True
            ) from error
        if response.get("FunctionError") or response.get("StatusCode") != 200:
            raise ManagementUnavailable("MCP connection management is unavailable.")
        try:
            value = json.loads(response["Payload"].read())
        except BotoCoreError as error:
            raise ManagementUnavailable(
                "MCP connection management is unavailable.", uncertain=True
            ) from error
        except (ValueError, KeyError, TypeError) as error:
            raise ManagementUnavailable("MCP connection management is unavailable.") from error
        if not isinstance(value, dict) or "result" not in value:
            raise ManagementUnavailable("MCP connection management is unavailable.")
        return value["result"]

    def listed(self, owner: str, context: AuditContext) -> list[Connection]:
        return [Connection.model_validate(v) for v in self._call("list", owner, context.request_id)]

    def previous(self, owner: str) -> list[Connection]:
        return [
            Connection.model_validate(v) for v in self._call("previous", owner, "list-previous")
        ]

    def revoke(self, owner: str, identifier: str, context: AuditContext) -> bool:
        return self._call("revoke", owner, context.request_id, identifier) is True

    def revoke_all(self, owner: str, context: AuditContext) -> None:
        self._call("revoke_all", owner, context.request_id)
