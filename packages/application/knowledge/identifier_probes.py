"""Generate one bounded physical-table probe for every table of a reviewed snapshot."""

from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, Field

from application.knowledge.identifier_verification import BenchmarkCase, TableProbe
from core.analysis.inventory import TableInventory
from core.analysis.profile import TEMPORAL_PARTITION
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.sources.catalog import Catalog

MAX_QUERY_BYTES = 5_000_000_000


class ProbePlan(BaseModel):
    project_id: str
    base_version: int
    created_at: datetime
    expires_at: datetime
    per_query_bytes: int = MAX_QUERY_BYTES
    cases: list[BenchmarkCase] = Field(default_factory=list)
    blocked: list[dict[str, str]] = Field(default_factory=list)

    @property
    def ready(self) -> bool:
        return not self.blocked


def _canonical(value: str, kind: str) -> str:
    kind = kind.lower()
    if kind in {"tinyint", "smallint", "int", "integer", "bigint"}:
        return str(int(value))
    if kind == "char" or kind.startswith("char("):
        return value.rstrip(" ")
    return value


def _date_key(value: str) -> datetime:
    """Compare calendar components, keeping the original literal for the SQL."""
    digits = "".join(character for character in value if character.isdigit())
    if len(digits) not in {6, 8, 10, 12}:
        raise ValueError(f"Unsupported temporal partition: {value}")
    return datetime(
        int(digits[:4]),
        int(digits[4:6]),
        int(digits[6:8]) if len(digits) >= 8 else 1,
        int(digits[8:10]) if len(digits) >= 10 else 0,
        int(digits[10:12]) if len(digits) >= 12 else 0,
    )


def probe_plan(
    snapshot: KnowledgeSnapshot,
    catalogs: dict[str, Catalog],
    inventories: dict[str, list[TableInventory]],
    *,
    per_query_bytes: int = MAX_QUERY_BYTES,
    now: datetime | None = None,
    source_formats: dict[str, str] | None = None,
    descriptor_digests: dict[str, dict[str, str]] | None = None,
) -> ProbePlan:
    if not 0 < per_query_bytes <= MAX_QUERY_BYTES:
        raise ValueError("Per-query limit must be positive and at most 5 GB")
    now = now or datetime.now(UTC)
    plan = ProbePlan(
        project_id=snapshot.project_id,
        base_version=snapshot.version,
        created_at=now,
        expires_at=now + timedelta(minutes=30),
        per_query_bytes=per_query_bytes,
    )
    for table in sorted(snapshot.tables, key=lambda t: t.id):
        try:
            physical = f"{table.database}.{table.name}"
            catalog = next(
                t for t in catalogs[table.source_id].tables if t.qualified_name == physical
            )
            inventory = next(t for t in inventories[table.source_id] if t.table == physical)
            if inventory.unread or not inventory.location.startswith("s3://"):
                raise ValueError("An explicit readable S3 inventory is required")
            storage_format = inventory.storage_format.lower() or (source_formats or {}).get(
                table.source_id, ""
            )
            if storage_format not in {"orc", "parquet", "text", "csv"}:
                raise ValueError("This storage format has no supported input byte bound")
            types = {c.name: c.type for c in catalog.partition_keys}
            if list(types) != inventory.partition_keys:
                raise ValueError("The partition catalog changed")
            partition: dict[str, str] = {}
            selection = "unpartitioned"
            size = inventory.bytes
            if types:
                if not inventory.partitions or any(p.unread for p in inventory.partitions):
                    raise ValueError("Partition inventory is missing or unreadable")
                keys = list(types)
                if any(len(p.values) != len(keys) for p in inventory.partitions):
                    raise ValueError("Partition values do not match the catalog")
                dated = [
                    i
                    for i in range(len(keys))
                    if all(TEMPORAL_PARTITION.fullmatch(p.values[i]) for p in inventory.partitions)
                ]
                if dated:
                    newest = max(
                        inventory.partitions,
                        key=lambda p: (
                            tuple(_date_key(p.values[i]) for i in dated),
                            tuple(p.values),
                        ),
                    )
                    selection = "latest"
                else:
                    populated = [p for p in inventory.partitions if p.objects > 0]
                    newest = min(
                        populated or inventory.partitions,
                        key=lambda p: (p.bytes, tuple(p.values)),
                    )
                    selection = "representative"
                wanted = tuple(
                    _canonical(v, types[k]) for k, v in zip(keys, newest.values, strict=True)
                )
                matches = [
                    p
                    for p in inventory.partitions
                    if tuple(_canonical(v, types[k]) for k, v in zip(keys, p.values, strict=True))
                    == wanted
                ]
                if len(matches) != 1:
                    raise ValueError(
                        "Partition literals would select more than one physical partition"
                    )
                partition = dict(zip(keys, newest.values, strict=True))
                size = newest.bytes
            if size < 0 or size > per_query_bytes:
                raise ValueError(f"Input bytes {size} exceed the per-query bound {per_query_bytes}")
            probe = TableProbe(
                table=table.id,
                source_id=table.source_id,
                database=table.database,
                name=table.name,
                partition=partition,
                partition_types=types,
                input_bytes=size,
                inventory_digest=fingerprint(
                    inventory.model_copy(
                        update={"partitions": sorted(inventory.partitions, key=lambda p: p.values)}
                    ).model_dump(mode="json")
                ),
                checked_at=now,
                partition_selection=selection,
                descriptor_digest=(descriptor_digests or {})
                .get(table.source_id, {})
                .get(physical, ""),
            )
            probe.sql(snapshot)  # Reject unsupported types before any warehouse execution.
            plan.cases.append(
                BenchmarkCase(
                    id=f"table-{fingerprint([table.source_id, table.id])[:24]}",
                    title=f"Physical table: {physical}",
                    tables=[table.id],
                    probe=probe,
                    comparison="columns_and_rows",
                )
            )
        except (KeyError, StopIteration, ValueError) as error:
            plan.blocked.append(
                {"table": table.id, "reason": str(error) or "Missing table inventory"}
            )
    return plan
