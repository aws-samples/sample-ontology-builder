"""Project storage. One interface; in-memory for local runs and tests, DynamoDB when deployed."""

import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Protocol

import boto3
from boto3.dynamodb.conditions import Key

from application.projects.access import Role
from core.query.firewall import EVERYTHING, DataScope

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "DynamoProjectRepository": ("answerer", "api", "steward", "worker"),
}


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    description: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class Member:
    sub: str
    role: Role
    # What of the data the member may read; owners always read everything.
    scope: DataScope = EVERYTHING


class ProjectRepository(Protocol):
    def create(self, project: Project, owner_sub: str) -> None:
        """Store the project together with its owner membership, atomically."""

    def get(self, project_id: str) -> Project | None: ...

    def rename(self, project_id: str, name: str, description: str, at: datetime) -> Project | None:
        """The project with its new name and description; None when it does not exist."""

    def add_member(self, project_id: str, sub: str, role: Role) -> None: ...

    def close(self, project_id: str) -> None:
        """Its owner deleted it: marked closed first (then no one reaches it, whatever
        membership is left), then no one is a member. It leaves every list, before it is
        erased; a close stopped between the two is still closed, and re-driven."""

    def closed(self, project_id: str) -> bool:
        """Its owner deleted it (close ran): what it made may be erased."""

    def reopen(self, project_id: str, members: list[Member]) -> None:
        """Closed and never erased (its erasure could not start): its `members` again,
        each with their role and scope, and no longer closed."""

    def forget(self, project_id: str) -> None:
        """The project's own record, gone."""

    def role_of(self, project_id: str, sub: str) -> Role | None: ...

    def list_for(self, sub: str) -> list[tuple[Project, Role]]:
        """Projects the user is a member of, with their role in each."""

    def members(self, project_id: str) -> list[Member]: ...

    def scope_of(self, project_id: str, sub: str) -> DataScope: ...

    def set_scope(self, project_id: str, sub: str, scope: DataScope) -> bool:
        """False when `sub` is not a member."""


class InMemoryProjectRepository:
    """Contents are lost on restart."""

    def __init__(self) -> None:
        self._projects: dict[str, Project] = {}
        self._roles: dict[tuple[str, str], Role] = {}
        self._scopes: dict[tuple[str, str], DataScope] = {}
        # When each was closed.
        self._closed: dict[str, datetime] = {}

    def create(self, project: Project, owner_sub: str) -> None:
        self._projects[project.id] = project
        self._roles[(project.id, owner_sub)] = Role.OWNER

    def get(self, project_id: str) -> Project | None:
        return None if project_id in self._closed else self._projects.get(project_id)

    def rename(self, project_id: str, name: str, description: str, at: datetime) -> Project | None:
        project = self.get(project_id)
        if project is None:
            return None
        renamed = replace(project, name=name, description=description, updated_at=at)
        self._projects[project_id] = renamed
        return renamed

    def add_member(self, project_id: str, sub: str, role: Role) -> None:
        self._roles[(project_id, sub)] = role

    def close(self, project_id: str) -> None:
        self._closed.setdefault(project_id, datetime.now(UTC))
        for key in [k for k in self._roles if k[0] == project_id]:
            self._roles.pop(key)
            self._scopes.pop(key, None)

    def closed(self, project_id: str) -> bool:
        return project_id in self._closed

    def closed_since(self) -> dict[str, datetime]:
        """Each closed project, and when it was closed."""
        return dict(self._closed)

    def reopen(self, project_id: str, members: list[Member]) -> None:
        for member in members:
            self.add_member(project_id, member.sub, member.role)
            if member.scope != EVERYTHING:
                self._scopes[(project_id, member.sub)] = member.scope
        self._closed.pop(project_id, None)

    def forget(self, project_id: str) -> None:
        self.close(project_id)
        self._projects.pop(project_id, None)
        self._closed.pop(project_id, None)

    def role_of(self, project_id: str, sub: str) -> Role | None:
        return self._roles.get((project_id, sub))

    def list_for(self, sub: str) -> list[tuple[Project, Role]]:
        return [
            (self._projects[project_id], role)
            for (project_id, member), role in self._roles.items()
            if member == sub and project_id not in self._closed
        ]

    def members(self, project_id: str) -> list[Member]:
        return [
            Member(sub, role, self.scope_of(project_id, sub))
            for (project, sub), role in sorted(self._roles.items())
            if project == project_id
        ]

    def scope_of(self, project_id: str, sub: str) -> DataScope:
        return self._scopes.get((project_id, sub), EVERYTHING)

    def set_scope(self, project_id: str, sub: str, scope: DataScope) -> bool:
        if (project_id, sub) not in self._roles:
            return False
        self._scopes[(project_id, sub)] = scope
        return True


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
    return item


def _to_scope(item: dict[str, Any]) -> DataScope:
    tables = item.get("scope_tables")
    return DataScope(
        tables=frozenset(tables) if tables is not None else None,
        denied_columns=frozenset(item.get("scope_denied_columns", [])),
    )


def _to_project(item: dict[str, Any]) -> Project:
    return Project(
        id=item["id"],
        name=item["name"],
        description=item["description"],
        created_at=datetime.fromisoformat(item["created_at"]),
        updated_at=datetime.fromisoformat(item["updated_at"]),
    )


class DynamoProjectRepository:
    """Single table. GSI1 (USER#sub -> PROJECT#id) lists a user's projects."""

    def __init__(self, table_name: str) -> None:
        self._resource = boto3.resource("dynamodb")
        self._table = self._resource.Table(table_name)
        self._client = self._table.meta.client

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
        return _to_scope(item) if item else EVERYTHING

    def set_scope(self, project_id: str, sub: str, scope: DataScope) -> bool:
        values: dict[str, Any] = {":denied": sorted(scope.denied_columns)}
        if scope.tables is None:
            expression = "SET scope_denied_columns = :denied REMOVE scope_tables"
        else:
            expression = "SET scope_denied_columns = :denied, scope_tables = :tables"
            values[":tables"] = sorted(scope.tables)
        try:
            self._table.update_item(
                Key=_member_key(project_id, sub),
                UpdateExpression=expression,
                ExpressionAttributeValues=values,
                ConditionExpression="attribute_exists(PK)",
            )
        except self._client.exceptions.ConditionalCheckFailedException:
            return False
        return True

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
