"""The customer-trusted evaluation Lambda cannot dispatch arbitrary worker actions."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from knoria_worker import analysis_worker, evaluation_worker


@pytest.mark.parametrize(
    "action", [*sorted(set(analysis_worker.ACTIONS) - {"evaluate_registered"}), "unknown", None]
)
def test_only_registered_evaluations_can_reach_the_dispatcher(monkeypatch, action):
    run = Mock(side_effect=AssertionError("must refuse before dispatching"))
    monkeypatch.setattr(evaluation_worker, "run", run)
    with pytest.raises(ValueError):
        evaluation_worker.handler({"action": action, "project_id": "p", "run_id": "r"}, None)
    run.assert_not_called()


@pytest.mark.parametrize(
    "extra",
    [
        {"result_key": "ops-results/side-effect.json"},
        {"model_id": "unapproved"},
        {"sql": "SELECT * FROM other.data"},
        {"split": True},
        {"changes": []},
        {"project_id": ""},
        {"project_id": 123},
        {"run_id": " "},
        {"run_id": "x" * 241},
    ],
)
def test_stored_ids_are_the_only_inputs(monkeypatch, extra):
    run = Mock(side_effect=AssertionError("must refuse before dispatching"))
    monkeypatch.setattr(evaluation_worker, "run", run)
    with pytest.raises(ValueError):
        evaluation_worker.handler(
            {"action": "evaluate_registered", "project_id": "p", "run_id": "r", **extra}, None
        )
    run.assert_not_called()


def test_registered_evaluation_keeps_project_fencing_and_actual_lambda_deadline(monkeypatch):
    current = {"ms": 123_000}
    context = SimpleNamespace(get_remaining_time_in_millis=lambda: current["ms"])
    run = Mock(return_value={"run_id": "r"})
    gate = Mock(return_value=True)
    monkeypatch.setitem(analysis_worker.ACTIONS, "evaluate_registered", lambda: run)
    monkeypatch.setattr(analysis_worker, "project_open", gate)
    event = {"action": "evaluate_registered", "project_id": "p", "run_id": "r"}
    assert evaluation_worker.handler(event, context) == {"run_id": "r"}
    gate.assert_called_once_with("p")
    ids, remaining = run.call_args.args
    assert ids == {"project_id": "p", "run_id": "r"}
    assert remaining() == 123
    current["ms"] = 32_000
    assert remaining() == 32 and event["action"] == "evaluate_registered"
    run.reset_mock()
    gate.return_value = False
    assert evaluation_worker.handler(event, context) == {"skipped": "project.deleted"}
    run.assert_not_called()
