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

from collections.abc import Iterable
from contextlib import suppress
from typing import Any

import boto3
from pydantic import BaseModel

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py).
RUNS_AS = {
    "_source_part": ("customer",),
    "_listed": ("customer",),
    "_source_table": ("customer",),
    "_copied": ("worker",),
    "_upload": ("worker",),
    "_create_database": ("worker",),
    "_create_table": ("worker",),
    "_create_partitions": ("worker",),
    "_erase_objects": ("worker",),
    "_erase_database": ("worker",),
}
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


def clients(customer: boto3.Session) -> tuple[Any, Any]:
    """The customer's S3 (their session: reads) and ours (the worker's role: writes)."""
    customer_s3 = customer.client("s3")
    our_s3 = boto3.client("s3")
    return customer_s3, our_s3


def _listed(customer_s3: Any, bucket: str, prefix: str) -> list[SourceObject]:
    """The objects under a source prefix, with their sizes and ETags."""
    found = []
    for page in customer_s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for o in page.get("Contents", []):
            found.append(SourceObject(bucket=bucket, key=o["Key"], size=o["Size"], etag=o["ETag"]))
    return found


def listed(customer_s3: Any, location: str) -> list[SourceObject]:
    """A location's objects, as the engine reads them (no markers, no leftovers)."""
    from knoria_core.analysis.size import _read

    bucket, _, prefix = location.removeprefix("s3://").partition("/")
    prefix = prefix if not prefix or prefix.endswith("/") else prefix + "/"
    return [o for o in _listed(customer_s3, bucket, prefix) if _read(o.key.removeprefix(prefix))]


def _source_part(customer_s3: Any, obj: SourceObject, start: int, end: int) -> bytes:
    got = customer_s3.get_object(
        Bucket=obj.bucket, Key=obj.key, Range=f"bytes={start}-{end}", IfMatch=obj.etag
    )
    return got["Body"].read()


def _copied(our_s3: Any, bucket: str, key: str, obj: SourceObject) -> bool:
    """Whether the copy holds the object already: its size and the source's ETag."""
    try:
        head = our_s3.head_object(Bucket=bucket, Key=key)
    except Exception as error:
        if getattr(error, "response", {}).get("Error", {}).get("Code") in ("404", "NoSuchKey"):
            return False
        raise
    return (
        head["ContentLength"] == obj.size
        and head.get("Metadata", {}).get("source-etag") == obj.etag
    )


def _upload(our_s3: Any, bucket: str, key: str, obj: SourceObject, parts: Iterable[bytes]) -> None:
    started = our_s3.create_multipart_upload(
        Bucket=bucket, Key=key, Metadata={"source-etag": obj.etag}
    )
    upload = started["UploadId"]
    try:
        done = []
        for number, body in enumerate(parts, 1):
            put = our_s3.upload_part(
                Bucket=bucket, Key=key, UploadId=upload, PartNumber=number, Body=body
            )
            done.append({"PartNumber": number, "ETag": put["ETag"]})
        our_s3.complete_multipart_upload(
            Bucket=bucket, Key=key, UploadId=upload, MultipartUpload={"Parts": done}
        )
    except Exception:
        our_s3.abort_multipart_upload(Bucket=bucket, Key=key, UploadId=upload)
        raise


def copy_object(
    customer_s3: Any, our_s3: Any, obj: SourceObject, copies_bucket: str, import_id: str
) -> Copied:
    """One object copied (or found copied), in PART-sized parts; a failure said, coded."""
    key = copy_key(import_id, obj.bucket, obj.key)
    try:
        if _copied(our_s3, copies_bucket, key, obj):
            return Copied(key=obj.key, size=obj.size, outcome="done")
        ranges = [(s, min(s + PART, obj.size) - 1) for s in range(0, max(obj.size, 1), PART)]
        parts = (_source_part(customer_s3, obj, s, e) if obj.size else b"" for s, e in ranges)
        _upload(our_s3, copies_bucket, key, obj, parts)
        return Copied(key=obj.key, size=obj.size, outcome="copied")
    except Exception as error:
        from knoria_core.analysis.size import _kind

        return Copied(key=obj.key, size=obj.size, outcome="failed", reason=_kind(error))


def glue_clients(customer: boto3.Session) -> tuple[Any, Any]:
    """The customer's Glue (their session: reads) and ours (the worker's role: writes)."""
    customer_glue = customer.client("glue")
    our_glue = boto3.client("glue")
    return customer_glue, our_glue


def _source_table(customer_glue: Any, database: str, name: str) -> dict[str, Any]:
    return customer_glue.get_table(DatabaseName=database, Name=name)["Table"]


def _moved(storage: dict[str, Any], copies_bucket: str, import_id: str) -> dict[str, Any]:
    """A storage descriptor as the copy's: its location under the import's prefix."""
    location = storage.get("Location", "")
    moved = copy_location(copies_bucket, import_id, location) if location else ""
    return {**storage, "Location": moved}


def _create_database(our_glue: Any, database: str) -> None:
    # A copy resumed: its database is there already.
    with suppress(our_glue.exceptions.AlreadyExistsException):
        our_glue.create_database(DatabaseInput={"Name": database})


def _create_table(our_glue: Any, database: str, table: dict[str, Any]) -> bool:
    """The table made in our database; False where it is there already (a copy resumed)."""
    try:
        our_glue.create_table(DatabaseName=database, TableInput=table)
    except our_glue.exceptions.AlreadyExistsException:
        return False
    return True


def _create_partitions(
    our_glue: Any, database: str, table: str, partitions: list[dict[str, Any]]
) -> list[str]:
    """The partitions made, PARTITIONS_A_CALL a call; each one refused, said (one there
    already, a copy resumed, is no failure)."""
    refused = []
    for start in range(0, len(partitions), PARTITIONS_A_CALL):
        chunk = partitions[start : start + PARTITIONS_A_CALL]
        made = our_glue.batch_create_partition(
            DatabaseName=database, TableName=table, PartitionInputList=chunk
        )
        for error in made.get("Errors", []):
            code = error.get("ErrorDetail", {}).get("ErrorCode", "")
            if code != "AlreadyExistsException":
                refused.append(f"{'/'.join(error.get('PartitionValues', []))}: {code}")
    return refused


def copy_catalog(
    customer_glue: Any,
    our_glue: Any,
    tables: list[tuple[str, str, list[dict[str, Any]]]],
    copies_bucket: str,
    import_id: str,
    database: str,
) -> dict[str, Any]:
    """Each (source database, table, its Glue partitions) made again in our database:
    the same columns, SerDe, format and partition keys, its locations the copy's."""
    _create_database(our_glue, database)
    made, partitions, refused = 0, 0, []
    for source_db, name, parts in tables:
        raw = _source_table(customer_glue, source_db, name)
        table = {k: raw[k] for k in TABLE_INPUT if k in raw}
        table["StorageDescriptor"] = _moved(
            raw.get("StorageDescriptor", {}), copies_bucket, import_id
        )
        made += _create_table(our_glue, database, table)
        inputs = [
            {
                **{k: p[k] for k in PARTITION_INPUT if k in p},
                "StorageDescriptor": _moved(
                    p.get("StorageDescriptor", {}), copies_bucket, import_id
                ),
            }
            for p in parts
        ]
        refused += [f"{name} {r}" for r in _create_partitions(our_glue, database, name, inputs)]
        partitions += len(inputs)
    return {"database": database, "tables": made, "partitions": partitions, "refused": refused}


def _erase_objects(our_s3: Any, bucket: str, prefix: str) -> int:
    """Every object under the import's prefix in our copies bucket, deleted; how many."""
    erased = 0
    for page in our_s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
        if keys:
            our_s3.delete_objects(Bucket=bucket, Delete={"Objects": keys, "Quiet": True})
            erased += len(keys)
    return erased


def _erase_database(our_glue: Any, database: str) -> int:
    """Our database for the import, its tables first; how many tables."""
    tables = [
        t["Name"]
        for page in our_glue.get_paginator("get_tables").paginate(DatabaseName=database)
        for t in page.get("TableList", [])
    ]
    for name in tables:
        our_glue.delete_table(DatabaseName=database, Name=name)
    our_glue.delete_database(Name=database)
    return len(tables)


def delete_copy(
    our_s3: Any, our_glue: Any, bucket: str, import_id: str, database: str
) -> dict[str, Any]:
    """What a copy made, removed: its objects under the import's prefix (the manifest
    with them) and its Glue database. Ours alone: the customer's side is only ever read.
    The project its source is in goes as any project does (its owner deletes it)."""
    if not database.startswith("kcopy_") or not import_id or "/" in import_id:
        raise ValueError("only a copy's own prefix and database are deleted")
    objects = _erase_objects(our_s3, bucket, f"{import_id}/")
    try:
        tables = _erase_database(our_glue, database)
    except our_glue.exceptions.EntityNotFoundException:
        tables = 0  # no catalog made, or deleted already
    return {"objects": objects, "tables": tables, "database": database}


def our_clients() -> tuple[Any, Any]:
    """Our S3 and Glue (the worker's role)."""
    our_s3 = boto3.client("s3")
    our_glue = boto3.client("glue")
    return our_s3, our_glue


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
