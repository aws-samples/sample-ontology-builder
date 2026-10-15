import json
import sys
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
    with verification_budget(path, 100, initial_spent=20) as ledger:
        assert ledger.remaining == 80
        ledger.settle(report("a", 15))
    with verification_budget(path, 100) as ledger:
        assert ledger.remaining == 65
        ledger.settle(report("b", 10))
    state = json.loads(path.read_text())
    assert state["used_bytes"] == 45 and not state["pending"]
    assert len(state["runs"]) == 2
    with pytest.raises(ValueError), verification_budget(path, 200):
        pytest.fail("A caller may not silently enlarge the same budget")


def test_interrupted_run_requires_reconciliation_instead_of_a_fresh_budget(tmp_path):
    path = tmp_path / "budget.json"
    with pytest.raises(RuntimeError, match="interrupted"), verification_budget(path, 100):
        raise RuntimeError("interrupted")
    assert json.loads(path.read_text())["pending"]
    with pytest.raises(ValueError, match="reconciliation"), verification_budget(path, 100):
        pytest.fail("Unaccounted queries cannot be retried with a fresh allowance")


def test_error_with_unknown_billing_charges_the_remaining_allowance(tmp_path):
    path = tmp_path / "budget.json"
    with verification_budget(path, 100, initial_spent=10) as ledger:
        ledger.settle(report("a", 0, "error"))
    assert json.loads(path.read_text())["used_bytes"] == 100
    with pytest.raises(ValueError, match="exhausted"), verification_budget(path, 100):
        pytest.fail("Unknown billing cannot free reserved spend")
