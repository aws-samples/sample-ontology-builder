"""How many bytes one partition of a table holds, read from metadata: no data is scanned.

The plan's cost check (I15) multiplies the partitions a question reads by it. A partition
is one value of the first dated key (a day, with every hour or group under it), as the
plan counts them; a table with no dated partition is read whole, so its one partition is
the whole table. Each part's size is what the catalog already holds (its totalSize), else
the objects under its location listed from S3, less those the engine does not read. A
dated table's is the average over its newest RECENT_PARTITIONS partitions, the window its
partition lags are measured over.

Any failure (a location the role may not list, a part with no location, no partitions)
leaves the table unsized: the cost check reads it without a size and says so.
"""

import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

import boto3

from knoria_core.sources.catalog import Table

# Who runs each AWS call made here (packages/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "_whole": ("api", "customer", "worker"),
    "listed": ("api", "customer", "worker"),
    "_files": ("api", "customer", "worker"),
    "_footer": ("api", "customer", "worker"),
}


if TYPE_CHECKING:
    from knoria_core.analysis.profile import PartitionPin

log = logging.getLogger(__name__)

_SCHEMES = ("s3", "s3a", "s3n")


class Unsized(Exception):
    """The catalog does not say where a part's files are."""


def held(parameters: dict[str, str]) -> int | None:
    """The bytes the catalog holds for a table or a partition (Hive's totalSize). -1 or 0
    is what a catalog writes when it did not count (Athena's CTAS writes -1): not held."""
    value = parameters.get("totalSize", "")
    return int(value) if value.isdigit() and int(value) > 0 else None


def _read(key: str) -> bool:
    """Whether the engine reads the object: not one whose name, or a folder's on the
    way to it, begins with "_" or "." (a job's marker, its leftovers, a checksum)."""
    return not any(part.startswith(("_", ".")) for part in key.split("/"))


def listed(s3: Any, location: str) -> int:
    """The bytes of the objects under a location the engine reads."""
    url = urlparse(location)
    if url.scheme not in _SCHEMES or not url.netloc:
        raise Unsized("no location")
    prefix = url.path.lstrip("/")
    prefix = prefix if not prefix or prefix.endswith("/") else prefix + "/"
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=url.netloc, Prefix=prefix)
    return sum(
        o["Size"]
        for page in pages
        for o in page.get("Contents", [])
        if _read(o["Key"].removeprefix(prefix))
    )


def _sized(s3: Any, parts: Iterable[dict[str, Any]]) -> int:
    """The bytes of Glue partitions, each as the catalog holds it or listed."""
    total = 0
    for part in parts:
        size = held(part.get("Parameters", {}))
        location = part.get("StorageDescriptor", {}).get("Location", "")
        total += size if size is not None else listed(s3, location)
    return total


def _whole(session: boto3.Session, s3: Any, table: Table, partitions: list[dict[str, Any]]) -> int:
    """The bytes of the whole table: its partitions' as the catalog holds them all, else
    the table's own (the catalog's, or listed under its location)."""
    sizes = [held(p.get("Parameters", {})) for p in partitions]
    if partitions and all(s is not None for s in sizes):
        return sum(s for s in sizes if s is not None)
    if not table.partition_keys:
        raw = session.client("glue").get_table(DatabaseName=table.database, Name=table.name)
        size = held(raw["Table"].get("Parameters", {}))
        if size is not None:
            return size
    return listed(s3, table.location)


def partition_bytes(
    session: boto3.Session,
    table: Table,
    partitions: list[dict[str, Any]],
    pin: PartitionPin | None,
) -> int | None:
    """The bytes of one partition of the table (its Glue `partitions`, pinned as `pin`),
    or None when they cannot be read."""
    try:
        if table.partition_keys and not partitions:
            raise Unsized("no partitions")
        s3 = session.client("s3")
        if pin is None or not pin.recent:
            return _whole(session, s3, table, partitions)
        at = [k.name for k in table.partition_keys].index(pin.temporal_keys[0])
        days = [[p for p in partitions if p["Values"][at] == day] for day in pin.recent]
        return round(sum(_sized(s3, parts) for parts in days) / len(days))
    except Exception as error:
        # The table id alone: an error names the bucket and the role.
        log.warning("partition bytes of %s not measured (%s)", table.qualified_name, _kind(error))
        return None


def _kind(error: Exception) -> str:
    """What failed, without where: an AWS error's code, or what was missing."""
    from knoria_core.analysis.footer import NotParquet

    if isinstance(error, Unsized):
        return str(error)
    if isinstance(error, NotParquet):
        return "not_parquet"
    response = getattr(error, "response", None)
    code = response.get("Error", {}).get("Code") if isinstance(response, dict) else None
    return str(code or type(error).__name__)


# A columnar table's columns are measured on its newest SAMPLED partitions, each from the
# footers of at most FILES of its files (the largest): the share of each column in those
# files' bytes, times the partition's bytes (all its files', as `listed` counts them).
SAMPLED = 3
FILES = 4
# A footer past this is not read (a file of very many row groups or columns): the table is
# left unmeasured, said, rather than its footer held whole.
FOOTER_MAX = 16 * 1024 * 1024


def _files(s3: Any, location: str) -> list[tuple[str, str, int]]:
    """(bucket, key, size) of each object under a location the engine reads."""
    url = urlparse(location)
    if url.scheme not in _SCHEMES or not url.netloc:
        raise Unsized("no location")
    prefix = url.path.lstrip("/")
    prefix = prefix if not prefix or prefix.endswith("/") else prefix + "/"
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=url.netloc, Prefix=prefix)
    return [
        (url.netloc, o["Key"], o["Size"])
        for page in pages
        for o in page.get("Contents", [])
        if _read(o["Key"].removeprefix(prefix)) and o["Size"] > 0
    ]


def _footer(s3: Any, bucket: str, key: str, size: int) -> dict[str, int]:
    """A Parquet file's columns' compressed bytes, from two ranged reads of its tail."""
    from knoria_core.analysis.footer import TAIL, column_bytes, footer_length

    def tail(n: int) -> bytes:
        got = s3.get_object(Bucket=bucket, Key=key, Range=f"bytes={max(size - n, 0)}-{size - 1}")
        return got["Body"].read()

    length = footer_length(tail(TAIL))
    if length + TAIL > size:
        raise Unsized("footer past the file")
    if length > FOOTER_MAX:
        raise Unsized("footer over the cap")
    return column_bytes(tail(length + TAIL)[:length])


def _partition_columns(s3: Any, locations: list[str]) -> dict[str, int] | None:
    """One partition's columns' compressed bytes, from the footers of its largest files
    scaled to all of its files' bytes; None when it has no file."""
    files = [f for location in locations for f in _files(s3, location)]
    if not files:
        return None
    whole = sum(size for *_, size in files)
    read = sorted(files, key=lambda f: -f[2])[:FILES]
    found: dict[str, int] = {}
    for bucket, key, size in read:
        for column, n in _footer(s3, bucket, key, size).items():
            found[column.lower()] = found.get(column.lower(), 0) + n
    seen = sum(size for *_, size in read)
    return {c: round(n * whole / seen) for c, n in found.items()}


def column_bytes(
    session: boto3.Session,
    table: Table,
    partitions: list[dict[str, Any]],
    pin: PartitionPin | None,
) -> tuple[dict[str, int], str]:
    """Each column's compressed bytes in one partition of a Parquet table (as partition_bytes
    counts one), the average over SAMPLED of its newest partitions, the newest itself left
    out (it may be loading still); and when they are not measured, why, coded (another
    format, a footer over the cap, the customer's role refusing the read: AccessDenied).
    Unmeasured, the bytes of the whole partition are an upper bound. A footer's bytes are
    neither kept, logged nor said: its statistics hold the data's values."""
    if table.storage_format != "parquet":
        return {}, "column_bytes.not_columnar"
    try:
        s3 = session.client("s3")
        if pin is None or not pin.recent:
            locations = [[p.get("StorageDescriptor", {}).get("Location", "") for p in partitions]]
            if not partitions:
                locations = [[table.location]]
        else:
            at = [k.name for k in table.partition_keys].index(pin.temporal_keys[0])
            days = (pin.recent[:-1] if len(pin.recent) > 1 else pin.recent)[-SAMPLED:]
            locations = [
                [
                    p.get("StorageDescriptor", {}).get("Location", "")
                    for p in partitions
                    if p["Values"][at] == day
                ]
                for day in days
            ]
        measured = [m for m in (_partition_columns(s3, ls) for ls in locations) if m is not None]
        if not measured:
            return {}, "column_bytes.no_files"
        names = {c for m in measured for c in m}
        found = {
            c: round(sum(m.get(c, 0) for m in measured) / len(measured)) for c in sorted(names)
        }
        return found, ""
    except Exception as error:
        # Coded, never the error's text: a footer's bytes may be in it.
        code = f"column_bytes.{_kind(error)}".replace(" ", "_")
        log.warning("column bytes of %s not measured (%s)", table.qualified_name, code)
        return {}, code
