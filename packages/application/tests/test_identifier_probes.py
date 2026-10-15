import threading
from datetime import UTC, datetime

import pytest

from application.knowledge.identifier_migration import result_fingerprint
from application.knowledge.identifier_probes import probe_plan
from application.knowledge.scan_budget import ScanBudget
from core.analysis.athena import QueryResult
from core.analysis.inventory import PartCount, TableInventory
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.sources.catalog import Catalog, Column, Table


def inputs(*, partitioned=True, size=100):
    now = datetime.now(UTC)
    table = TableKnowledge(
        id="db.events",
        source_id="s",
        database="db",
        name="events",
        columns=[ColumnKnowledge(name="id", type="string")],
    )
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=now,
        analysis_runs=[],
        tables=[table],
        joins=[],
        concepts=[],
        metrics=[],
        code_domains=[],
    )
    catalog = Catalog(
        captured_at=now,
        databases=["db"],
        tables=[
            Table(
                database="db",
                name="events",
                location="s3://bucket/events/",
                storage_format="parquet",
                columns=[Column(name="id", type="string")],
                partition_keys=[Column(name="day", type="string")] if partitioned else [],
            )
        ],
    )
    inventory = TableInventory(
        table="db.events",
        storage_format="parquet",
        location="s3://bucket/events/",
        partition_keys=["day"] if partitioned else [],
        objects=2,
        bytes=size * 2,
        partitions=[
            PartCount(values=["2026-10-14"], objects=1, bytes=size),
            PartCount(values=["2026-10-15"], objects=1, bytes=size),
        ]
        if partitioned
        else [],
    )
    return snapshot, {"s": catalog}, {"s": [inventory]}


def test_latest_partition_probe_cannot_be_redirected_and_reads_only_one_row():
    snapshot, catalogs, inventories = inputs()
    planned = probe_plan(snapshot, catalogs, inventories)
    assert planned.ready and len(planned.cases) == 1
    case = planned.cases[0]
    assert case.comparison == "columns_and_rows"
    assert case.probe.partition == {"day": "2026-10-15"}
    assert case.probe.input_bytes == 100
    _, sql = case.probe.sql(snapshot)
    assert sql == 'SELECT * FROM "db"."events" WHERE "day" = \'2026-10-15\' LIMIT 1'
    redirected = snapshot.model_copy(
        update={"tables": [snapshot.tables[0].model_copy(update={"name": "other"})]}
    )
    with pytest.raises(ValueError, match="moved"):
        case.probe.sql(redirected)


def test_large_unpartitioned_table_is_blocked_before_reading():
    snapshot, catalogs, inventories = inputs(partitioned=False, size=3_000_000_000)
    planned = probe_plan(snapshot, catalogs, inventories)
    assert not planned.ready and not planned.cases
    assert "exceed" in planned.blocked[0]["reason"]


def test_nondated_partition_selects_one_populated_representative_and_records_that_choice():
    snapshot, catalogs, inventories = inputs()
    catalogs["s"].tables[0].partition_keys = [Column(name="category", type="string")]
    table = inventories["s"][0]
    table.partition_keys = ["category"]
    table.partitions = [
        PartCount(values=["empty"], objects=0, bytes=0),
        PartCount(values=["small"], objects=1, bytes=10),
        PartCount(values=["large"], objects=2, bytes=20),
    ]
    [case] = probe_plan(snapshot, catalogs, inventories).cases
    assert case.probe.partition_selection == "representative"
    assert case.probe.partition == {"category": "small"}


def test_integer_partition_aliases_cannot_broaden_one_partition_to_two():
    snapshot, catalogs, inventories = inputs()
    catalogs["s"].tables[0].partition_keys[0].type = "int"
    inventories["s"][0].partitions = [
        PartCount(values=["01"], objects=1, bytes=10),
        PartCount(values=["1"], objects=1, bytes=10),
    ]
    planned = probe_plan(snapshot, catalogs, inventories)
    assert not planned.ready
    assert "more than one" in planned.blocked[0]["reason"]


def test_unread_input_is_not_zero_cost_and_unknown_format_requires_managed_source_evidence():
    snapshot, catalogs, inventories = inputs(partitioned=False)
    table = inventories["s"][0]
    table.unread = ["AccessDenied"]
    assert not probe_plan(snapshot, catalogs, inventories).ready
    table.unread = []
    table.storage_format = ""
    assert not probe_plan(snapshot, catalogs, inventories).ready
    assert probe_plan(snapshot, catalogs, inventories, source_formats={"s": "csv"}).ready


def test_columns_rows_mode_does_not_compare_arbitrary_limit_one_values_but_checks_schema():
    a = QueryResult(["id"], [["one"]], 0, types=("varchar",))
    b = QueryResult(["id"], [["another"]], 0, types=("varchar",))
    assert result_fingerprint(a, "columns_and_rows") == result_fingerprint(b, "columns_and_rows")
    assert result_fingerprint(a) != result_fingerprint(b)
    for changed in (
        QueryResult(["other"], [["one"]], 0, types=("varchar",)),
        QueryResult(["id"], [["one"]], 0, types=("bigint",)),
        QueryResult(["id"], [], 0, types=("varchar",)),
    ):
        assert result_fingerprint(a, "columns_and_rows") != result_fingerprint(
            changed, "columns_and_rows"
        )


def test_parallel_scan_reservations_wait_and_account_actual_bytes():
    budget = ScanBudget(100)
    budget.reserve(80)
    started, admitted = threading.Event(), threading.Event()

    def second():
        started.set()
        budget.reserve(70)
        admitted.set()
        budget.finish(70, 20)

    worker = threading.Thread(target=second)
    worker.start()
    assert started.wait(1)
    assert not admitted.wait(0.02)
    budget.finish(80, 10)
    worker.join(1)
    assert not worker.is_alive() and admitted.is_set()
    assert budget.used == 30 and budget.reserved == 0
    with pytest.raises(ValueError, match="Insufficient"):
        budget.reserve(71)


def test_unknown_or_excess_scan_stops_future_reads():
    for actual in (None, 101, -1):
        budget = ScanBudget(100)
        budget.reserve(100)
        budget.finish(100, actual)
        with pytest.raises(ValueError, match="stopped"):
            budget.reserve(1)


def test_query_allowance_can_exceed_object_size_without_exceeding_total_reservations():
    budget = ScanBudget(100)
    first = budget.reserve_read(20, 60)
    second = budget.reserve_read(20, 60)
    assert (first, second) == (60, 40)
    assert budget.reserved == 100
    admitted = threading.Event()
    started = threading.Event()
    allowances = []

    def third():
        started.set()
        allowance = budget.reserve_read(20, 60)
        allowances.append(allowance)
        admitted.set()
        budget.finish(allowance, 22)

    thread = threading.Thread(target=third)
    thread.start()
    assert started.wait(1) and not admitted.wait(0.02)
    budget.finish(first, 21)
    thread.join(1)
    assert admitted.is_set() and allowances == [39]
    assert not budget.stopped
    budget.finish(second, 21)
    assert budget.used == 64 and budget.reserved == 0
    with pytest.raises(ValueError, match="Insufficient"):
        budget.reserve_read(37, 60)
    with pytest.raises(ValueError, match="ceiling"):
        budget.reserve_read(61, 60)


def test_query_allowances_never_exceed_the_query_ceiling_or_restart_after_unknown_billing():
    budget = ScanBudget(20_000_000_000)
    allowance = budget.reserve_read(3_735_119_492, 5_000_000_000)
    assert allowance == 5_000_000_000
    budget.finish(allowance, None)
    with pytest.raises(ValueError, match="stopped"):
        budget.reserve_read(1, 5_000_000_000)


@pytest.mark.parametrize(
    "earlier,later",
    [
        ("20260901", "2026-10-15"),
        ("2026-09-01", "20261015"),
        ("2026-09", "202610"),
        ("202610150900", "2026-10-15 10:00"),
    ],
)
def test_mixed_date_formats_select_latest_calendar_partition(earlier, later):
    snapshot, catalogs, inventories = inputs()
    inventories["s"][0].partitions = [
        PartCount(values=[later], objects=1, bytes=20),
        PartCount(values=[earlier], objects=1, bytes=10),
    ]
    plan = probe_plan(snapshot, catalogs, inventories)
    assert plan.ready
    assert plan.cases[0].probe.partition == {"day": later}
    assert plan.cases[0].probe.input_bytes == 20


def test_invalid_calendar_date_blocks_instead_of_selecting_arbitrary_input():
    snapshot, catalogs, inventories = inputs()
    inventories["s"][0].partitions[0].values = ["20260230"]
    assert not probe_plan(snapshot, catalogs, inventories).ready
