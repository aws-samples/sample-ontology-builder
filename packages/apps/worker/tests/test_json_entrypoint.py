"""The JSON preparation Lambda cannot dispatch any other worker action."""

from unittest.mock import Mock

import pytest

from knoria_worker import analysis_worker, json_worker

TOKEN = "0123456789abcdef0123456789abcdef"
IDS = {"project_id": "p", "upload_id": "upload-0123456789ab", "token": TOKEN}


@pytest.mark.parametrize(
    "action", [*sorted(set(analysis_worker.ACTIONS) - {"json_prepare"}), "unknown", None]
)
def test_only_json_preparation_reaches_the_dispatcher(monkeypatch, action):
    run = Mock(side_effect=AssertionError("must refuse before dispatching"))
    monkeypatch.setattr(json_worker, "run", run)
    with pytest.raises(ValueError):
        json_worker.handler({"action": action, **IDS}, None)
    run.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"result_key": "ops-results/side-effect.json"},
        {"key": "uploads/other/file.json"},
        {"prefix": "json-prepared/"},
        {"project_id": ""},
        {"project_id": 123},
        {"upload_id": " "},
        {"upload_id": "x" * 241},
        {"token": "../" + TOKEN[3:]},
        {"token": TOKEN.upper()},
        {"token": None},
    ],
)
def test_stored_ids_are_the_only_inputs(monkeypatch, change):
    run = Mock(side_effect=AssertionError("must refuse before dispatching"))
    monkeypatch.setattr(json_worker, "run", run)
    with pytest.raises(ValueError, match="only a stored upload"):
        json_worker.handler({"action": "json_prepare", **IDS, **change}, None)
    run.assert_not_called()


def test_a_stored_upload_is_prepared_behind_the_project_fence(monkeypatch):
    run = Mock(return_value={"status": "ready"})
    gate = Mock(return_value=True)
    monkeypatch.setitem(analysis_worker.ACTIONS, "json_prepare", lambda: run)
    monkeypatch.setattr(analysis_worker, "project_open", gate)
    event = {"action": "json_prepare", **IDS}
    assert json_worker.handler(event, None) == {"status": "ready"}
    gate.assert_called_once_with("p")
    run.assert_called_once_with(IDS)
    run.reset_mock()
    gate.return_value = False
    assert json_worker.handler(event, None) == {"skipped": "project.deleted"}
    run.assert_not_called()
