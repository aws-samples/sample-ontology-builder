"""What a count counts: the column a metric counts and where it stands in its table's key.

Two figures named alike may count other things: a payment's rows (one per detail line)
against its payments, a user master's key values (one per game and kind of key) against
its users. What tells them apart is measured, not named: the table's key as an analysis
verified it (key_columns, key_verified) and the column the metric counts. A path that
reads a count (a check on what a writer counted, a catalog) reads it here, once.
"""

from dataclasses import dataclass
from typing import Literal

from core.knowledge.model import MetricComputation, MetricKnowledge, TableKnowledge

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


def one_per_row(table: TableKnowledge) -> frozenset[str]:
    """The columns counted, over every row of the table, to hold one value a row (2026-10-23
    review O, No 3): its verified key of one column and the single columns counted unique
    (unique_sets), each by count(*) = count(DISTINCT column), a NULL failing it. Never one
    seen once a row in a sample (review D1: a row out of the sample without it read 30 as
    20). None on a table read by its newest partition: counted there, a row is an entity's
    day, and a count over days is not one of rows."""
    if table.temporal_partition_keys or table.latest_partition:
        return frozenset()
    key = table.key_columns if table.key_verified else []
    single = [u[0] for u in table.unique_sets if len(u) == 1]
    # A column the newest analysis counted repeating is none, whatever was held of it.
    repeating = {u[0] for u in table.counted_not_unique if len(u) == 1}
    return frozenset([*(key if len(key) == 1 else []), *single]) - repeating


def counts_rows(table: TableKnowledge, metric: MetricKnowledge | MetricComputation) -> bool:
    """Whether `metric` counts `table`'s rows: count(*), or the values (distinct or not) of a
    column holding one a row (one_per_row). Two such counts under the same conditions and
    time column are one figure, whichever key they name: count_distinct(key) is count(*)
    is count_distinct(any unique id)."""
    if metric.aggregation not in ("count", "count_distinct"):
        return False
    if table.temporal_partition_keys or table.latest_partition:
        return False
    if metric.target_column is None:
        return metric.aggregation == "count"
    return metric.target_column in one_per_row(table)
