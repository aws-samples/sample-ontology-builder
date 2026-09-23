"""Knowledge versions of a project and the pointer to the active one.

Each version is immutable (a snapshot and its RDF in S3). Publishing moves the
pointer with a condition on the version it replaces, so two analyses finishing
together cannot overwrite each other.
"""

from datetime import datetime
from typing import Any, Protocol

import boto3
from boto3.dynamodb.conditions import Key
from pydantic import BaseModel

from knoria_api.artifacts import ArtifactStore
from knoria_core.knowledge.model import KnowledgeSnapshot


class KnowledgeVersion(BaseModel):
    project_id: str
    version: int
    created_at: datetime
    # How it came about: the analysis run that produced it, applied automatically or approved.
    origin: str
    applied: str  # "automatic" | "approved"
    snapshot_key: str
    ontology_key: str
    mapping_key: str
    tables: int
    joins: int
    metrics: int
    valid_metrics: int
    graph_loaded: bool = False
    graph_error: str = ""


class VersionConflict(Exception):
    pass


class KnowledgeRepository(Protocol):
    def active(self, project_id: str) -> KnowledgeVersion | None: ...
    def put_version(self, version: KnowledgeVersion) -> None: ...
    def activate(self, version: KnowledgeVersion, replaces: int | None) -> None:
        """Point at `version` if the active version is still `replaces`."""

    def list(self, project_id: str) -> list[KnowledgeVersion]: ...


def version_prefix(project_id: str, version: int) -> str:
    return f"projects/{project_id}/knowledge/v{version:04d}"


def load_snapshot(store: ArtifactStore, version: KnowledgeVersion) -> KnowledgeSnapshot:
    return KnowledgeSnapshot.model_validate_json(store.get_json(version.snapshot_key))


class InMemoryKnowledgeRepository:
    def __init__(self) -> None:
        self._versions: dict[tuple[str, int], KnowledgeVersion] = {}
        self._active: dict[str, int] = {}

    def active(self, project_id: str) -> KnowledgeVersion | None:
        number = self._active.get(project_id)
        return self._versions[(project_id, number)] if number else None

    def put_version(self, version: KnowledgeVersion) -> None:
        self._versions[(version.project_id, version.version)] = version

    def activate(self, version: KnowledgeVersion, replaces: int | None) -> None:
        if self._active.get(version.project_id) != replaces:
            raise VersionConflict(version.project_id)
        self._active[version.project_id] = version.version

    def list(self, project_id: str) -> list[KnowledgeVersion]:
        return sorted(
            (v for (p, _), v in self._versions.items() if p == project_id),
            key=lambda v: v.version,
        )


class DynamoKnowledgeRepository:
    """PK PROJECT#{p}: SK KNOWLEDGE#v{n} per version, SK KNOWLEDGE#active the pointer."""

    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def _get(self, project_id: str, sk: str) -> dict[str, Any] | None:
        return self._table.get_item(Key={"PK": f"PROJECT#{project_id}", "SK": sk}).get("Item")

    def active(self, project_id: str) -> KnowledgeVersion | None:
        pointer = self._get(project_id, "KNOWLEDGE#active")
        if not pointer:
            return None
        item = self._get(project_id, f"KNOWLEDGE#v{int(pointer['version']):06d}")
        return KnowledgeVersion.model_validate_json(item["knowledge"]) if item else None

    def put_version(self, version: KnowledgeVersion) -> None:
        self._table.put_item(
            Item={
                "PK": f"PROJECT#{version.project_id}",
                "SK": f"KNOWLEDGE#v{version.version:06d}",
                "knowledge": version.model_dump_json(),
            }
        )

    def activate(self, version: KnowledgeVersion, replaces: int | None) -> None:
        condition = "attribute_not_exists(PK)" if replaces is None else "version = :replaces"
        values: dict[str, Any] = {":v": version.version}
        if replaces is not None:
            values[":replaces"] = replaces
        try:
            self._table.update_item(
                Key={"PK": f"PROJECT#{version.project_id}", "SK": "KNOWLEDGE#active"},
                UpdateExpression="SET version = :v",
                ConditionExpression=condition,
                ExpressionAttributeValues=values,
            )
        except self._table.meta.client.exceptions.ConditionalCheckFailedException as error:
            raise VersionConflict(version.project_id) from error

    def list(self, project_id: str) -> list[KnowledgeVersion]:
        items = self._table.query(
            KeyConditionExpression=Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("KNOWLEDGE#v")
        )["Items"]
        return [KnowledgeVersion.model_validate_json(i["knowledge"]) for i in items]
