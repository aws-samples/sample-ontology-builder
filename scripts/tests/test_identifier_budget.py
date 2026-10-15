import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
try:
    from identifier_budget import verification_budget
finally:
    sys.path.pop(0)


def report(project, scanned, outcome="equal"):
    return SimpleNamespace(
        project_id=project,
        key=f"{project}/verification",
        results=[SimpleNamespace(scanned_bytes=scanned, outcome=outcome)],
    )


def test_budget_is_shared_across_projects_and_prior_spend_is_not_reset(tmp_path):
    path = tmp_path / "budget.json"
    for project, scanned, remaining in (("a", 15, 80), ("b", 10, 65)):
        with verification_budget(path, 100, initial_spent=20) as ledger:
            assert ledger.remaining == remaining
            ledger.finish_read(ledger.begin_read(), scanned, known=True)
            ledger.settle(report(project, scanned))
    state = json.loads(path.read_text())
    assert state["used_bytes"] == 45 and not state["pending"]
    assert len(state["runs"]) == 2
    with pytest.raises(ValueError), verification_budget(path, 200):
        pytest.fail("A caller may not silently enlarge the same budget")


def test_pre_execution_failure_leaves_budget_reusable(tmp_path):
    path = tmp_path / "budget.json"
    with pytest.raises(ValueError), verification_budget(path, 100, 10):
        raise ValueError("workers must be between 1 and 8")
    with verification_budget(path, 100) as ledger:
        assert ledger.remaining == 90 and not ledger.state["pending"]


def test_interruption_only_locks_reads_that_were_dispatched(tmp_path):
    path = tmp_path / "budget.json"
    with pytest.raises(KeyboardInterrupt), verification_budget(path, 100) as ledger:
        ledger.begin_read()
        raise KeyboardInterrupt()
    assert json.loads(path.read_text())["pending"]
    with pytest.raises(ValueError, match="reconciliation"), verification_budget(path, 100):
        pytest.fail("Unaccounted queries cannot be retried")


def test_reservation_failure_after_known_30_does_not_spend_the_remaining_70(tmp_path):
    path = tmp_path / "budget.json"
    with verification_budget(path, 100) as ledger:
        ledger.finish_read(ledger.begin_read(), 30, known=True)
        ledger.settle(report("a", 30, "error"))
    with verification_budget(path, 100) as ledger:
        assert ledger.remaining == 70 and not ledger.state["pending"]


def test_unknown_billing_preserves_measured_bytes_and_blocks_retries(tmp_path):
    path = tmp_path / "budget.json"
    with verification_budget(path, 100, initial_spent=10) as ledger:
        ledger.finish_read(ledger.begin_read(), 5, known=False)
        ledger.settle(report("a", 5, "error"))
    state = json.loads(path.read_text())
    assert state["used_bytes"] == 15 and state["pending"]
    with pytest.raises(ValueError, match="reconciliation"), verification_budget(path, 100):
        pytest.fail("Unknown billing cannot free reserved spend")


def test_known_billing_survives_report_save_failure_and_parallel_reads(tmp_path):
    path = tmp_path / "budget.json"
    with pytest.raises(RuntimeError), verification_budget(path, 100) as ledger:
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(
                pool.map(lambda _: ledger.finish_read(ledger.begin_read(), 3, known=True), range(8))
            )
        raise RuntimeError("artifact save failed")
    with verification_budget(path, 100) as ledger:
        assert ledger.remaining == 76 and not ledger.state["pending"]


def test_report_cannot_silently_settle_unobserved_queries(tmp_path):
    path = tmp_path / "budget.json"
    with verification_budget(path, 100) as ledger:
        ledger.settle(report("a", 30))
    assert json.loads(path.read_text())["pending"]
