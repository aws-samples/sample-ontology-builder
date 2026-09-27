"""Knowledge versions of a project and the pointer to the active one.

Each version is immutable (a snapshot and its RDF in S3). Publishing first claims its
number, with a condition that no version holds it, then writes its files, then moves
the pointer with a condition on the version it replaces: two publishes at once cannot
write over each other's files, and neither moves the pointer from under the other.
"""

import json
import logging
from datetime import datetime
from typing import Any, Protocol

import boto3
from boto3.dynamodb.conditions import Key
from pydantic import BaseModel, ConfigDict

from knoria_api.artifacts import ArtifactStore
from knoria_core.knowledge.concepts import derive_concepts
from knoria_core.knowledge.model import SNAPSHOT_SCHEMA, STORED, KnowledgeSnapshot
from knoria_core.knowledge.ontop import db_metadata
from knoria_core.knowledge.rdf import mapping_graph, ontology_graph

log = logging.getLogger(__name__)


class NewerKnowledge(RuntimeError):
    """The active knowledge was written by a newer release; this one does not write over it."""


class KnowledgeVersion(BaseModel):
    # A field a newer release added to the record is kept when this one writes it again.
    model_config = ConfigDict(extra="allow")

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
    # The knowledge schema of the release that published it (SNAPSHOT_SCHEMA).
    schema_version: int = 1


class VersionConflict(Exception):
    pass


class KnowledgeRepository(Protocol):
    def active(self, project_id: str) -> KnowledgeVersion | None: ...
    def claim(self, version: KnowledgeVersion) -> None:
        """Record `version` if no version holds its number yet, or VersionConflict."""

    def release(self, version: KnowledgeVersion) -> None:
        """Forget a claimed version whose files could not be written."""

    def put_version(self, version: KnowledgeVersion) -> None:
        """Record what became of a version (loaded into the graph); its number is its own."""

    def activate(self, version: KnowledgeVersion, replaces: int | None) -> None:
        """Point at `version` if the active version is still `replaces`."""

    def list(self, project_id: str) -> list[KnowledgeVersion]: ...


def version_prefix(project_id: str, version: int) -> str:
    return f"projects/{project_id}/knowledge/v{version:04d}"


def load_snapshot(store: ArtifactStore, version: KnowledgeVersion) -> KnowledgeSnapshot:
    snapshot = KnowledgeSnapshot.model_validate_json(
        store.get_json(version.snapshot_key), context=STORED
    )
    unknown = sorted(set(_unknown(snapshot)))
    if unknown:
        log.warning(
            "knowledge v%s holds fields this release does not know, kept as they are: %s",
            version.version,
            ", ".join(unknown[:20]),
        )
    return snapshot


def _unknown(model: BaseModel, at: str = "") -> list[str]:
    found = [f"{at}{k}" for k in (model.model_extra or {})]
    for name in type(model).model_fields:
        value = getattr(model, name)
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, BaseModel):
                found += _unknown(item, f"{at}{name}.")
    return found


class InMemoryKnowledgeRepository:
    def __init__(self) -> None:
        self._versions: dict[tuple[str, int], KnowledgeVersion] = {}
        self._active: dict[str, int] = {}

    def active(self, project_id: str) -> KnowledgeVersion | None:
        number = self._active.get(project_id)
        return self._versions[(project_id, number)] if number else None

    def claim(self, version: KnowledgeVersion) -> None:
        if (version.project_id, version.version) in self._versions:
            raise VersionConflict(version.project_id)
        self.put_version(version)

    def release(self, version: KnowledgeVersion) -> None:
        self._versions.pop((version.project_id, version.version), None)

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

    def _item(self, version: KnowledgeVersion) -> dict[str, Any]:
        return {
            "PK": f"PROJECT#{version.project_id}",
            "SK": f"KNOWLEDGE#v{version.version:06d}",
            "knowledge": version.model_dump_json(),
        }

    def claim(self, version: KnowledgeVersion) -> None:
        try:
            self._table.put_item(
                Item=self._item(version), ConditionExpression="attribute_not_exists(PK)"
            )
        except self._table.meta.client.exceptions.ConditionalCheckFailedException as error:
            raise VersionConflict(version.project_id) from error

    def release(self, version: KnowledgeVersion) -> None:
        self._table.delete_item(
            Key={"PK": f"PROJECT#{version.project_id}", "SK": f"KNOWLEDGE#v{version.version:06d}"}
        )

    def put_version(self, version: KnowledgeVersion) -> None:
        self._table.put_item(Item=self._item(version))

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


def _same(a: KnowledgeSnapshot, b: KnowledgeSnapshot) -> bool:
    """The same knowledge, whenever and by whichever run it was made."""
    ignored = {"version", "created_at", "analysis_runs"}
    return a.model_dump(exclude=ignored) == b.model_dump(exclude=ignored)


def publish_version(
    artifacts: ArtifactStore,
    knowledge: KnowledgeRepository,
    snapshot: KnowledgeSnapshot,
    *,
    origin: str,
    applied: str,
    replaces: int | None,
) -> KnowledgeVersion:
    """Write `snapshot` as a new version (JSON, RDF, Ontop metadata) and make it active.

    Every change goes this way, an analysis or a word a user defined, so each version
    is complete and the pointer moves only from the version the change started from.
    A change that leaves the knowledge as it is makes no version: the active one is
    returned, so versions count changes, not publishes.
    """
    active = knowledge.active(snapshot.project_id)
    if active is not None and active.schema_version > SNAPSHOT_SCHEMA:
        raise NewerKnowledge(
            f"지식 v{active.version}은(는) 더 새로운 배포가 쓴 것이라 이 배포는 덮어쓰지 않습니다. "
            "새 배포로 돌아간 뒤에 바꿔 주세요."
        )
    # What concepts are, where they appear and how they relate follows from the rest.
    snapshot = derive_concepts(snapshot).model_copy(update={"schema_version": SNAPSHOT_SCHEMA})
    if (
        active is not None
        and active.version == replaces
        and _same(load_snapshot(artifacts, active), snapshot)
    ):
        return active
    prefix = version_prefix(snapshot.project_id, snapshot.version)
    version = KnowledgeVersion(
        project_id=snapshot.project_id,
        version=snapshot.version,
        created_at=snapshot.created_at,
        origin=origin,
        applied=applied,
        snapshot_key=f"{prefix}/snapshot.json",
        ontology_key=f"{prefix}/ontology.ttl",
        mapping_key=f"{prefix}/mapping.ttl",
        tables=len(snapshot.tables),
        joins=len(snapshot.joins),
        metrics=len(snapshot.metrics),
        valid_metrics=sum(m.status == "valid" for m in snapshot.metrics),
        schema_version=SNAPSHOT_SCHEMA,
    )
    # The number first: another publish of the same number stops here, before any file.
    knowledge.claim(version)
    try:
        artifacts.put_json(version.snapshot_key, snapshot.model_dump_json())
        artifacts.put_json(
            version.ontology_key, ontology_graph(snapshot).serialize(format="turtle")
        )
        artifacts.put_json(version.mapping_key, mapping_graph(snapshot).serialize(format="turtle"))
        # Beside the mapping: what Ontop needs to translate without reading the database.
        artifacts.put_json(
            f"{prefix}/ontop-metadata.json", json.dumps(db_metadata(snapshot), ensure_ascii=False)
        )
        knowledge.activate(version, replaces)
    except BaseException:
        # Not active: the number is free again for the next publish.
        knowledge.release(version)
        raise
    return version
