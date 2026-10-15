"""Read current Glue descriptors before sizing the exact physical probe inputs."""

from datetime import UTC, datetime
from typing import Any

import boto3

from adapters.execution.probe_payload import pack_inventory
from adapters.warehouse.athena_glue import _table
from adapters.warehouse.inventory import inventory
from core.knowledge.proposal_identity import fingerprint
from core.sources.athena_glue import DEFAULT_CATALOG
from core.sources.catalog import Catalog, Table

RUNS_AS = {"current_probe_inventory": ("worker",)}
SUPPORTED = {"orc", "parquet", "csv", "text"}


def _descriptor(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "table_type": raw.get("TableType", ""),
        "parameters": raw.get("Parameters", {}),
        "storage": raw.get("StorageDescriptor", {}),
        "partition_keys": raw.get("PartitionKeys", []),
    }


def _check(storage: dict[str, Any], format: str) -> None:
    if format not in SUPPORTED or "symlink" in storage.get("InputFormat", "").lower():
        raise ValueError("Current Glue format has no supported physical input bound")
    if not storage.get("Location", "").startswith("s3://"):
        raise ValueError("Current Glue descriptor needs an explicit S3 location")
    if storage.get("AdditionalLocations"):
        raise ValueError("Multiple storage locations require a separate bounded plan")


def current_probe_inventory(
    session: boto3.Session, allowed: list[Table], *, catalog: str
) -> dict[str, Any]:
    """Captured tables authorize names only; no captured location or type is used."""
    if catalog != DEFAULT_CATALOG:
        raise ValueError("Bounded probes require the source's default Glue catalog")
    glue = session.client("glue")
    fresh, sized, descriptors = [], [], {}
    for name in allowed:
        raw = glue.get_table(DatabaseName=name.database, Name=name.name)["Table"]
        if raw.get("TableType") == "VIRTUAL_VIEW" or raw.get("TargetTable"):
            raise ValueError("Views and resource links are outside physical table probes")
        parameters = {
            key.lower(): str(value).lower() for key, value in raw.get("Parameters", {}).items()
        }
        if (
            parameters.get("projection.enabled") == "true"
            or parameters.get("table_type") in {"iceberg", "delta"}
            or raw.get("FederatedTable")
        ):
            raise ValueError("Projected or indirect inputs require a separate bounded plan")
        if raw["Name"] != name.name:
            raise ValueError("Glue returned a different table")
        table = _table(name.database, raw)
        _check(raw["StorageDescriptor"], table.storage_format)
        parts = []
        if table.partition_keys:
            pages = glue.get_paginator("get_partitions").paginate(
                DatabaseName=table.database, TableName=table.name, ExcludeColumnSchema=False
            )
            parts = [part for page in pages for part in page["Partitions"]]
            for part in parts:
                # A partition can have its own location, SerDe and input format.
                partition_table = _table(
                    table.database,
                    {"Name": table.name, "StorageDescriptor": part["StorageDescriptor"]},
                )
                _check(part["StorageDescriptor"], partition_table.storage_format)
                if partition_table.storage_format != table.storage_format:
                    raise ValueError("Partition format differs from the current table format")
        descriptor = {
            "athena_catalog": catalog,
            "table": _descriptor(raw),
            "partitions": [
                {"values": part["Values"], **_descriptor(part)}
                for part in sorted(parts, key=lambda part: part["Values"])
            ],
        }
        descriptors[table.qualified_name] = {
            "digest": fingerprint(descriptor),
            "descriptor": descriptor,
        }
        fresh.append(table)
        sized.append(inventory(session, table, parts))
    return pack_inventory(
        {
            "current_glue": True,
            "athena_catalog": catalog,
            "catalog": Catalog(
                captured_at=datetime.now(UTC),
                databases=sorted({table.database for table in fresh}),
                tables=fresh,
            ).model_dump(mode="json"),
            "tables": [table.model_dump(mode="json") for table in sized],
            "descriptors": descriptors,
        }
    )
