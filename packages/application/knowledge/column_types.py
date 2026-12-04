"""A source's column types in the knowledge made the warehouse's, as a version of its own,
with no analysis: its tables imported again under the same names and columns
(projects/csv_reimport.py) are known as they were, of the types they now hold
(core/knowledge/column_types.py). Published as a person's change is (approved, its graph
and other languages after it)."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from application.artifacts import ArtifactStore
from application.knowledge.knowledge_store import (
    KnowledgeRepository,
    KnowledgeVersion,
    VersionConflict,
    load_snapshot,
    next_version,
    publish_version,
)
from core.knowledge.column_types import type_changes, with_catalog_types
from core.knowledge.forms import carried
from core.sources.catalog import Catalog

log = logging.getLogger(__name__)
# Versions another change may publish meanwhile before this one gives up.
TRIES = 3


@dataclass
class ColumnTypes:
    knowledge: KnowledgeRepository
    artifacts: ArtifactStore
    # After a version is published: its graph loaded, its other languages' words started.
    published: Callable[[str, int], None]

    def follow(self, project_id: str, source_id: str, catalog: Catalog) -> KnowledgeVersion | None:
        """The active knowledge with `source_id`'s columns of the types `catalog` holds: the
        version published, or None when it already says them (or knows none of them). A
        version published meanwhile is read again, TRIES times, then VersionConflict."""
        for _ in range(TRIES):
            active = self.knowledge.active(project_id)
            if active is None:
                return None
            snapshot = load_snapshot(self.artifacts, active)
            changes = type_changes(snapshot, source_id, catalog)
            if not changes:
                return None
            retyped = carried(with_catalog_types(snapshot, source_id, catalog), snapshot)
            retyped = retyped.model_copy(
                update={
                    "version": next_version(self.knowledge, project_id),
                    "created_at": datetime.now(UTC),
                }
            )
            try:
                version = publish_version(
                    self.artifacts,
                    self.knowledge,
                    retyped,
                    origin=f"tables.retyped:{source_id}",
                    applied="approved",
                    replaces=active.version,
                )
            except VersionConflict:
                continue
            log.info("knowledge.retyped %s columns=%d", source_id, len(changes))
            if version.version != active.version:
                self.published(project_id, version.version)
            return version
        raise VersionConflict(project_id)
