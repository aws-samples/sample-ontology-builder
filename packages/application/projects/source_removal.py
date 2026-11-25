"""A source's tables taken out of the project's knowledge, as a version of its own: the
source removed, or one table of it deleted (core/knowledge/source_removal.py says what
goes). Published as a person's change is (approved, its graph and other languages after
it), so the knowledge never names a table its source no longer has."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from application.artifacts import ArtifactStore
from application.knowledge.knowledge_store import (
    KnowledgeRepository,
    KnowledgeVersion,
    load_snapshot,
    next_version,
    publish_version,
)
from core.knowledge.forms import carried
from core.knowledge.source_removal import removed_tables, without_source

log = logging.getLogger(__name__)


@dataclass
class SourceRemoval:
    knowledge: KnowledgeRepository
    artifacts: ArtifactStore
    # After a version is published: its graph loaded, its other languages' words started.
    published: Callable[[str, int], None]

    def remove(
        self,
        project_id: str,
        source_id: str,
        tables: frozenset[tuple[str, str]] | None = None,
    ) -> KnowledgeVersion | None:
        """The active knowledge without `source_id`'s tables (or those of `tables`, by
        database and name): the version published, or None when the knowledge names none
        of them (nothing to take out). A version published meanwhile raises
        VersionConflict: nothing is removed, and the caller says so."""
        active = self.knowledge.active(project_id)
        if active is None:
            return None
        snapshot = load_snapshot(self.artifacts, active)
        # The knowledge's own ids of the tables named (its identifier format's).
        ids = (
            None
            if tables is None
            else frozenset(
                t.id
                for t in snapshot.tables
                if t.source_id == source_id and (t.database, t.name) in tables
            )
        )
        explained = tables is None and source_id in snapshot.source_context
        if not removed_tables(snapshot, source_id, ids) and not explained:
            return None
        removed, skipped = without_source(snapshot, source_id, ids)
        if skipped:
            log.info("source.removed_edits_skipped %d", len(skipped))
        # Each item's words in the other languages, as the version before held them.
        removed = carried(removed, snapshot).model_copy(
            update={
                "version": next_version(self.knowledge, project_id),
                "created_at": datetime.now(UTC),
            }
        )
        what = "source" if tables is None else "tables"
        version = publish_version(
            self.artifacts,
            self.knowledge,
            removed,
            origin=f"{what}.removed:{source_id}",
            applied="approved",
            replaces=active.version,
        )
        if version.version != active.version:
            self.published(project_id, version.version)
        return version
