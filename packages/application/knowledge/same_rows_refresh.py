"""The relationships of a project's tables that reach one row, read without a re-analysis.

Knowledge published before they were read (core.knowledge.same_rows) has a question asked
which relationship it means wherever two tables have several, though every row may reach the
same one by each. Here they are read on the active version as a publish reads them, their
queries run wherever the caller runs them, and the knowledge so known waits as a candidate
version made from it (`prepare`) for whoever promotes it: nothing else of it may change but
what any publish of it derives anew (`derived_again`), and a candidate already made from the
same active version is taken again (json_field_refresh.waiting).

The files an analysis listed (TableKnowledge.files_digest) may have changed since: what is
read here is not said to be of them (SameRows.held), so the next analysis reads it again.

What the version knows and could not be read now (the budget spent, a query that failed)
stands as it was, where what it was read from is what the version holds. Where nothing says
so, it is `unread`: a version without it would ask again what this one answers, so the caller
writes none.
"""

from collections.abc import Callable
from typing import Any

from application.artifacts import ArtifactStore
from application.knowledge.json_field_refresh import candidate, digest_of
from application.knowledge.knowledge_store import (
    DecisionRefused,
    KnowledgeRepository,
    KnowledgeVersion,
    prepare_snapshot,
)
from application.knowledge.reference_repair import DERIVED
from core.analysis.athena import QueryResult
from core.knowledge.model import KnowledgeSnapshot, SameRows
from core.knowledge.same_rows import COUNTED, SameRowsRead, measure_same_rows
from core.query.plan.same_rows import as_read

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
    `budget_bytes` for all of them, and how each two tables' read ended. What it knew already
    and is read the same stays as it was; what it knew of the ways a document's definition asks
    between is read again with the rest."""
    read = snapshot
    made: list[SameRowsRead] = []
    for source_id in sorted({t.source_id for t in snapshot.tables}):
        left = budget_bytes - sum(r.scanned_bytes or 0 for r in made)
        read, found = measure_same_rows(
            read,
            query_within,
            left,
            source_id=source_id,
            previous=snapshot,
            again=True,
            asked=[fact.paths for fact in snapshot.same_rows],
        )
        made += found
    known = {_said(fact): fact for fact in snapshot.same_rows}
    facts = [known.get(_said(f), f.model_copy(update={"held": ""})) for f in read.same_rows]
    return read.model_copy(update={"same_rows": facts}), made


def learned(snapshot: KnowledgeSnapshot, read: KnowledgeSnapshot) -> bool:
    """Whether `read` (measure) says anything of the relationships that the snapshot did not."""
    was, now = (sorted(map(_said, s.same_rows)) for s in (snapshot, read))
    return (was, snapshot.same_rows_read) != (now, read.same_rows_read)


def unread(
    snapshot: KnowledgeSnapshot, read: KnowledgeSnapshot, made: list[SameRowsRead]
) -> list[SameRows]:
    """What the snapshot knew of two tables and `read` does not, though their rows were not
    counted (`made`)."""
    left = {(r.table, r.other_table) for r in made if r.outcome not in COUNTED}
    known = set(map(_said, read.same_rows))
    return [
        fact
        for fact in snapshot.same_rows
        if (fact.table, fact.other_table) in left
        and _said(fact) not in known
        and len(as_read(snapshot, fact)) > 1
    ]


def _said(fact: SameRows) -> str:
    """What a fact says, but for the day it was read and the files it was read from."""
    return fact.model_dump_json(exclude={"held", "read_on"})


def derived_again(active: KnowledgeSnapshot) -> dict[str, tuple[int, int]]:
    """What a publish of the active version as it stands derives otherwise than it holds, by
    name, with how many there were and are: lists that follow from the rest of the knowledge
    (the words several metrics are named by), found by the rules of today where the version
    was published by earlier ones."""
    was, now = _held(active), _held(prepare_snapshot(active, active))
    return {
        key: (len(was.get(key) or []), len(now.get(key) or []))
        for key in sorted(_unlike(was, now) & DERIVED)
    }


def _held(snapshot: KnowledgeSnapshot) -> dict[str, Any]:
    return snapshot.model_dump(mode="json", exclude=_VERSION)


def _unlike(a: dict[str, Any], b: dict[str, Any]) -> set[str]:
    return {key for key in a.keys() | b.keys() if a.get(key) != b.get(key)}


def prepare(
    artifacts: ArtifactStore,
    knowledge: KnowledgeRepository,
    active: KnowledgeSnapshot,
    read: KnowledgeSnapshot,
    source_revision: int,
) -> KnowledgeVersion:
    """`read` (measure) as a candidate version made from the active one, not made active.
    Refused where it differs in anything else from the active one as a publish makes it, or
    where that differs from the active one itself in more than what is derived."""
    anew = _held(prepare_snapshot(active, active))
    by_reading = _unlike(anew, _held(prepare_snapshot(read, active))) - _READ
    by_publishing = _unlike(_held(active), anew) - DERIVED
    if changed := sorted(by_reading | by_publishing):
        raise DecisionRefused(f"The candidate changes more than they are: {', '.join(changed)}.")
    return candidate(
        artifacts,
        knowledge,
        read,
        origin=ORIGIN + digest_of(active),
        base_version=active.version,
        source_revision=source_revision,
    )
