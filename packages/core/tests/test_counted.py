"""What a count counts (knowledge/counted.py): the column and where it stands in the
table's measured key, the dated partition left out."""

import pytest

from knoria_core.knowledge.counted import Counted, counted_entity
from knoria_core.knowledge.model import ColumnKnowledge, MetricKnowledge, TableKnowledge


def table(key, verified=True, dated=("base_dt",)):
    columns = ["base_dt", "game", "kind", "value", "txn_id", "line_id", "amount"]
    return TableKnowledge(
        id="dw.t", source_id="s", database="dw", name="t", role="snapshot",
        columns=[ColumnKnowledge(name=c, type="string") for c in columns],
        key_columns=list(key), key_verified=verified, temporal_partition_keys=list(dated),
    )  # fmt: skip


def metric(aggregation, column=None):
    return MetricKnowledge(
        id="dw.t.m", name="m", label="m", table="dw.t", aggregation=aggregation,
        target_column=column, time_column=None,
    )  # fmt: skip


@pytest.mark.parametrize(
    "key, aggregation, column, counted",
    [
        # One row per value a day: the value is the whole key.
        (
            ("base_dt", "value"), "count_distinct", "value",
            Counted("value", "whole_key", ("value",)),
        ),
        # A user master of one row per game and key value: the value is one part of it.
        (
            ("base_dt", "game", "value"), "count_distinct", "value",
            Counted("value", "key_part", ("game", "value")),
        ),
        # A payment of one row per detail line: its rows are lines, its id a part.
        (("txn_id", "line_id"), "count", None, Counted(None, "rows", ("txn_id", "line_id"))),
        (
            ("txn_id", "line_id"), "count_distinct", "txn_id",
            Counted("txn_id", "key_part", ("txn_id", "line_id")),
        ),
        (
            ("txn_id", "line_id"), "count_distinct", "kind",
            Counted("kind", "not_key", ("txn_id", "line_id")),
        ),
        (("txn_id", "line_id"), "sum", "amount", Counted(None, "rows", ("txn_id", "line_id"))),
    ],
)  # fmt: skip
def test_a_count_is_of_the_whole_key_one_part_of_it_another_column_or_the_rows(
    key, aggregation, column, counted
):
    assert counted_entity(table(key), metric(aggregation, column)) == counted


def test_a_table_of_no_verified_key_says_nothing_of_what_it_counts():
    unverified = table(("txn_id",), verified=False)
    assert counted_entity(unverified, metric("count_distinct", "txn_id")) == Counted(
        "txn_id", "no_key", ()
    )
    only_dated = table(("base_dt",))
    assert counted_entity(only_dated, metric("count")) == Counted(None, "no_key", ())
