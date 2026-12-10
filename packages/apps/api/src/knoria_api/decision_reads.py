"""Request-local registry reads. Decision state is never reused across requests."""

import re
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from typing import Any

from application.artifacts import ArtifactStore
from application.knowledge.expansion_store import ExpansionRepository, Row
from application.knowledge.knowledge_store import KnowledgeVersion
from core.knowledge.proposal_identity import fingerprint
from knoria_api.knowledge_read_cache import KnowledgeReadCache


class DecisionRecords:
    """Fetch registry partitions in pages instead of one remote read per candidate."""

    def __init__(self, source: ExpansionRepository, project: str):
        self.source = source
        self.project = project
        prefixes = ("DECISION_CONTEXT#", "DECISION_STATE#", "CASE#", "MEMBER#", "CANDIDATE#")

        def read(prefix: str) -> tuple[str, list[Row]]:
            rows: list[Row] = []
            after = ""
            while True:
                page, following = source.page(project, prefix, 1000, after)
                rows.extend(page)
                if following is None:
                    return prefix, rows
                after = following

        with ThreadPoolExecutor(max_workers=len(prefixes)) as pool:
            self.partitions = dict(pool.map(read, prefixes))
        self.rows = {row.key: row for rows in self.partitions.values() for row in rows}

    def get(self, project: str, key: str) -> Row | None:
        if project == self.project and any(key.startswith(p) for p in self.partitions):
            return self.rows.get(key)
        return self.source.get(project, key)

    def revision(self, project: str) -> int:
        return self.source.revision(project)

    def page(
        self, project: str, prefix: str, limit: int = 50, after: str = ""
    ) -> tuple[list[Row], str | None]:
        if after and not after.startswith(prefix):
            raise ValueError("Cursor is outside the requested registry partition")
        partition = next((p for p in self.partitions if prefix.startswith(p)), None)
        if project != self.project or partition is None:
            return self.source.page(project, prefix, limit, after)
        rows = [
            row
            for row in self.partitions[partition]
            if row.key.startswith(prefix) and row.key > after
        ]
        page = rows[:limit]
        return page, page[-1].key if len(rows) > limit else None

    def transact(
        self,
        project: str,
        expected: dict[str, int | None],
        puts: dict[str, dict[str, Any]],
        deletes: set[str] | None = None,
        *,
        knowledge_version: int | None = None,
    ) -> None:
        raise PermissionError("Decision read view cannot write")


class DecisionArtifacts:
    """Only content-addressed, immutable evidence is shared across requests.

    Mutable registry rows and the active knowledge pointer are always read again.
    Bound memory by bytes; simultaneous readers share the same object read.
    """

    def __init__(self, source: ArtifactStore, max_bytes: int = 16 * 1024 * 1024):
        self.source = source
        self.cache = KnowledgeReadCache(budget=max_bytes)
        self.snapshots = KnowledgeReadCache(budget=32 * 1024 * 1024)

    def get_json(self, key: str) -> str:
        if not re.search(r"/expansion/content/[0-9a-f]{64}\.json$", key):
            return self.source.get_json(key)
        return self.cache.get(key, lambda: self.source.get_json(key).encode("utf-8")).decode(
            "utf-8"
        )

    def for_snapshot(self, source: ArtifactStore, version: KnowledgeVersion) -> SnapshotArtifacts:
        return SnapshotArtifacts(self.snapshots, source, version)

    def put_json(self, key: str, body: str) -> None:
        raise PermissionError("Decision evidence reader cannot write")

    def delete(self, key: str) -> None:
        raise PermissionError("Decision evidence reader cannot delete")


class SnapshotArtifacts:
    """Cache raw bytes by the complete selected version, then validate a fresh model.

    The caller must read the active pointer anew. No mutable Pydantic model is shared.
    """

    def __init__(self, cache: KnowledgeReadCache, source: ArtifactStore, version: KnowledgeVersion):
        self.cache = cache
        self.source = source
        self.key = version.snapshot_key
        self.identity = f"snapshot:{id(source)}:" + fingerprint(version.model_dump(mode="json"))

    def get_json(self, key: str) -> str:
        if key != self.key:
            return self.source.get_json(key)
        return self.cache.get(
            self.identity, lambda: self.source.get_json(key).encode("utf-8")
        ).decode("utf-8")

    def put_json(self, key: str, body: str) -> None:
        raise PermissionError("Decision snapshot reader cannot write")

    def delete(self, key: str) -> None:
        raise PermissionError("Decision snapshot reader cannot delete")


_artifact_setup = Lock()


def decision_artifacts(state: Any) -> DecisionArtifacts:
    source = state.expansion_registry.artifacts
    with _artifact_setup:
        reader = getattr(state, "decision_artifact_reader", None)
        if not isinstance(reader, DecisionArtifacts) or reader.source is not source:
            reader = DecisionArtifacts(source)
            state.decision_artifact_reader = reader
        return reader
