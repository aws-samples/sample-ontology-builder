import boto3
from botocore.exceptions import ClientError

from application.mcp_connections import MAX_SCOPED_CONNECTIONS, McpConnectionGrant, scope_key
from application.refusals import Refused

RUNS_AS = {"DynamoMcpGrantStore": ("api", "mcp")}


class DynamoMcpGrantStore:
    def __init__(self, table_name: str) -> None:
        self.table = boto3.resource("dynamodb").Table(table_name)

    def get(self, client_id: str) -> McpConnectionGrant | None:
        item = self.table.get_item(
            Key={"PK": f"MCP_CLIENT#{client_id}", "SK": "ACCESS"}, ConsistentRead=True
        ).get("Item")
        return McpConnectionGrant.model_validate_json(item["grant"]) if item else None

    def find(self, owner: str, project_ids: list[str]) -> McpConnectionGrant | None:
        item = self.table.get_item(
            Key={"PK": f"MCP_SCOPE#{scope_key(owner, project_ids)}", "SK": "ACCESS"},
            ConsistentRead=True,
        ).get("Item")
        return self.get(item["client_id"]) if item else None

    def put_if_absent(self, grant: McpConnectionGrant) -> bool:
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
                            "Item": {
                                "PK": f"MCP_CLIENT#{grant.client_id}",
                                "SK": "ACCESS",
                                "grant": grant.model_dump_json(),
                            },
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
        item = (
            self.table.get_item(
                Key={"PK": f"MCP_OWNER#{owner}", "SK": "ACCESS"},
                ConsistentRead=True,
            ).get("Item")
            or {}
        )
        if item.get("count", 0) >= MAX_SCOPED_CONNECTIONS:
            raise Refused(
                429,
                f"프로젝트별 MCP 연결은 계정당 {MAX_SCOPED_CONNECTIONS}개까지 만들 수 있습니다. "
                "전체 프로젝트 연결을 사용하거나 관리자에게 문의하세요.",
            )
