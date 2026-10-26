"""A family that is one table cut by time (a payment table a month), confirmed by the
analysis from what it measures, its metrics made once, and read across its members for a
period a question says. A family of populations (a region each) is never. Synthetic
tables only."""

import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import linkbench
from test_query_semantics import column, snapshot, table

from core.knowledge.labels import table_families
from core.knowledge.model import FamilyPartition, MetricKnowledge
from core.knowledge.time_partitions import (
    BY_ANALYSIS,
    _periods,
    confirm_time_partitions,
    one_metric_per_family,
    time_partitioned,
)

MONTHS = ["2023_01", "2023_02", "2023_03", "2024_01"]


def payment(mark: str, label: str = ""):
    return table(
        f"tpch.payment_p{mark}",
        [
            column("payment_id", "bigint", "identifier"),
            column("customer_id", "bigint", "identifier"),
            column("amount", "double", "measure"),
            column("payment_date", "timestamp", "time"),
            column("method", "string", "code"),
        ],
        label=label or f"{mark[:4]}년 {int(mark[-2:])}월 결제",
        key_columns=["payment_id"],
        key_verified=True,
        rows=100,
        partition_bytes=10_000,
    )


def warehouse(*, outside: bool = False, overlapping: bool = False):
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    for n, mark in enumerate(MONTHS):
        month = int(mark[-2:])
        start = 0 if overlapping else n * 100
        year = int(mark[:4])
        day = "DATE '2023-05-01'" if outside and n == 1 else f"DATE '{year}-{month:02}-01'"
        db.execute(
            f"CREATE TABLE tpch.payment_p{mark} AS SELECT CAST({start} + i AS BIGINT) AS "
            "payment_id, CAST(i % 40 AS BIGINT) AS customer_id, CAST(i AS DOUBLE) AS amount, "
            f"CAST({day} + CAST(i % 27 AS INTEGER) AS TIMESTAMP) AS payment_date, "
            "'card' AS method FROM range(100) t(i)"
        )
    return db


def knowledge():
    return snapshot([payment(m) for m in MONTHS])


def within(db):
    return lambda cap: linkbench.querier(db)


def test_period_marks_are_read_from_names_alike_but_for_them():
    periods = _periods([payment(m) for m in MONTHS])
    assert periods is not None and len(periods) == 4
    # A region each is no period; nor months beside a year.
    regions = [payment("2023_01").model_copy(update={"name": f"devices_{r}"}) for r in ("eu", "us")]
    assert _periods(regions) is None
    assert _periods([payment("2023_01"), payment("2024")]) is None


def test_a_table_cut_by_month_is_confirmed_by_the_analysis():
    confirmed, reads = confirm_time_partitions(knowledge(), within(warehouse()), 10**9, "r1")
    assert [r.outcome for r in reads] == ["confirmed"] and reads[0].column == "payment_date"
    [family] = confirmed.partitioned_families
    assert family.run == f"{BY_ANALYSIS}r1" and len(family.members) == 4
    assert time_partitioned(confirmed) == frozenset(family.members)


@pytest.mark.parametrize(
    ("outside", "overlapping", "outcome"),
    [(True, False, "time.outside_period"), (False, True, "time.overlapping")],
    ids=["a row outside its month", "keys shared"],
)
def test_a_member_outside_its_period_or_sharing_keys_is_not_confirmed(
    outside, overlapping, outcome
):
    db = warehouse(outside=outside, overlapping=overlapping)
    confirmed, reads = confirm_time_partitions(knowledge(), within(db), 10**9, "r1")
    assert [r.outcome for r in reads] == [outcome] and not confirmed.partitioned_families


def metric(table_id: str, name: str, **extra) -> MetricKnowledge:
    return MetricKnowledge(
        id=f"{table_id}.{name}",
        name=name,
        label=name,
        table=table_id,
        aggregation=extra.pop("aggregation", "sum"),
        target_column=extra.pop("target_column", "amount"),
        time_column="payment_date",
        **extra,
    )


def test_a_confirmed_familys_metrics_are_made_once():
    known = knowledge()
    ids = [t.id for t in known.tables]
    metrics = []
    for table_id in ids:
        metrics += [
            metric(table_id, "amount"),
            metric(table_id, "payers", aggregation="count_distinct", target_column="customer_id"),
            metric(table_id, "per_payer", divide_by=f"{table_id}.payers"),
        ]
    family = FamilyPartition(members=ids, key="payment_id", shared=0, run=f"{BY_ANALYSIS}r")
    one = one_metric_per_family(
        known.model_copy(update={"metrics": metrics, "partitioned_families": [family]})
    )
    assert sorted(m.id for m in one.metrics) == sorted(
        f"{ids[0]}.{n}" for n in ("amount", "payers", "per_payer")
    )
    # A person's family keeps its members' metrics; so does one a person names.
    theirs = family.model_copy(update={"run": "person"})
    kept = one_metric_per_family(
        known.model_copy(update={"metrics": metrics, "partitioned_families": [theirs]})
    )
    assert len(kept.metrics) == len(metrics)
    named = one_metric_per_family(
        known.model_copy(update={"metrics": metrics, "partitioned_families": [family]}),
        keep=frozenset({f"{ids[2]}.amount"}),
    )
    assert f"{ids[2]}.amount" in {m.id for m in named.metrics}


def test_a_period_the_question_says_reads_the_family_combined():
    from core.query.alike_tables import family_choice
    from core.query.spec import Measure, QuerySpec

    known = knowledge()
    ids = sorted(t.id for t in known.tables)
    family = FamilyPartition(
        members=[t.id for t in table_families(known.tables)[0]],
        key="payment_id",
        held=dict.fromkeys(ids, 100),
        shared=0,
        run=f"{BY_ANALYSIS}r",
    )
    known = known.model_copy(update={"partitioned_families": [family]})
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=ids[0], aggregation="sum", column="amount", label="결제 금액")],
    )
    # "2023년" is in every member's label; the question's period picks rows, not members.
    moved, asked = family_choice(known, spec, "2023년 결제 금액은?")
    assert asked is None and moved.combined == [ids[0]]


def test_metrics_a_persons_edit_names_are_kept():
    from core.knowledge.time_partitions import named_metrics

    known = knowledge()
    ids = [t.id for t in known.tables]
    metrics = [metric(table_id, "amount") for table_id in ids]
    edits = [{"changes": [{"kind": "metric.update", "id": f"{ids[1]}.amount"}]}]
    named = named_metrics(known.model_copy(update={"metrics": metrics, "edits": edits}))
    assert named == frozenset({f"{ids[1]}.amount"})
