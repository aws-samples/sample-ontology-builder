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
from typing import Any

import boto3
from pydantic import BaseModel

# Who runs each AWS call made here (packages/api/tests/test_aws_calls.py).
RUNS_AS = {
    "_source_part": ("customer",),
    "_listed": ("customer",),
    "_copied": ("worker",),
    "_upload": ("worker",),
}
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
