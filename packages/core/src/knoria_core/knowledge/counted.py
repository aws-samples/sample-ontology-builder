"""What a count counts: the column a metric counts and where it stands in its table's key.

Two figures named alike may count other things: a payment's rows (one per detail line)
against its payments, a user master's key values (one per game and kind of key) against
its users. What tells them apart is measured, not named: the table's key as an analysis
verified it (key_columns, key_verified) and the column the metric counts. A path that
reads a count (a check on what a writer counted, a catalog) reads it here, once.
"""

from dataclasses import dataclass
from typing import Literal

from knoria_core.knowledge.model import MetricKnowledge, TableKnowledge

Standing = Literal["whole_key", "key_part", "not_key", "rows", "no_key"]


@dataclass(frozen=True)
class Counted:
    """`column`: the one counted (None: rows). `standing`: the whole key, one part of a
    composite key (its siblings the rest of `key`), a column outside the key, the rows (a
    row is what `key` identifies), or nothing to say (no key verified). `key`: the
    table's key as measured, its dated partition keys left out."""

    column: str | None
    standing: Standing
    key: tuple[str, ...]


def counted_entity(table: TableKnowledge, metric: MetricKnowledge) -> Counted:
    """What `metric`, a figure of `table`, counts."""
    key = tuple(k for k in table.key_columns if k not in table.temporal_partition_keys)
    if not table.key_verified or not key:
        column = metric.target_column if metric.aggregation == "count_distinct" else None
        return Counted(column, "no_key", ())
    if metric.aggregation != "count_distinct" or metric.target_column is None:
        return Counted(None, "rows", key)
    column = metric.target_column
    if key == (column,):
        return Counted(column, "whole_key", key)
    return Counted(column, "key_part" if column in key else "not_key", key)
