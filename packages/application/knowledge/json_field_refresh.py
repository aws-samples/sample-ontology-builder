"""The fields of a project's JSON columns profiled again without a re-analysis.

Knowledge published before field profiles (core.analysis.json_values) knows each field
of a JSON column from a few of its objects only: a few of its values, never all of them,
and a number written as text read as text (JsonField.values_complete None). Here each
such field is profiled as an analysis now profiles it (`profile`: adapters.warehouse.
profile.profile_json_fields, its queries run wherever the caller runs them), over the
partition the version was analysed on (TableKnowledge.latest_partition), and known by
what that measures (knowledge.assemble.measured_fields).

The knowledge so changed waits as a candidate version made from the active one, for a
person to promote (knoria_ops promote): nothing else of it may change (`unexpected`), a
candidate already made from the same active version is taken again, and a field once
profiled is not asked again, so a run over the promoted version finds nothing to do.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel

from application.artifacts import ArtifactStore
from application.knowledge.knowledge_store import (
    DecisionRefused,
    KnowledgeRepository,
    KnowledgeVersion,
    next_version,
    prepare_snapshot,
    publish_version,
)
from core.analysis.json_text import JsonField
from core.analysis.profile import PartitionPin, TableProfile
from core.knowledge.assemble import measured_fields
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.knowledge.proposal_identity import fingerprint
from core.sources.catalog import Column, Table

ORIGIN = "json-fields:"
# A version's own number and time, which a candidate made from it holds anew.
_VERSION = {"version", "created_at"}
# The values a change shows of a field (FieldChange.said): enough to recognise it.
_SHOWN = 8

# A table's JSON columns, each with the fields to profile, profiled: its TableProfile,
# whose json_field_profiles are the fields measured (a field not there was not read).
Profile = Callable[[Table, PartitionPin | None, list[tuple[str, list[JsonField]]]], TableProfile]


class FieldChange(BaseModel):
    """One field of a JSON column as the active version knows it, and as measured."""

    table: str
    column: str
    before: JsonField
    after: JsonField

    def said(self) -> str:
        after, before = self.after, self.before
        if after.values_complete:
            shown = ", ".join(after.values[:_SHOWN]) + (
                ", ..." if len(after.values) > _SHOWN else ""
            )
            listed = f"every value listed, {len(after.values)} ({shown})"
        else:
            listed = f"not every value listed (many or long): its {len(after.values)} kept"
        number = "; numbers written as text, read as numbers" if after.numeric_text else ""
        return (
            f"{self.table} {self.column}.{after.name}: {listed}{number}"
            f" (was {len(before.values)} seen in its objects)"
        )


@dataclass
class Refresh:
    """What measuring the active version's unprofiled fields found (measure)."""

    project_id: str
    base_version: int
    source_revision: int
    digest: str
    # The active version with the fields measured: the candidate's knowledge.
    snapshot: KnowledgeSnapshot
    changes: list[FieldChange]
    # The fields left unprofiled (a read failed, or nothing was left to scan): table,
    # column and field, asked again by the next run.
    unread: list[str]
    # What else the candidate would change (prepare_snapshot over it): it is not made.
    unexpected: list[str]
    scanned_bytes: int


def digest_of(snapshot: KnowledgeSnapshot) -> str:
    """The active version as measured: a candidate made from it is made from this."""
    return fingerprint(snapshot.model_dump(mode="json"))


def unprofiled(table: TableKnowledge) -> list[tuple[str, list[JsonField]]]:
    """The table's JSON columns, each with its fields of a value no profile measured."""
    found = []
    for column in table.columns:
        fields = [f for f in column.json_fields if f.kind != "array" and f.values_complete is None]
        if fields:
            found.append((column.name, fields))
    return found


def catalog_table(table: TableKnowledge) -> tuple[Table, PartitionPin | None]:
    """The table as its profile's queries name it, and the partition its version was
    analysed on (its newest then): what the analysis's sample read."""
    found = Table(
        database=table.database,
        name=table.name,
        columns=[Column(name=c.name, type=c.type) for c in table.columns if not c.partition_key],
        partition_keys=[Column(name=c.name, type=c.type) for c in table.columns if c.partition_key],
    )
    if not table.latest_partition:
        return found, None
    pin = PartitionPin(
        values=table.latest_partition,
        partition_count=1,
        first=table.latest_partition,
        last=table.latest_partition,
    )
    return found, pin


def measure(snapshot: KnowledgeSnapshot, profile: Profile, *, source_revision: int) -> Refresh:
    """Each unprofiled field of the snapshot's JSON columns profiled (`profile`, one call a
    table) and known by what it measured; the snapshot otherwise as it is."""
    tables = []
    unread: list[str] = []
    scanned = 0
    for table in snapshot.tables:
        asked = unprofiled(table)
        if not asked:
            tables.append(table)
            continue
        found, pin = catalog_table(table)
        measured = profile(found, pin, asked)
        scanned += measured.scanned_bytes
        read = {(p.name, tuple(p.path)) for p in measured.json_field_profiles}
        unread += [
            f"{table.id} {name}.{f.name}"
            for name, fields in asked
            for f in fields
            if (name, tuple(f.path)) not in read
        ]
        columns = [
            c.model_copy(
                update={
                    "json_fields": measured_fields(
                        c.name, c.json_fields, measured.json_field_profiles
                    )
                }
            )
            if c.json_fields
            else c
            for c in table.columns
        ]
        tables.append(table.model_copy(update={"columns": columns}))
    refreshed = snapshot.model_copy(update={"tables": tables})
    return Refresh(
        project_id=snapshot.project_id,
        base_version=snapshot.version,
        source_revision=source_revision,
        digest=digest_of(snapshot),
        snapshot=refreshed,
        changes=changes_between(snapshot, refreshed),
        unread=unread,
        unexpected=unexpected(snapshot, refreshed),
        scanned_bytes=scanned,
    )


def changes_between(before: KnowledgeSnapshot, after: KnowledgeSnapshot) -> list[FieldChange]:
    """The fields of JSON columns `after` knows otherwise than `before`, in its order."""
    was = {
        (t.id, c.name, tuple(f.path)): f
        for t in before.tables
        for c in t.columns
        for f in c.json_fields
    }
    changes = []
    for table in after.tables:
        for column in table.columns:
            for field in column.json_fields:
                old = was.get((table.id, column.name, tuple(field.path)))
                if old is not None and old != field:
                    changes.append(
                        FieldChange(table=table.id, column=column.name, before=old, after=field)
                    )
    return changes


def unexpected(before: KnowledgeSnapshot, after: KnowledgeSnapshot) -> list[str]:
    """What of the knowledge other than its JSON fields `after` changes once published
    (prepare_snapshot derives the rest from it): the parts named, none expected."""
    was = _without_fields(before.model_dump(mode="json"))
    now = _without_fields(prepare_snapshot(after, before).model_dump(mode="json"))
    return sorted(
        key
        for key in was.keys() | now.keys()
        if key not in _VERSION and was.get(key) != now.get(key)
    )


def _without_fields(dumped: dict[str, Any]) -> dict[str, Any]:
    tables = [
        {
            **table,
            "columns": [
                {k: v for k, v in column.items() if k != "json_fields"}
                for column in table["columns"]
            ],
        }
        for table in dumped.get("tables", [])
    ]
    return {**dumped, "tables": tables}


def waiting(
    knowledge: KnowledgeRepository,
    project_id: str,
    base_version: int,
    digest: str,
    source_revision: int,
) -> KnowledgeVersion | None:
    """The candidate already made from this active version (`digest`: digest_of) and its
    sources as they are: a run again takes it, rather than read and make another."""
    for version in knowledge.list(project_id):
        if (
            version.status == "candidate"
            and version.base_version == base_version
            and version.origin == ORIGIN + digest
            and version.source_revision == source_revision
        ):
            return version
    return None


def prepare(
    artifacts: ArtifactStore, knowledge: KnowledgeRepository, refresh: Refresh
) -> KnowledgeVersion:
    """The refreshed knowledge as a candidate version made from the version it was
    measured on, not made active; the one already waiting when there is one."""
    if refresh.unexpected:
        changed = ", ".join(refresh.unexpected)
        raise DecisionRefused(f"The refresh changes more than JSON fields: {changed}.")
    if not refresh.changes:
        raise DecisionRefused("No JSON field changes: there is nothing to prepare.")
    found = waiting(
        knowledge,
        refresh.project_id,
        refresh.base_version,
        refresh.digest,
        refresh.source_revision,
    )
    if found is not None:
        return found
    snapshot = refresh.snapshot.model_copy(
        update={
            "version": next_version(knowledge, refresh.project_id),
            "created_at": datetime.now(UTC),
        }
    )
    return publish_version(
        artifacts,
        knowledge,
        snapshot,
        origin=ORIGIN + refresh.digest,
        applied="approved",
        replaces=refresh.base_version,
        source_revision=refresh.source_revision,
        candidate=True,
    )
