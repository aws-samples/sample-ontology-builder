"""How the plan binds a table and its columns (plan/resolve_tables.py): which column is a
time, which may hold no value or is a dated partition, the first day a table holds, and
which condition values a column's type admits. Synthetic."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.query.plan.errors import ResolveError
from core.query.plan.resolve_tables import (
    _is_time,
    _nullable,
    _typed_check,
    bound_column,
    bound_table,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, table


def test_a_column_typed_as_a_date_or_a_timestamp_is_a_time_whatever_its_role_or_case():
    assert _is_time(column("d", "DATE", "other"))
    assert _is_time(column("t", "Timestamp(3)", "other"))
    assert _is_time(column("s", "string", "time"))
    assert not _is_time(column("s", "string", "code"))


def test_a_dated_partition_or_a_verified_key_holds_a_value_and_a_partition_key_is_one():
    days = table(
        "dw.events",
        [
            column("base_dt", "string", "time"),
            column("part", "string", "code", partition_key=True),
            column("user_id", "string", "identifier"),
            column("note", "string", "other"),
        ],
        temporal_partition_keys=["base_dt"],
        key_columns=["user_id"],
        key_verified=True,
    )
    assert not _nullable(days, days.columns[0])  # named a dated partition key only
    assert not _nullable(days, days.columns[1])  # a partition key not dated
    assert not _nullable(days, days.columns[2])
    assert _nullable(days, days.columns[3])
    assert bound_column(days, "base_dt").partition_key
    assert bound_column(days, "part").partition_key
    assert not bound_column(days, "note").partition_key


def test_a_bound_table_knows_its_first_dated_partition_s_day():
    dated = table(
        "dw.events",
        [column("base_dt", "string", "time", partition_key=True)],
        temporal_partition_keys=["base_dt"],
        earliest_partition={"base_dt": "20260701"},
    )
    assert bound_table(dated).earliest == date(2026, 7, 1)


@pytest.mark.parametrize(
    ("kind", "admitted", "refused"),
    [
        ("BOOLEAN", ["true", "FALSE", "false"], "yes"),
        ("DATE", ["2026-07-01"], "2026-13-01"),
        ("Timestamp(3)", ["2026-07-01 09:00:00"], "nope"),
        ("bigint", ["12"], "twelve"),
    ],
)
def test_a_condition_value_is_checked_against_its_column_s_type(kind, admitted, refused):
    bound = bound_column(table("dw.t", [column("c", kind, "other")]), "c")
    for value in admitted:
        _typed_check(bound, value)
    with pytest.raises(ResolveError) as error:
        _typed_check(bound, refused)
    assert error.value.code == "filter.value_type"
    if kind == "BOOLEAN":  # the value itself is the cause: none other says it
        assert str(error.value.__cause__) == refused
