"""Projects and their members in DynamoDB: the ProjectRepository of
application.projects.repository."""

import time
from datetime import UTC, datetime
from functools import partial
from typing import Any
from uuid import uuid4

import boto3
from boto3.dynamodb.conditions import Key

from adapters.persistence.document_collections import DynamoCollectionReader
from adapters.persistence.document_store import DynamoDocumentReader
from adapters.persistence.expansion_store import DynamoExpansionReader
from application.projects.access import Role
from application.projects.document_access import granted
from application.projects.repository import (
    STORED_LANGUAGES,
    Member,
    Project,
    ScopeChange,
    with_documents,
)
from application.refusals import Refused
from core.query.firewall import EVERYTHING, DataScope
from core.query.row_scope import rows_read, rows_stored

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "DynamoProjectRepository": (
        "answerer",
        "api",
        "evaluator",
        "steward",
        "worker",
        "mcp",
        "mcp_auth",
    ),
}


def _project_key(project_id: str) -> dict[str, str]:
    return {"PK": f"PROJECT#{project_id}", "SK": "META"}


def _member_key(project_id: str, sub: str) -> dict[str, str]:
    return {"PK": f"PROJECT#{project_id}", "SK": f"MEMBER#{sub}"}


# DynamoDB's most items in one transaction.
_MOST_IN_TRANSACTION = 100


def _member_item(
    project_id: str, sub: str, role: Role, scope: DataScope = EVERYTHING
) -> dict[str, Any]:
    item: dict[str, Any] = {
        **_member_key(project_id, sub),
        "role": role.value,
        "GSI1PK": f"USER#{sub}",
        "GSI1SK": f"PROJECT#{project_id}",
    }
    if scope != EVERYTHING:
        # As set_scope writes them.
        item["scope_denied_columns"] = sorted(scope.denied_columns)
        if scope.tables is not None:
            item["scope_tables"] = sorted(scope.tables)
        if scope.rows:
            item["scope_rows"] = rows_stored(scope.rows)
    return item


def _to_scope(item: dict[str, Any]) -> DataScope:
    tables = item.get("scope_tables")
    return DataScope(
        tables=frozenset(tables) if tables is not None else None,
        denied_columns=frozenset(item.get("scope_denied_columns", [])),
        rows=rows_read(item.get("scope_rows")),
    )


def _scope_value(scope: DataScope) -> dict[str, Any]:
    return {
        "scope_tables": sorted(scope.tables) if scope.tables is not None else None,
        "scope_denied_columns": sorted(scope.denied_columns),
        "scope_rows": rows_stored(scope.rows),
    }


def _to_project(item: dict[str, Any]) -> Project:
    return Project(
        id=item["id"],
        name=item["name"],
        description=item["description"],
        created_at=datetime.fromisoformat(item["created_at"]),
        updated_at=datetime.fromisoformat(item["updated_at"]),
        # A project stored before the setting: Korean alone, what its knowledge holds.
        knowledge_languages=tuple(item.get("knowledge_languages") or STORED_LANGUAGES),
        base=item.get("base_language"),
        # A project stored before the setting: on, as a new one is.
        transcribe_media=bool(item.get("transcribe_media", True)),
    )


class DynamoProjectRepository:
    """Single table. GSI1 (USER#sub -> PROJECT#id) lists a user's projects."""

    def __init__(self, table_name: str) -> None:
        self._resource = boto3.resource("dynamodb")
        self._table = self._resource.Table(table_name)
        self._client = self._table.meta.client
        # Who may read which documents (scope_of): in the same table, read by whoever reads
        # a member's scope, so that none reads it without them.
        self._records = DynamoExpansionReader(table_name, self._table)
        self._collections = DynamoCollectionReader(table_name, self._table)
        self._documents = DynamoDocumentReader(table_name, self._table)

    def create(self, project: Project, owner_sub: str) -> None:
        name = self._table.name
        self._client.transact_write_items(
            TransactItems=[
                {
                    "Put": {
                        "TableName": name,
                        "Item": {
                            **_project_key(project.id),
                            "id": project.id,
                            "name": project.name,
                            "description": project.description,
                            "created_at": project.created_at.isoformat(),
                            "updated_at": project.updated_at.isoformat(),
                            "knowledge_languages": list(project.knowledge_languages),
                            **({"base_language": project.base} if project.base else {}),
                            **({} if project.transcribe_media else {"transcribe_media": False}),
                        },
                        "ConditionExpression": "attribute_not_exists(PK)",
                    }
                },
                {
                    "Put": {
                        "TableName": name,
                        "Item": _member_item(project.id, owner_sub, Role.OWNER),
                        "ConditionExpression": "attribute_not_exists(PK)",
                    }
                },
            ]
        )

    def get(self, project_id: str) -> Project | None:
        item = self._table.get_item(Key=_project_key(project_id), ConsistentRead=True).get("Item")
        # A project its owner deleted is none, whatever membership a stopped close left.
        return _to_project(item) if item and "deleting_at" not in item else None

    def rename(self, project_id: str, name: str, description: str, at: datetime) -> Project | None:
        try:
            item = self._table.update_item(
                Key=_project_key(project_id),
                UpdateExpression="SET #name = :name, description = :description, updated_at = :at",
                ExpressionAttributeNames={"#name": "name"},
                ExpressionAttributeValues={
                    ":name": name,
                    ":description": description,
                    ":at": at.isoformat(),
                },
                ConditionExpression="attribute_exists(PK)",
                ReturnValues="ALL_NEW",
            )["Attributes"]
        except self._client.exceptions.ConditionalCheckFailedException:
            return None
        return _to_project(item)

    def set_languages(
        self, project_id: str, languages: tuple[str, ...], base: str, at: datetime
    ) -> Project | None:
        try:
            item = self._table.update_item(
                Key=_project_key(project_id),
                UpdateExpression=(
                    "SET knowledge_languages = :languages, base_language = :base, updated_at = :at"
                ),
                ExpressionAttributeValues={
                    ":languages": list(languages),
                    ":base": base,
                    ":at": at.isoformat(),
                },
                # Not one its owner deleted: a closed project is none (get).
                ConditionExpression="attribute_exists(PK) AND attribute_not_exists(deleting_at)",
                ReturnValues="ALL_NEW",
            )["Attributes"]
        except self._client.exceptions.ConditionalCheckFailedException:
            return None
        return _to_project(item)

    def set_transcribe_media(self, project_id: str, on: bool, at: datetime) -> Project | None:
        try:
            item = self._table.update_item(
                Key=_project_key(project_id),
                UpdateExpression="SET transcribe_media = :on, updated_at = :at",
                ExpressionAttributeValues={":on": on, ":at": at.isoformat()},
                ConditionExpression="attribute_exists(PK) AND attribute_not_exists(deleting_at)",
                ReturnValues="ALL_NEW",
            )["Attributes"]
        except self._client.exceptions.ConditionalCheckFailedException:
            return None
        return _to_project(item)

    def add_member(self, project_id: str, sub: str, role: Role) -> None:
        self._table.put_item(Item=_member_item(project_id, sub, role))

    def close(self, project_id: str) -> None:
        # Marked first: stopped before the members are gone, it is closed all the same.
        self._table.update_item(
            Key=_project_key(project_id),
            UpdateExpression="SET deleting_at = if_not_exists(deleting_at, :at)",
            ExpressionAttributeValues={":at": datetime.now(UTC).isoformat()},
            ConditionExpression="attribute_exists(PK)",
        )
        with self._table.batch_writer() as batch:
            for member in self.members(project_id):
                batch.delete_item(Key=_member_key(project_id, member.sub))

    def closed(self, project_id: str) -> bool:
        item = self._table.get_item(Key=_project_key(project_id), ConsistentRead=True).get("Item")
        return bool(item) and "deleting_at" in item

    def reopen(self, project_id: str, members: list[Member]) -> None:
        # Its members and its opening in one transaction: never open with some of its
        # members, or none (no owner). Conditioned on its being closed.
        name = self._table.name
        members_back = [
            {"Put": {"TableName": name, "Item": _member_item(project_id, m.sub, m.role, m.scope)}}
            for m in members
        ]
        opened = {
            "Update": {
                "TableName": name,
                "Key": _project_key(project_id),
                "UpdateExpression": "REMOVE deleting_at",
                "ConditionExpression": "attribute_exists(deleting_at)",
            }
        }
        if len(members_back) < _MOST_IN_TRANSACTION:
            self._client.transact_write_items(TransactItems=[*members_back, opened])
            return
        # Too many for one transaction: the members first, opened last. A failure between
        # leaves it closed, as the erasure found it.
        with self._table.batch_writer() as batch:
            for item in members_back:
                batch.put_item(Item=item["Put"]["Item"])
        self._client.update_item(**opened["Update"])

    def forget(self, project_id: str) -> None:
        self._table.delete_item(Key=_project_key(project_id))

    def role_of(self, project_id: str, sub: str) -> Role | None:
        item = self._table.get_item(Key=_member_key(project_id, sub), ConsistentRead=True).get(
            "Item"
        )
        return Role(item["role"]) if item else None

    def members(self, project_id: str) -> list[Member]:
        members: list[Member] = []
        query: dict[str, Any] = {
            "ConsistentRead": True,
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("MEMBER#"),
        }
        while True:
            page = self._table.query(**query)
            members += [
                Member(item["SK"].removeprefix("MEMBER#"), Role(item["role"]), _to_scope(item))
                for item in page["Items"]
            ]
            if "LastEvaluatedKey" not in page:
                return members
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def scope_of(self, project_id: str, sub: str) -> DataScope:
        item = self._table.get_item(Key=_member_key(project_id, sub), ConsistentRead=True).get(
            "Item"
        )
        if not item:
            raise Refused(404, "프로젝트를 찾을 수 없습니다.")
        return with_documents(
            _to_scope(item),
            project_id,
            sub,
            partial(granted, self._records, self._collections, self._documents),
        )

    def set_scope(
        self,
        project_id: str,
        sub: str,
        scope: DataScope,
        *,
        actor: str = "system",
        at: datetime | None = None,
    ) -> bool:
        """The membership and its immutable audit entry move together.

        Compare the revision read for `before`; another scope decision makes us read
        it again. A failed audit write cannot leave an unrecorded permission change.
        """
        for _ in range(5):
            item = self._table.get_item(Key=_member_key(project_id, sub), ConsistentRead=True).get(
                "Item"
            )
            if item is None:
                return False
            revision = item.get("scope_revision")
            values: dict[str, Any] = {
                ":denied": sorted(scope.denied_columns),
                ":next": int(revision or 0) + 1,
                ":role": item["role"],
            }
            expression = "SET scope_denied_columns = :denied, scope_revision = :next"
            removed = []
            if scope.rows:
                expression += ", scope_rows = :rows"
                values[":rows"] = rows_stored(scope.rows)
            else:
                removed.append("scope_rows")
            if scope.tables is None:
                removed.append("scope_tables")
            else:
                expression += ", scope_tables = :tables"
                values[":tables"] = sorted(scope.tables)
            if removed:
                expression += " REMOVE " + ", ".join(removed)
            condition = "attribute_exists(PK) AND #role = :role AND "
            if revision is None:
                condition += "attribute_not_exists(scope_revision)"
            else:
                condition += "scope_revision = :revision"
                values[":revision"] = revision
            change_id = uuid4().hex
            changed_at = (at or datetime.now(UTC)).astimezone(UTC).isoformat()
            try:
                self._client.transact_write_items(
                    ClientRequestToken=change_id,
                    TransactItems=[
                        {
                            "Update": {
                                "TableName": self._table.name,
                                "Key": _member_key(project_id, sub),
                                "UpdateExpression": expression,
                                "ExpressionAttributeNames": {"#role": "role"},
                                "ExpressionAttributeValues": values,
                                "ConditionExpression": condition,
                            }
                        },
                        {
                            "Put": {
                                "TableName": self._table.name,
                                "Item": {
                                    "PK": f"PROJECT#{project_id}",
                                    "SK": f"SCOPE_CHANGE#{sub}#{changed_at}#{change_id}",
                                    "id": change_id,
                                    "project_id": project_id,
                                    "member_sub": sub,
                                    "actor": actor,
                                    "at": changed_at,
                                    "before": _scope_value(_to_scope(item)),
                                    "after": _scope_value(scope),
                                },
                                "ConditionExpression": "attribute_not_exists(PK)",
                            }
                        },
                    ],
                )
                return True
            except self._client.exceptions.TransactionCanceledException as error:
                reasons = error.response.get("CancellationReasons") or []
                if not reasons or reasons[0].get("Code") != "ConditionalCheckFailed":
                    raise
        raise Refused(409, "데이터 접근 범위가 바뀌었습니다.")

    def scope_changes(self, project_id: str, sub: str) -> list[ScopeChange]:
        changes: list[ScopeChange] = []
        query: dict[str, Any] = {
            "ConsistentRead": True,
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with(f"SCOPE_CHANGE#{sub}#"),
        }
        while True:
            page = self._table.query(**query)
            changes.extend(
                ScopeChange(
                    id=item["id"],
                    project_id=item["project_id"],
                    member_sub=item["member_sub"],
                    actor=item["actor"],
                    at=datetime.fromisoformat(item["at"]),
                    before=_to_scope(item["before"]),
                    after=_to_scope(item["after"]),
                )
                for item in page["Items"]
            )
            if "LastEvaluatedKey" not in page:
                return changes
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def list_for(self, sub: str) -> list[tuple[Project, Role]]:
        roles: dict[str, Role] = {}
        query: dict[str, Any] = {
            "IndexName": "GSI1",
            "KeyConditionExpression": Key("GSI1PK").eq(f"USER#{sub}"),
        }
        while True:
            page = self._table.query(**query)
            for item in page["Items"]:
                roles[item["GSI1SK"].removeprefix("PROJECT#")] = Role(item["role"])
            if "LastEvaluatedKey" not in page:
                break
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        return [(project, roles[project.id]) for project in self._batch_get(list(roles))]

    def _batch_get(self, project_ids: list[str]) -> list[Project]:
        projects: list[Project] = []
        for start in range(0, len(project_ids), 100):  # BatchGetItem accepts 100 keys
            keys = [_project_key(p) for p in project_ids[start : start + 100]]
            pending: dict[str, Any] = {self._table.name: {"Keys": keys, "ConsistentRead": True}}
            for attempt in range(8):
                response = self._resource.batch_get_item(RequestItems=pending)
                projects += [
                    _to_project(i)
                    for i in response["Responses"].get(self._table.name, [])
                    if "deleting_at" not in i  # deleted by its owner: in no list
                ]
                pending = response.get("UnprocessedKeys") or {}
                if not pending:
                    break
                time.sleep(0.05 * 2**attempt)
            else:
                raise RuntimeError("DynamoDB left project keys unprocessed after retries")
        return projects
