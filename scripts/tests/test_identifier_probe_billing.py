"""Exercise live adapter boundaries without AWS: Athena -> worker -> probe -> budget."""

import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from adapters.execution import lambdas
from adapters.warehouse import analysis as warehouse_analysis
from application.knowledge import identifier_migration as migration_module
from application.knowledge.identifier_inventory import IdentifierInventory
from application.knowledge.knowledge_store import load_snapshot
from application.knowledge.scan_budget import ScanBudget
from application.projects.source_store import CsvConfig
from application.tests.test_identifier_migrations import migration as _migration
from application.tests.test_identifier_migrations import table_probe_case
from knoria_worker import analysis_worker

migration = _migration
sys.path.insert(0, str(Path(__file__).parents[1]))
try:
    import identifier_probe_ops as ops
    import knoria_ops
    from identifier_budget import verification_budget
finally:
    sys.path.pop(0)


class Athena:
    def __init__(self):
        self.statistics = {}
        self.state = "SUCCEEDED"
        self.calls = []
        self.waiting = None
        self.wire_flag = "keep"

    def client(self, _):
        return self

    def start_query_execution(self, **kwargs):
        self.calls.append(kwargs)
        return {"QueryExecutionId": f"query-{len(self.calls)}"}

    def get_query_execution(self, **_):
        if self.waiting is not None:
            assert self.waiting.wait(5), "The competing read never reached reservation"
        return {
            "QueryExecution": {
                "Status": {"State": self.state, "StateChangeReason": "query failed"},
                "Statistics": self.statistics,
            }
        }

    def get_paginator(self, operation):
        assert operation == "get_query_results"
        return SimpleNamespace(
            paginate=lambda **_: [
                {
                    "ResultSet": {
                        "ResultSetMetadata": {"ColumnInfo": [{"Name": "id", "Type": "varchar"}]},
                        "Rows": [
                            {"Data": [{"VarCharValue": "id"}]},
                            {"Data": [{"VarCharValue": "001"}]},
                        ],
                    }
                }
            ]
        )


@pytest.fixture
def wired(migration, monkeypatch):
    athena = Athena()
    settings = SimpleNamespace(csv_workgroup="test", csv_query_output="s3://results/")
    source = SimpleNamespace(
        id="s", project_id="p", config=CsvConfig(glue_database="db", tables=[])
    )
    sources = SimpleNamespace(list=lambda _: [source], get=lambda *_: source)
    snapshot = load_snapshot(migration.artifacts, migration.knowledge.active("p"))
    monkeypatch.setattr(
        analysis_worker,
        "_questions",
        lambda: SimpleNamespace(
            sources=sources,
            snapshot=lambda _: snapshot,
        ),
    )
    monkeypatch.setattr(analysis_worker, "get_settings", lambda: settings)
    monkeypatch.setattr(warehouse_analysis, "get_settings", lambda: settings)
    monkeypatch.setattr(warehouse_analysis, "session_for", lambda *_: athena)
    monkeypatch.setattr(knoria_ops, "deployed_function", lambda _: "worker")

    def dispatch(_, event, **kwargs):
        assert event["action"] == "source_query"
        assert event["expected_catalog"] == "AwsDataCatalog"
        result = analysis_worker._source_query(event)
        if athena.wire_flag == "omit":
            result.pop("billing_known", None)
        elif athena.wire_flag == "unknown":
            result["billing_known"] = False
        return result

    monkeypatch.setattr(lambdas, "call", dispatch)
    adapter = SimpleNamespace(
        inventory=IdentifierInventory(None, None, None, None, None, None, sources)
    )
    return athena, adapter


@pytest.mark.parametrize(
    "statistics,flag,known,spent",
    [
        ({}, "keep", False, 0),
        ({"DataScannedInBytes": 0}, "keep", True, 0),
        ({"DataScannedInBytes": 30}, "keep", True, 90),
        ({"DataScannedInBytes": 30}, "omit", False, 30),
    ],
)
def test_success_is_not_a_billing_receipt_when_statistics_are_missing(
    migration, wired, tmp_path, statistics, flag, known, spent
):
    athena, adapter = wired
    athena.statistics, athena.wire_flag = statistics, flag
    manifest, _ = migration.prepare("p", "owner")
    path = tmp_path / "budget.json"
    with verification_budget(path, 100) as ledger:
        execute = ops.probe_executor(None, adapter, "p", accounting=ledger)
        report = migration.verify(
            "p",
            manifest.id,
            [table_probe_case()],
            "owner",
            execute,
            max_scan_bytes=ledger.remaining,
        )
        ledger.settle(report)
    assert report.passed is known
    assert len(athena.calls) == (3 if known else 1)
    assert all(
        call["QueryExecutionContext"]["Catalog"] == "AwsDataCatalog" for call in athena.calls
    )
    state = json.loads(path.read_text())
    assert state["pending"] is (not known) and state["used_bytes"] == spent
    if known:
        with verification_budget(path, 100) as ledger:
            assert ledger.remaining == 100 - spent
    else:
        with pytest.raises(ValueError, match="reconciliation"), verification_budget(path, 100):
            pytest.fail("Unknown billing was reusable")


@pytest.mark.parametrize("scanned", [0, 30])
@pytest.mark.parametrize("flag", ["omit", "unknown"])
@pytest.mark.parametrize("state", ["FAILED", "SUCCEEDED"])
def test_unknown_billing_stops_waiters_before_releasing_the_reservation(
    migration, wired, tmp_path, monkeypatch, scanned, flag, state
):
    athena, adapter = wired
    waiting, waiter_finished = threading.Event(), threading.Event()
    athena.state, athena.statistics = state, {"DataScannedInBytes": scanned}
    athena.waiting, athena.wire_flag = waiting, flag

    class InterleavedBudget(ScanBudget):
        def reserve_read(self, *args):
            with self._changed:
                competing = self.reserved > 0
                if competing:
                    waiting.set()
            try:
                return super().reserve_read(*args)
            finally:
                if competing:
                    waiter_finished.set()

        def finish(self, *args, **kwargs):
            super().finish(*args, **kwargs)
            # Hold the failing case here so its outer stop() cannot hide a race:
            # the waiting case must already have been refused by finish() itself.
            assert waiter_finished.wait(5), "The competing reservation did not finish"

    monkeypatch.setattr(migration_module, "ScanBudget", InterleavedBudget)
    manifest, _ = migration.prepare("p", "owner")
    cases = [table_probe_case().model_copy(update={"id": f"case-{i}"}) for i in range(2)]
    path = tmp_path / "budget.json"
    with verification_budget(path, 100) as ledger:
        execute = ops.probe_executor(None, adapter, "p", accounting=ledger)
        report = migration.verify(
            "p",
            manifest.id,
            cases,
            "owner",
            execute,
            max_scan_bytes=ledger.remaining,
            workers=2,
        )
        ledger.settle(report)
    assert len(athena.calls) == 1
    assert not report.passed and all(result.outcome == "error" for result in report.results)
    assert sum(result.scanned_bytes for result in report.results) == scanned
    state = json.loads(path.read_text())
    assert state["pending"] and state["used_bytes"] == scanned


def test_known_existing_failure_remains_fully_billed_through_worker_and_ledger(
    migration, wired, tmp_path, monkeypatch
):
    athena, adapter = wired
    message = (
        "HIVE_BAD_DATA: Malformed ORC file. Cannot read SQL type 'varchar' "
        "from ORC stream '.id' of type LONG with attributes {} [s3://bucket/part/file]"
    )
    monkeypatch.setattr(
        athena,
        "get_query_execution",
        lambda **_: {
            "QueryExecution": {
                "Status": {"State": "FAILED", "StateChangeReason": message},
                "Statistics": {"DataScannedInBytes": 3},
            }
        },
    )
    manifest, _ = migration.prepare("p", "owner")
    path = tmp_path / "budget.json"
    with verification_budget(path, 100) as ledger:
        report = migration.verify(
            "p",
            manifest.id,
            [table_probe_case()],
            "owner",
            ops.probe_executor(None, adapter, "p", accounting=ledger),
            max_scan_bytes=ledger.remaining,
        )
        ledger.settle(report)
    state = json.loads(path.read_text())
    assert report.passed and report.results[0].outcome == "preserved_failure"
    assert len(athena.calls) == 3 and report.results[0].scanned_bytes == 9
    assert state["used_bytes"] == 9 and not state["pending"]
