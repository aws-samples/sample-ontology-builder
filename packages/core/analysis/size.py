"""How many bytes one partition of a table holds, read from metadata: no data is scanned.

The scan estimate (query/scan_estimate) multiplies the partitions a question's SQL reads
by it, when the columns read were not measured (column_bytes). A partition is one value
of the first dated key (a day, with every hour or group under it); a table with no dated
partition is read whole, so its one partition is the whole table. Each part's size is what
the catalog already holds (its totalSize), else the objects under its location listed from
S3, less those the engine does not read. A dated table's is the largest of its newest
RECENT_PARTITIONS partitions, the window its partition lags are measured over: an upper
bound a growing table's newest day does not pass, as the mean did (a read scanned 1.044
times its bound on a warehouse, 2026-10-04), and the semantics budget and the in-flight
cap lean on.

Any failure (a location the role may not list, a part with no location, no partitions)
leaves the table unsized: the estimate reads it without a size and refuses nothing on it.
"""

import logging
from typing import TYPE_CHECKING

from core.sources.catalog import Table

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,


if TYPE_CHECKING:
    pass

log = logging.getLogger(__name__)


class Unsized(Exception):
    """The catalog does not say where a part's files are."""


def held(parameters: dict[str, str]) -> int | None:
    """The bytes the catalog holds for a table or a partition (Hive's totalSize). -1 or 0
    is what a catalog writes when it did not count (Athena's CTAS writes -1): not held."""
    value = parameters.get("totalSize", "")
    return int(value) if value.isdigit() and int(value) > 0 else None


# A columnar table's columns are measured on its newest SAMPLED partitions, each from the
# footers of at most FILES of its files (the largest): each column's share of the chunk
# bytes read, times the table's partition_bytes.
SAMPLED = 3
FILES = 4
# A footer past this is not read (a file of very many row groups or columns): the table is
# left unmeasured, said, rather than its footer held whole.
FOOTER_MAX = 16 * 1024 * 1024
# An ORC file's columns are measured on the footers of at most STRIPES of its stripes (the
# largest), one ranged read each, after one of its tail (ORC_TAIL, which holds most files'
# footers whole).
STRIPES = 8
ORC_TAIL = 16 * 1024


def by_column(found: dict[str, int], table: Table) -> dict[str, int]:
    """An ORC file's fields as the table's columns: by name where each is one of them, else
    by position, as Athena reads ORC by default (a file Hive wrote names them _col0, ...)."""
    names = [c.name.lower() for c in table.columns]
    if {f.lower() for f in found} <= set(names):
        return found
    return {names[i] if i < len(names) else f: n for i, (f, n) in enumerate(found.items())}


def file_layout(storage_format: str | None, groups: list[int]) -> str | None:
    """How a columnar table's files are laid out, as the engine's reads depend on it: its
    format and the power of two its median stripe (ORC) or row group (Parquet) is under.
    A ratio of what a read scanned to its estimate holds for one layout (Trino reads an
    ORC stripe under 8 MiB whole); a table laid out again starts its samples anew."""
    if not groups or storage_format not in ("parquet", "orc"):
        return None
    median = sorted(groups)[len(groups) // 2]
    return f"{storage_format}:2^{max(median, 1).bit_length()}"


def apportioned(chunks: dict[str, int], whole: int) -> dict[str, int]:
    """`whole` split by each column's share of `chunks`, in whole bytes summing to it: each
    its share rounded down, the bytes left to the largest remainders."""
    total = sum(chunks.values())
    exact = {c: whole * n / total for c, n in sorted(chunks.items())}
    split = {c: int(v) for c, v in exact.items()}
    for c in sorted(exact, key=lambda c: split[c] - exact[c])[: whole - sum(split.values())]:
        split[c] += 1
    return split
