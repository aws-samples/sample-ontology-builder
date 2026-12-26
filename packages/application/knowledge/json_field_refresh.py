"""The fields of a project's JSON columns profiled again without a re-analysis.

Knowledge published before field profiles (core.analysis.json_values) knows each field
of a JSON column from a few of its objects only: a few of its values, never all of them,
and a number written as text read as text (JsonField.values_complete None). Here each
such field is profiled as an analysis now profiles it (`profile`: adapters.warehouse.
profile.profile_json_fields, its queries run wherever the caller runs them), over the
partition the version was analysed on (TableKnowledge.latest_partition), and known by
what that measures (knowledge.assemble.measured_fields).

Knowledge published before paths stepped beyond keys (core.analysis.json_text: a tuple's
positions, a text read as JSON) knows a JSON column by its keys only (ColumnKnowledge.
json_beyond_keys_read False). Its objects are read whole again, as an analysis reads them,
and each field beyond keys they hold that the knowledge does not is added (its fields of
keys kept as they are, by path) and profiled with the rest; the column is then known as
read, whether or not it holds one.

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
from core.analysis.json_text import BEYOND_KEYS, JsonField, keys_only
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
# What a column's dump holds of its JSON fields (ColumnKnowledge): all a refresh changes.
_FIELDS = {"json_fields", f"json_fields{BEYOND_KEYS}", "json_beyond_keys_read"}

# A table's JSON columns, each with the fields to profile, and those whose objects are
# read whole again (`sought`), profiled: its TableProfile, whose json_field_profiles are
# the fields measured (a field not there was not read) and whose columns those read again,
# each with the fields its objects hold now (profile_json_fields).
Profile = Callable[
    [Table, PartitionPin | None, list[tuple[str, list[JsonField]]], list[str]], TableProfile
]


def _named(column: str, field: JsonField) -> str:
    """The field's name as a column of its table (json_columns.field_name)."""
    name = field.name
    return column + ("" if name.startswith("[") else ".") + name


class FieldChange(BaseModel):
    """One field of a JSON column as the active version knows it (None: a field beyond
    keys it did not know), and as measured."""

    table: str
    column: str
    before: JsonField | None
    after: JsonField

    def said(self) -> str:
        after, before = self.after, self.before
        if after.kind == "array":
            listed = "a list (its tuple's positions are fields of their own)"
        elif after.values_complete:
            shown = ", ".join(after.values[:_SHOWN]) + (
                ", ..." if len(after.values) > _SHOWN else ""
            )
            listed = f"every value listed, {len(after.values)} ({shown})"
        elif after.values_complete is None:
            listed = f"not profiled: its {len(after.values)} seen in its objects"
        else:
            listed = f"not every value listed (many or long): its {len(after.values)} kept"
        number = "; numbers written as text, read as numbers" if after.numeric_text else ""
        was = (
            f"was {len(before.values)} seen in its objects"
            if before is not None
            else f"new: a {after.kind} field beyond keys"
        )
        return f"{self.table} {_named(self.column, after)}: {listed}{number} ({was})"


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
    # The JSON columns whose objects were read again for fields beyond keys (table and
    # column): each known as read now, whether or not it holds one, a change of its own.
    sought: list[str]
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


def unsought(table: TableKnowledge) -> list[str]:
    """The table's JSON columns whose objects were never read for fields beyond keys."""
    return [c.name for c in table.columns if c.json_fields and not c.json_beyond_keys_read]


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
    sought: list[str] = []
    scanned = 0
    for table in snapshot.tables:
        asked, seeking = unprofiled(table), unsought(table)
        if not asked and not seeking:
            tables.append(table)
            continue
        found, pin = catalog_table(table)
        measured = profile(found, pin, asked, seeking)
        scanned += measured.scanned_bytes
        read = {(p.name, tuple(p.path)) for p in measured.json_field_profiles}
        again = {c.name: c.json_fields for c in measured.columns if c.json_beyond_keys_read}
        columns = []
        for c in table.columns:
            if not c.json_fields:
                columns.append(c)
                continue
            fields, known = list(c.json_fields), c.json_beyond_keys_read
            if c.name in again:
                held = {tuple(f.path) for f in fields}
                fields += [
                    f for f in again[c.name] if not keys_only(f.path) and tuple(f.path) not in held
                ]
                known = True
                sought.append(f"{table.id} {c.name}")
            elif c.name in seeking:
                unread.append(f"{table.id} {c.name}: its objects not read again")
            unread += [
                f"{table.id} {_named(c.name, f)}"
                for f in fields
                if f.kind != "array"
                and f.values_complete is None
                and (c.name, tuple(f.path)) not in read
            ]
            now = measured_fields(
                c.name, fields, measured.json_field_profiles, measured.sample_rows
            )
            columns.append(
                c.model_copy(update={"json_fields": now, "json_beyond_keys_read": known})
            )
        tables.append(table.model_copy(update={"columns": columns}))
    refreshed = snapshot.model_copy(update={"tables": tables})
    return Refresh(
        project_id=snapshot.project_id,
        base_version=snapshot.version,
        source_revision=source_revision,
        digest=digest_of(snapshot),
        snapshot=refreshed,
        changes=changes_between(snapshot, refreshed),
        sought=sought,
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
                if old != field and (old is not None or not keys_only(field.path)):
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
                {k: v for k, v in column.items() if k not in _FIELDS} for column in table["columns"]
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
    origin: str = ORIGIN,
) -> KnowledgeVersion | None:
    """The candidate already made from this active version (`digest`: digest_of) and its
    sources as they are: a run again takes it, rather than read and make another. `origin`:
    what it was made by."""
    for version in knowledge.list(project_id):
        if (
            version.status == "candidate"
            and version.base_version == base_version
            and version.origin == origin + digest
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
    if not refresh.changes and not refresh.sought:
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
    return candidate(
        artifacts,
        knowledge,
        refresh.snapshot,
        origin=ORIGIN + refresh.digest,
        base_version=refresh.base_version,
        source_revision=refresh.source_revision,
    )


def candidate(
    artifacts: ArtifactStore,
    knowledge: KnowledgeRepository,
    snapshot: KnowledgeSnapshot,
    *,
    origin: str,
    base_version: int,
    source_revision: int,
) -> KnowledgeVersion:
    """`snapshot` written as a new version made from `base_version`, not made active."""
    return publish_version(
        artifacts,
        knowledge,
        snapshot.model_copy(
            update={
                "version": next_version(knowledge, snapshot.project_id),
                "created_at": datetime.now(UTC),
            }
        ),
        origin=origin,
        applied="approved",
        replaces=base_version,
        source_revision=source_revision,
        candidate=True,
    )
