"""How many bytes one partition of a table holds, read from metadata: no data is scanned.

The scan estimate (query/scan_estimate) multiplies the partitions a question's SQL reads
by it, when the columns read were not measured (column_bytes). A partition is one value
of the first dated key (a day, with every hour or group under it); a table with no dated
partition is read whole, so its one partition is the whole table. Each part's size is what
the catalog already holds (its totalSize), else the objects under its location listed from
S3, less those the engine does not read. A dated table's is the average over its newest
RECENT_PARTITIONS partitions, the window its partition lags are measured over.

Any failure (a location the role may not list, a part with no location, no partitions)
leaves the table unsized: the estimate reads it without a size and refuses nothing on it.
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
    if isinstance(error, Unsized):
        return str(error)
    response = getattr(error, "response", None)
    code = response.get("Error", {}).get("Code") if isinstance(response, dict) else None
    return str(code or type(error).__name__)
