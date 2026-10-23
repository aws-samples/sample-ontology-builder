"""A table's role is the interpret model's reading; over a re-analysis of an unchanged
table the published one is kept, and it is read again where the table changed.
Synthetic tables only."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table

from core.knowledge.merge import replace_source

DEVICES = "d.devices"


def devices(role, *, rows=1000, extra=False, dated=False, character=None):
    columns = [
        column("id", "string", "identifier"),
        column("model", "string", "dimension"),
        column("updated", "timestamp", "time"),
    ]
    if extra:
        columns.append(column("battery", "bigint", "measure"))
    return table(
        DEVICES,
        columns,
        role=role,
        rows=rows,
        temporal_partition_keys=["day"] if dated else [],
        time_character=character,
    )


def merged(before, after):
    active = snapshot([before]).model_copy(update={"analysis_runs": ["run-1"]})
    fresh = snapshot([after]).model_copy(update={"analysis_runs": ["run-2"]})
    [kept] = replace_source(active, fresh, "s").tables
    return kept


def test_an_unchanged_table_keeps_its_published_role_and_time_character():
    kept = merged(
        devices("dimension", character="current_state"),
        devices("snapshot", rows=1200, character="periodic"),
    )
    assert (kept.role, kept.time_character) == ("dimension", "current_state")


@pytest.mark.parametrize(
    "after",
    [
        devices("snapshot", extra=True),
        devices("snapshot", dated=True),
        devices("snapshot", rows=3500),
    ],
    ids=["a column added", "dated partitions", "rows several times as many"],
)
def test_a_changed_table_is_read_again(after):
    assert merged(devices("dimension"), after).role == "snapshot"
