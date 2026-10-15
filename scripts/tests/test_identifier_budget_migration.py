"""Accounting through the real migration service, including refusal before execution."""

import json
import sys
from pathlib import Path

import pytest

from application.tests.test_identifier_migrations import migration as _migration
from application.tests.test_identifier_migrations import table_probe_case
from core.analysis.athena import QueryResult

migration = _migration

sys.path.insert(0, str(Path(__file__).parents[1]))
try:
    from identifier_budget import verification_budget
finally:
    sys.path.pop(0)


def test_invalid_worker_count_does_not_leave_pending_budget(migration, tmp_path):
    manifest, _ = migration.prepare("p", "owner")
    path = tmp_path / "budget.json"
    with pytest.raises(ValueError, match="workers"), verification_budget(path, 100) as ledger:
        migration.verify(
            "p",
            manifest.id,
            [table_probe_case()],
            "owner",
            lambda *_: pytest.fail("No query should be dispatched"),
            max_scan_bytes=ledger.remaining,
            workers=9,
        )
    with verification_budget(path, 100) as ledger:
        assert ledger.remaining == 100 and not ledger.state["pending"]


def test_reservation_failure_after_read_preserves_exact_spend(migration, tmp_path):
    manifest, _ = migration.prepare("p", "owner")
    path = tmp_path / "budget.json"
    case = table_probe_case()
    case.probe.input_bytes = 80
    with verification_budget(path, 100) as ledger:

        def execute(*_):
            ticket = ledger.begin_read()
            ledger.finish_read(ticket, 30, known=True)
            return QueryResult(["id"], [["001"]], 30, types=("varchar",))

        report = migration.verify(
            "p",
            manifest.id,
            [case],
            "owner",
            execute,
            max_scan_bytes=ledger.remaining,
        )
        assert not report.passed
        assert report.results[0].scanned_bytes == 30
        assert "Insufficient" in report.results[0].error
        ledger.settle(report)
    state = json.loads(path.read_text())
    assert state["used_bytes"] == 30 and not state["pending"]
