"""What a source's tables hold in S3, counted, never read: objects and bytes per table and
per partition, how the objects are encrypted (and in whose account a KMS key is), and the
buckets' region. The plan of a one-time copy of a warehouse is sized by it (2026-10-05):
read with the customer's session the analysis already holds, S3 listings and one HEAD a
table; no object's contents, no key's name, only counts, bytes and kinds.

Objects the engine does not read (a job's markers and leftovers: size._read) are not
counted. A part that cannot be listed (no location, the role refusing) is said, coded, and
the rest counted.
"""

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import boto3
from pydantic import BaseModel

from knoria_core.analysis.size import Unsized, _files, _kind
from knoria_core.sources.catalog import Table

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py).
RUNS_AS = {
    "_encryption": ("customer",),
    "_region": ("customer",),
}
WORKERS = 16


class PartCount(BaseModel):
    values: list[str]
    objects: int = 0
    bytes: int = 0
    unread: str = ""  # coded, when the part could not be listed


class TableInventory(BaseModel):
    table: str
    storage_format: str
    location: str
    partition_keys: list[str]
    partitions: list[PartCount]
    objects: int
    bytes: int
    # How one of its objects is encrypted: "AES256" (SSE-S3), "aws:kms", "aws:kms:dsse",
    # or "" when not said; the KMS key's account alone, never the key's name.
    encryption: str = ""
    kms_key_account: str = ""
    region: str = ""
    unread: list[str] = []


def _count(s3: Any, location: str) -> tuple[int, int, tuple[str, str] | None, str]:
    """A location's objects and bytes, one of them (to read its encryption), or why not."""
    try:
        files = _files(s3, location)
    except Exception as error:
        return 0, 0, None, _kind(error) if not isinstance(error, Unsized) else str(error)
    first = (files[0][0], files[0][1]) if files else None
    return len(files), sum(size for _, _, size in files), first, ""


def _encryption(s3: Any, bucket: str, key: str) -> tuple[str, str]:
    """An object's server-side encryption, and its KMS key's account (from the key ARN)."""
    head = s3.head_object(Bucket=bucket, Key=key)
    kind = head.get("ServerSideEncryption", "") or ""
    arn = head.get("SSEKMSKeyId", "") or ""
    return kind, arn.split(":")[4] if arn.count(":") >= 5 else ""


def _region(s3: Any, bucket: str) -> str:
    """A bucket's region (us-east-1 is said as None by S3)."""
    return s3.get_bucket_location(Bucket=bucket).get("LocationConstraint") or "us-east-1"


def inventory(
    session: boto3.Session, table: Table, partitions: list[dict[str, Any]]
) -> TableInventory:
    """A table's objects and bytes, per partition (its Glue `partitions`) or whole."""
    s3 = session.client("s3")
    parts = [
        (list(p.get("Values", [])), p.get("StorageDescriptor", {}).get("Location", ""))
        for p in partitions
    ] or [([], table.location)]
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        counted = list(pool.map(lambda part: _count(s3, part[1]), parts))
    found = [
        PartCount(values=values, objects=n, bytes=b, unread=why)
        for (values, _), (n, b, _, why) in zip(parts, counted, strict=True)
    ]
    result = TableInventory(
        table=table.qualified_name,
        storage_format=table.storage_format,
        location=table.location,
        partition_keys=[k.name for k in table.partition_keys],
        partitions=found if partitions else [],
        objects=sum(p.objects for p in found),
        bytes=sum(p.bytes for p in found),
        unread=sorted({p.unread for p in found if p.unread}),
    )
    sample = next((first for *_, first, _ in counted if first), None)
    if sample is None:
        return result
    bucket, key = sample
    update: dict[str, Any] = {}
    try:
        update["encryption"], update["kms_key_account"] = _encryption(s3, bucket, key)
    except Exception as error:
        update["unread"] = [*result.unread, f"encryption.{_kind(error)}"]
    try:
        update["region"] = _region(s3, bucket)
    except Exception as error:
        update["unread"] = [*update.get("unread", result.unread), f"region.{_kind(error)}"]
    return result.model_copy(update=update)
