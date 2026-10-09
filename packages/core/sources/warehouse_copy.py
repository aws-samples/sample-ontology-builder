"""A customer's warehouse copied once into our account (a warehouse_copy source).

Server-side CopyObject needs one principal that reads the source and writes the copy,
and the customer's role may not write our bucket (its policy is theirs, and stays as it
is). So each object is streamed: read in parts with the customer's session (a ranged
GET), written in parts with the worker's own role (a multipart upload), every object as
a multipart upload, its source ETag kept in its metadata. The source is only read.

Resumable: an object whose copy holds the same size and the source's ETag is done, and
skipped; one not finished leaves no object (its upload is aborted). The copy's key is
the import's prefix, then the source bucket and key: a table's location maps to the copy
by its prefix alone.
"""

from typing import Any

from pydantic import BaseModel

# The Glue fields a table or a partition is made with (TableInput, PartitionInput).
TABLE_INPUT = (
    "Name",
    "Description",
    "StorageDescriptor",
    "PartitionKeys",
    "TableType",
    "Parameters",
)
PARTITION_INPUT = ("Values", "StorageDescriptor", "Parameters")
PARTITIONS_A_CALL = 100
PART = 64 * 1024 * 1024


class SourceObject(BaseModel):
    bucket: str
    key: str
    size: int
    etag: str


class Copied(BaseModel):
    key: str
    size: int
    outcome: str  # "copied" | "done" (already copied) | "failed"
    reason: str = ""


def copy_key(import_id: str, bucket: str, key: str) -> str:
    """Where a source object is copied to, under the import's prefix."""
    return f"{import_id}/{bucket}/{key}"


def copy_location(copies_bucket: str, import_id: str, location: str) -> str:
    """A source location (s3://bucket/prefix) as the copy's."""
    bucket, _, prefix = location.removeprefix("s3://").partition("/")
    return f"s3://{copies_bucket}/{copy_key(import_id, bucket, prefix)}"


def count_sql(table: Any) -> str:
    """A table's rows counted per partition (its partition keys' values), or whole."""
    from sqlglot import exp

    def ident(name: str) -> str:
        return exp.to_identifier(name, quoted=True).sql(dialect="trino")

    source = f"{ident(table.database)}.{ident(table.name)}"
    keys = [ident(k.name) for k in table.partition_keys]
    if not keys:
        return f"SELECT count(*) FROM {source}"
    listed = ", ".join(keys)
    return f"SELECT {listed}, count(*) FROM {source} GROUP BY {listed} ORDER BY {listed}"
