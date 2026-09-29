"""The rule for a question with no period lives in knowledge/sql.py partition_pin (the
decision of 2026-09-29). Until the compiler calls it, its own copy (compiler/single.py)
is held to it: for each kind of table, both read the same partitions and say the same."""

import pytest
from test_query_semantics import column, snapshot, table

from knoria_core.knowledge.model import MetricKnowledge
from knoria_core.knowledge.sql import partition_pin
from knoria_core.query.compiler import compile_spec
from knoria_core.query.spec import Dimension, Measure, QuerySpec

NEWEST = "2026-07-29"


def dated(role: str, latest: dict[str, str]):
    return table(
        "dw.t",
        [
            column("base_dt", "string", "time", partition_key=True),
            column("id", "string", "identifier"),
            column("amt", "double", "measure"),
        ],
        role=role,
        temporal_partition_keys=["base_dt"],
        latest_partition=latest,
        grain_columns=["id"],
        key_columns=["base_dt", "id"],
        key_verified=True,
    )


AMOUNT = MetricKnowledge(
    id="dw.t.amt",
    name="amt",
    label="m",
    table="dw.t",
    aggregation="sum",
    target_column="amt",
    time_column="base_dt",
)


@pytest.mark.parametrize(
    ("role", "latest", "grain"),
    [
        ("snapshot", {"base_dt": NEWEST}, False),
        ("snapshot", {"base_dt": NEWEST}, True),
        ("event", {"base_dt": NEWEST}, False),
        ("event", {"base_dt": NEWEST}, True),
        ("event", {}, False),  # its newest not measured
    ],
)
def test_the_compiler_reads_a_question_with_no_period_as_partition_pin_says(role, latest, grain):
    known = snapshot([dated(role, latest)], [], [AMOUNT])
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric=AMOUNT.id, label="m")],
        dimensions=[Dimension(table="dw.t", column="base_dt", label="일", time_grain="day")]
        if grain
        else [],
    )
    compiled = compile_spec(known, spec)
    said = {n.code for n in compiled.notes} & {"period.whole", "period.latest"}
    pinned = f"\"base_dt\" = '{NEWEST}'" in compiled.sql
    read = partition_pin(known.table("dw.t"), "base_dt", [], None, grain)
    assert said == ({read.note} if read.note else set())
    assert pinned == (read.start is not None)
