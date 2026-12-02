"""Only project existence and member permissions, with IAM-enforced attribute projections."""

import boto3

from application.projects.access import Role
from application.realtime import Authority
from application.refusals import Refused
from core.query.firewall import DataScope
from core.query.row_scope import rows_read

RUNS_AS = {"DynamoAuthority": ("realtime",)}


class DynamoAuthority(Authority):
    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)
        self.grant_revision = self._revision

    def _revision(self, project_id: str) -> int:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": "EXPANSION#DOCUMENT_ACCESS_EPOCH"},
            ProjectionExpression="revision",
            ConsistentRead=True,
        ).get("Item", {})
        return int(item.get("revision", 0))

    def _access(self, project_id: str, user: str) -> tuple[Role, DataScope]:
        project = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": "META"},
            ProjectionExpression="PK, deleting_at",
            ConsistentRead=True,
        ).get("Item")
        if not project or "deleting_at" in project:
            raise Refused(404, "프로젝트를 찾을 수 없습니다.")
        member = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"MEMBER#{user}"},
            ProjectionExpression="#role, scope_tables, scope_denied_columns, scope_rows",
            ExpressionAttributeNames={"#role": "role"},
            ConsistentRead=True,
        ).get("Item")
        if not member or member.get("role") not in {r.value for r in Role}:
            raise Refused(404, "프로젝트를 찾을 수 없습니다.")
        tables = member.get("scope_tables")
        return Role(member["role"]), DataScope(
            tables=frozenset(tables) if tables is not None else None,
            denied_columns=frozenset(member.get("scope_denied_columns", [])),
            rows=rows_read(member.get("scope_rows")),
        )
