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


def test_a_period_reads_only_the_members_whose_ranges_overlap_it():
    from datetime import date

    from core.query.plan import compile_plan
    from core.query.spec import ColumnRef, Measure, Period, QuerySpec

    confirmed, _ = confirm_time_partitions(knowledge(), within(warehouse()), 10**9, "r1")
    [family] = confirmed.partitioned_families
    assert family.ranged_by == "payment_date" and len(family.ranges) == 4
    lead = sorted(family.members)[0]

    def reads(period=None, snap=confirmed):
        spec = QuerySpec(
            answerable=True,
            measures=[Measure(table=lead, aggregation="sum", column="amount", label="금액")],
            period=period,
            combined=[lead],
        )
        sql = compile_plan(snap, spec, today_is=date(2026, 10, 26)).sql
        return sorted(m for m in MONTHS if f'"payment_p{m}"' in sql)

    def months(start, end, quote):
        column = ColumnRef(table=lead, column="payment_date")
        return Period(start=start, end=end, column=column, quote=quote)

    # February to March 2023: the two members holding it, not the January lead.
    assert reads(months(date(2023, 2, 1), date(2023, 3, 31), "2023년 2월~3월")) == [
        "2023_02",
        "2023_03",
    ]
    # No period: every member.
    assert reads() == MONTHS
    # A member of no known range is read whatever the period.
    unknown = confirmed.model_copy(
        update={
            "partitioned_families": [
                family.model_copy(
                    update={"ranges": {k: v for k, v in family.ranges.items() if "2024" not in k}}
                )
            ]
        }
    )
    got = reads(months(date(2023, 2, 1), date(2023, 2, 28), "2023년 2월"), unknown)
    assert got == ["2023_02", "2024_01"]


RANGES = {
    "2023_01": ["2023-01-01", "2023-01-31"],
    "2023_02": ["2023-02-01", "2023-02-28"],
    "2023_03": ["2023-03-01", "2023-03-31"],
    "2024_01": ["2024-01-01", "2024-01-31"],
}


def ranged(**family_fields):
    known = knowledge()
    ids = {t.name.removeprefix("payment_p"): t.id for t in known.tables}
    family = FamilyPartition(
        members=sorted(ids.values()),
        key="payment_id",
        held=dict.fromkeys(ids.values(), 100),
        shared=0,
        run=f"{BY_ANALYSIS}r",
        ranges={ids[m]: r for m, r in RANGES.items()},
        ranged_by="payment_date",
    ).model_copy(update=family_fields)
    lead = sorted(ids.values())[0]
    metrics = [
        metric(lead, "amount"),
        metric(lead, "undated").model_copy(update={"time_column": None}),
        metric(lead, "by_other").model_copy(update={"time_column": "settled_at"}),
    ]
    return known.model_copy(update={"partitioned_families": [family], "metrics": metrics}), lead


def compiled(snap, lead, start=None, end=None, **fields):
    from datetime import date

    from core.query.plan import compile_plan
    from core.query.spec import ColumnRef, Measure, Period, QuerySpec

    period = None
    if start is not None:
        period = Period(
            start=start,
            end=end,
            column=ColumnRef(table=lead, column="payment_date"),
            quote=f"{start.year}년",
        )
    measures = fields.pop(
        "measures", [Measure(table=lead, aggregation="sum", column="amount", label="금액")]
    )
    spec = QuerySpec(answerable=True, measures=measures, period=period, combined=[lead], **fields)
    return compile_plan(snap, spec, today_is=date(2026, 10, 26))


def read_months(sql):
    return sorted(m for m in MONTHS if f'"payment_p{m}"' in sql)


def test_a_period_touching_a_members_first_or_last_day_reads_it():
    from datetime import date

    snap, lead = ranged()
    # Ending on February's first day, starting on January's last: both read.
    got = compiled(snap, lead, date(2023, 1, 31), date(2023, 2, 1))
    assert read_months(got.sql) == ["2023_01", "2023_02"]
    # A period of no member's: the first member alone, its rows held to it.
    got = compiled(snap, lead, date(2025, 5, 1), date(2025, 5, 31))
    assert read_months(got.sql) == ["2023_01"]


def test_the_note_names_the_members_read():
    from datetime import date

    snap, lead = ranged()
    got = compiled(snap, lead, date(2023, 2, 1), date(2023, 3, 31))
    [said] = [n for n in got.notes if n.code == "table.combined"]
    assert said.params["n"] == 2


def test_no_pruning_without_a_recorded_column_or_on_another_time_column():
    from datetime import date

    from core.query.spec import Measure

    snap, lead = ranged(ranged_by="")
    got = compiled(snap, lead, date(2023, 2, 1), date(2023, 2, 28))
    assert read_months(got.sql) == MONTHS
    snap, lead = ranged()
    # A metric on its own time column: the members its period overlaps.
    on_metric = [Measure(metric=f"{lead}.amount", label="금액")]
    got = compiled(snap, lead, date(2023, 2, 1), date(2023, 2, 28), measures=on_metric)
    assert read_months(got.sql) == ["2023_02"]


def test_a_period_on_the_date_of_the_row_each_belongs_to_leaves_no_member_out():
    """Definition table period.parent: the payments of the customers first paid for in February,
    whatever month each was made in. The customers' date has the name the months are cut by, and
    bounds no payment table."""
    from datetime import date

    from test_query_semantics import join

    from core.query.plan import compile_plan
    from core.query.spec import ColumnRef, Measure, Period, QuerySpec

    snap, lead = ranged()
    customers = table(
        "tpch.customers",
        [column("customer_id", "bigint", "identifier"), column("payment_date", "date", "time")],
        role="dimension",
        key_columns=["customer_id"],
        key_verified=True,
        label="고객",
    )
    ties = [join(t.id, customers.id, ("customer_id", "customer_id")) for t in snap.tables]
    known = snap.model_copy(update={"tables": [*snap.tables, customers], "joins": ties})
    period = Period(
        start=date(2023, 2, 1),
        end=date(2023, 2, 28),
        column=ColumnRef(table=customers.id, column="payment_date"),
        quote="2023년 2월",
    )
    amount = Measure(table=lead, aggregation="sum", column="amount", label="금액")
    spec = QuerySpec(answerable=True, measures=[amount], period=period, combined=[lead])
    assert read_months(compile_plan(known, spec, today_is=date(2026, 10, 26)).sql) == MONTHS


def test_a_confirmed_familys_members_move_with_their_tables_ids():
    # The analysis confirms on its tables' physical names; the registry then gives every
    # table its id (identifier_source.registered_source): the family must move with them,
    # or no family of the snapshot is the one confirmed (Pagila).
    from core.knowledge.identifier_references import remap_references
    from core.knowledge.partitions import confirmed as still

    snap, _ = ranged()
    ids = sorted(t.id for t in snap.tables)
    moved_ids = {old: f"table_{n:032x}" for n, old in enumerate(ids)}
    moved = remap_references(snap, moved_ids)
    [family] = moved.partitioned_families
    assert sorted(family.members) == sorted(moved_ids.values())
    assert set(family.ranges) == set(moved_ids.values()) == set(family.held)
    assert set(still(moved)) == set(moved_ids.values())
