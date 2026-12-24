"""A table's bytes read from S3: its partitions' objects listed, its files' footers read
(core.analysis.size's layout rules)."""

import hashlib
import json
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

import boto3

# Its FOOTER_MAX is read when a footer is: the cap is core's.
from core.analysis import size as size_rules
from core.analysis.size import (
    FILES,
    ORC_TAIL,
    SAMPLED,
    STRIPES,
    Unsized,
    apportioned,
    by_column,
    held,
    log,
)
from core.sources.catalog import Table

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).

if TYPE_CHECKING:
    from core.analysis.profile import PartitionPin

RUNS_AS = {
    "_whole": ("api", "customer", "worker"),
    "listed": ("api", "customer", "worker"),
    "_files": ("api", "customer", "worker"),
    "files_digest": ("api", "customer", "worker"),
    "_parquet_footer": ("api", "customer", "worker"),
    "_orc_footer": ("api", "customer", "worker"),
}

_SCHEMES = ("s3", "s3a", "s3n")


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
    or None when they cannot be read. A table with no storage location and no partitions
    (one of a catalog made in Athena: a JDBC data source, a connector) has no files to
    size: None without asking Glue, which does not hold it (each ask was an access denied
    in the customer's trail, 28 in one analysis of 14 tables, 2026-12-01)."""
    if not table.location and not table.partition_keys and not partitions:
        log.warning("partition bytes of %s not measured (no location)", table.qualified_name)
        return None
    try:
        if table.partition_keys and not partitions:
            raise Unsized("no partitions")
        s3 = session.client("s3")
        if pin is None or not pin.recent:
            return _whole(session, s3, table, partitions)
        at = [k.name for k in table.partition_keys].index(pin.temporal_keys[0])
        days = [[p for p in partitions if p["Values"][at] == day] for day in pin.recent]
        return max(_sized(s3, parts) for parts in days)
    except Exception as error:
        # The table id alone: an error names the bucket and the role.
        log.warning("partition bytes of %s not measured (%s)", table.qualified_name, _kind(error))
        return None


def _kind(error: Exception) -> str:
    """What failed, without where: an AWS error's code, or what was missing."""
    from core.analysis.footer import NotParquet
    from core.analysis.orc_footer import NotOrc, UnreadCodec

    if isinstance(error, Unsized):
        return str(error)
    if isinstance(error, NotParquet):
        return "not_parquet"
    if isinstance(error, UnreadCodec):
        return f"orc_codec_{error}"
    if isinstance(error, NotOrc):
        return "not_orc"
    response = getattr(error, "response", None)
    code = response.get("Error", {}).get("Code") if isinstance(response, dict) else None
    return str(code or type(error).__name__)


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


def files_digest(session: boto3.Session, table: Table) -> str:
    """What a table of no partitions holds, as one digest: every object kept under its
    location by its name, size and ETag (S3 gives other content another), so two alike hold
    the same rows. Those the engine does not read as rows are in it too: a table format's log
    says which of the files are the table's, and may change while no file does. "" where that
    is not told: a table of partitions, one of no files, one of more objects than one listing
    gives, one whose files are elsewhere (a list of them kept here), or files the role may
    not list."""
    url = urlparse(table.location or "")
    if table.partition_keys or url.scheme not in _SCHEMES or not url.netloc:
        return ""
    prefix = url.path.lstrip("/")
    prefix = prefix if not prefix or prefix.endswith("/") else prefix + "/"
    try:
        raw = session.client("glue").get_table(DatabaseName=table.database, Name=table.name)
        page = session.client("s3").list_objects_v2(Bucket=url.netloc, Prefix=prefix)
    except Exception as error:
        log.warning("files of %s not listed (%s)", table.qualified_name, _kind(error))
        return ""
    if "symlink" in raw["Table"].get("StorageDescriptor", {}).get("InputFormat", "").lower():
        return ""
    objects = [[o["Key"], o["Size"], o["ETag"]] for o in page.get("Contents", [])]
    if page.get("IsTruncated") or not any(_read(o[0].removeprefix(prefix)) for o in objects):
        return ""
    return hashlib.sha256(json.dumps([url.netloc, sorted(objects)]).encode()).hexdigest()


def _parquet_footer(
    s3: Any, bucket: str, key: str, size: int, groups: list[int] | None = None
) -> dict[str, int]:
    """A Parquet file's columns' compressed bytes, from two ranged reads of its tail; its
    row groups' bytes appended to `groups`."""
    from core.analysis.footer import TAIL, column_bytes, footer_length

    def tail(n: int) -> bytes:
        got = s3.get_object(Bucket=bucket, Key=key, Range=f"bytes={max(size - n, 0)}-{size - 1}")
        return got["Body"].read()

    length = footer_length(tail(TAIL))
    if length + TAIL > size:
        raise Unsized("footer past the file")
    if length > size_rules.FOOTER_MAX:
        raise Unsized("footer over the cap")
    return column_bytes(tail(length + TAIL)[:length], groups)


def _orc_footer(
    s3: Any, bucket: str, key: str, size: int, groups: list[int] | None = None
) -> dict[str, int]:
    """An ORC file's top-level fields' bytes on disk, over its STRIPES largest stripes:
    from a ranged read of its tail (two when the footer is past ORC_TAIL), then one of each
    stripe's footer; every stripe's bytes (its footer says them) appended to `groups`."""
    from core.analysis.orc_footer import (
        POSTSCRIPT_MAX,
        NotOrc,
        column_bytes,
        footer,
        postscript,
        streams,
    )

    def read(start: int, n: int) -> bytes:
        got = s3.get_object(Bucket=bucket, Key=key, Range=f"bytes={start}-{start + n - 1}")
        return got["Body"].read()

    tail = read(max(size - ORC_TAIL, 0), min(size, ORC_TAIL))
    ps = postscript(tail[-POSTSCRIPT_MAX:])
    if ps.footer_length > size_rules.FOOTER_MAX:
        raise Unsized("footer over the cap")
    end = size - ps.length - 1  # where the footer ends
    if ps.footer_length > end:
        raise Unsized("footer past the file")
    if ps.footer_length + ps.length + 1 > len(tail):
        tail = read(end - ps.footer_length, ps.footer_length + ps.length + 1)
    held = len(tail) - ps.length - 1
    file = footer(tail[held - ps.footer_length : held], ps)
    if groups is not None:
        groups += [s.index_length + s.data_length + s.footer_length for s in file.stripes]
    read_ = []
    for stripe in sorted(file.stripes, key=lambda s: -(s.index_length + s.data_length))[:STRIPES]:
        if stripe.footer_at + stripe.footer_length > end - ps.footer_length:
            raise NotOrc("stripe past the file")
        if stripe.footer_length > size_rules.FOOTER_MAX:
            raise Unsized("footer over the cap")
        read_.append(streams(read(stripe.footer_at, stripe.footer_length), ps))
    return column_bytes(file, read_)


def _partition_chunks(
    s3: Any, locations: list[str], table: Table, groups: list[int] | None = None
) -> dict[str, int]:
    """The compressed bytes of each column's chunks in a partition's largest files; their
    stripes' or row groups' bytes appended to `groups`."""
    files = [f for location in locations for f in _files(s3, location)]
    found: dict[str, int] = {}
    for bucket, key, size in sorted(files, key=lambda f: -f[2])[:FILES]:
        if table.storage_format == "orc":
            columns = by_column(_orc_footer(s3, bucket, key, size, groups), table)
        else:
            columns = _parquet_footer(s3, bucket, key, size, groups)
        for column, n in columns.items():
            found[column.lower()] = found.get(column.lower(), 0) + n
    return found


def column_bytes(
    session: boto3.Session,
    table: Table,
    partitions: list[dict[str, Any]],
    pin: PartitionPin | None,
    whole: int | None,
    groups: list[int] | None = None,
) -> tuple[dict[str, int], str]:
    """Each column's compressed bytes in one partition of a Parquet or ORC table: its share
    of the chunk bytes (an ORC field's streams) in the footers of its SAMPLED newest
    partitions' largest files (an ORC file's STRIPES largest stripes), times
    `whole` (the table's partition_bytes). They sum to `whole`, to the byte. The share does
    not depend on a partition being whole (a partition still loading has the same columns'
    mix), so no partition is left out; any bias of recency is partition_bytes' alone, and
    the one floor validated over answers covers both. Known biases: a file's overhead (its
    footer, the pages' headers) is spread over the columns by their shares, overstating
    each a little, the conservative way, where every file was read; where the largest
    FILES were, the others may mix their columns otherwise, and a column's figure is off
    its own chunks' by no more than those files' bytes, either way. partition_bytes, the
    largest of the newest partitions, is an upper bound of any of them (more refusals
    than a mean would make, the floor validated over reads scaling them down).

    Not measured, why, coded: another format, no partition_bytes, no files, a footer over
    the cap, an ORC codec not read (orc_codec_lz4, orc_codec_lzo), the customer's role
    refusing the read (AccessDenied); then the whole
    partition is the upper bound. A footer's bytes are neither kept, logged nor said: its
    statistics hold the data's values."""
    if table.storage_format not in ("parquet", "orc"):
        return {}, "column_bytes.not_columnar"
    if whole is None:
        return {}, "column_bytes.no_partition_bytes"
    try:
        s3 = session.client("s3")
        if pin is None or not pin.recent:
            locations = [[p.get("StorageDescriptor", {}).get("Location", "") for p in partitions]]
            if not partitions:
                locations = [[table.location]]
        else:
            at = [k.name for k in table.partition_keys].index(pin.temporal_keys[0])
            locations = [
                [
                    p.get("StorageDescriptor", {}).get("Location", "")
                    for p in partitions
                    if p["Values"][at] == day
                ]
                for day in pin.recent[-SAMPLED:]
            ]
        chunks: dict[str, int] = {}
        for ls in locations:
            for column, n in _partition_chunks(s3, ls, table, groups).items():
                chunks[column] = chunks.get(column, 0) + n
        if not sum(chunks.values()):
            return {}, "column_bytes.no_files"
        return apportioned(chunks, whole), ""
    except Exception as error:
        # Coded, never the error's text: a footer's bytes may be in it.
        code = f"column_bytes.{_kind(error)}".replace(" ", "_")
        log.warning("column bytes of %s not measured (%s)", table.qualified_name, code)
        return {}, code
