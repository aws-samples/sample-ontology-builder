"""The relationships of a project's tables that reach one row, read without a re-analysis.

Knowledge published before they were read (core.knowledge.same_rows) has a question asked
which relationship it means wherever two tables have several, though every row may reach the
same one by each. Here they are read on the active version as a publish reads them, their
queries run wherever the caller runs them, and the knowledge so known waits as a candidate
version made from it (`prepare`) for whoever promotes it: nothing else of it may change, and
a candidate already made from the same active version is taken again (json_field_refresh.
waiting).

The files an analysis listed (TableKnowledge.files_digest) may have changed since: what is
read here is not said to be of them (SameRows.held), so the next analysis reads it again.
"""

from collections.abc import Callable

from application.artifacts import ArtifactStore
from application.knowledge.json_field_refresh import candidate, digest_of
from application.knowledge.knowledge_store import (
    DecisionRefused,
    KnowledgeRepository,
    KnowledgeVersion,
    prepare_snapshot,
)
from core.analysis.athena import QueryResult
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.same_rows import SameRowsRead, measure_same_rows

ORIGIN = "same-rows:"
# What reading them changes of a version, and what a version made from another holds anew.
_READ = {"same_rows", "same_rows_read"}
_VERSION = {"version", "created_at"}


def measure(
    snapshot: KnowledgeSnapshot,
    query_within: Callable[[int], Callable[[str], QueryResult]],
    budget_bytes: int,
) -> tuple[KnowledgeSnapshot, list[SameRowsRead]]:
    """The snapshot with the relationships between each source's tables read, within
    `budget_bytes` for all of them, and how each two tables' read ended."""
    read = snapshot.model_copy(
        update={"tables": [t.model_copy(update={"files_digest": ""}) for t in snapshot.tables]}
    )
    made: list[SameRowsRead] = []
    for source_id in sorted({t.source_id for t in snapshot.tables}):
        left = budget_bytes - sum(r.scanned_bytes or 0 for r in made)
        read, found = measure_same_rows(read, query_within, left, source_id=source_id)
        made += found
    return snapshot.model_copy(update={name: getattr(read, name) for name in _READ}), made


def prepare(
    artifacts: ArtifactStore,
    knowledge: KnowledgeRepository,
    active: KnowledgeSnapshot,
    read: KnowledgeSnapshot,
    source_revision: int,
) -> KnowledgeVersion:
    """`read` (measure) as a candidate version made from the active one, not made active."""
    was, now = (
        s.model_dump(mode="json", exclude=_READ | _VERSION)
        for s in (active, prepare_snapshot(read, active))
    )
    if changed := sorted(key for key in was.keys() | now.keys() if was.get(key) != now.get(key)):
        raise DecisionRefused(f"The candidate changes more than they are: {', '.join(changed)}.")
    return candidate(
        artifacts,
        knowledge,
        read,
        origin=ORIGIN + digest_of(active),
        base_version=active.version,
        source_revision=source_revision,
    )
