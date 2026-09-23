"""Project storage. One interface; in-memory for local runs and tests, DynamoDB when deployed."""

import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

import boto3
from boto3.dynamodb.conditions import Key

from knoria_api.access import Role


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    description: str
    created_at: datetime
    updated_at: datetime


class ProjectRepository(Protocol):
    def create(self, project: Project, owner_sub: str) -> None:
        """Store the project together with its owner membership, atomically."""

    def get(self, project_id: str) -> Project | None: ...

    def add_member(self, project_id: str, sub: str, role: Role) -> None: ...

    def role_of(self, project_id: str, sub: str) -> Role | None: ...

    def list_for(self, sub: str) -> list[tuple[Project, Role]]:
        """Projects the user is a member of, with their role in each."""


class InMemoryProjectRepository:
    """Contents are lost on restart."""

    def __init__(self) -> None:
        self._projects: dict[str, Project] = {}
        self._roles: dict[tuple[str, str], Role] = {}

    def create(self, project: Project, owner_sub: str) -> None:
        self._projects[project.id] = project
        self._roles[(project.id, owner_sub)] = Role.OWNER

    def get(self, project_id: str) -> Project | None:
        return self._projects.get(project_id)

    def add_member(self, project_id: str, sub: str, role: Role) -> None:
        self._roles[(project_id, sub)] = role

    def role_of(self, project_id: str, sub: str) -> Role | None:
        return self._roles.get((project_id, sub))

    def list_for(self, sub: str) -> list[tuple[Project, Role]]:
        return [
            (self._projects[project_id], role)
            for (project_id, member), role in self._roles.items()
            if member == sub
        ]


def _project_key(project_id: str) -> dict[str, str]:
    return {"PK": f"PROJECT#{project_id}", "SK": "META"}


def _member_key(project_id: str, sub: str) -> dict[str, str]:
    return {"PK": f"PROJECT#{project_id}", "SK": f"MEMBER#{sub}"}


def _member_item(project_id: str, sub: str, role: Role) -> dict[str, str]:
    return {
        **_member_key(project_id, sub),
        "role": role.value,
        "GSI1PK": f"USER#{sub}",
        "GSI1SK": f"PROJECT#{project_id}",
    }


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
        item = self._table.get_item(Key=_project_key(project_id)).get("Item")
        return _to_project(item) if item else None

    def add_member(self, project_id: str, sub: str, role: Role) -> None:
        self._table.put_item(Item=_member_item(project_id, sub, role))

    def role_of(self, project_id: str, sub: str) -> Role | None:
        item = self._table.get_item(Key=_member_key(project_id, sub)).get("Item")
        return Role(item["role"]) if item else None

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
            pending: dict[str, Any] = {self._table.name: {"Keys": keys}}
            for attempt in range(8):
                response = self._resource.batch_get_item(RequestItems=pending)
                projects += [
                    _to_project(i) for i in response["Responses"].get(self._table.name, [])
                ]
                pending = response.get("UnprocessedKeys") or {}
                if not pending:
                    break
                time.sleep(0.05 * 2**attempt)
            else:
                raise RuntimeError("DynamoDB left project keys unprocessed after retries")
        return projects
