import pytest

from knoria_worker import question_worker


def test_only_server_stored_question_ids_are_forwarded(monkeypatch):
    calls = []
    monkeypatch.setattr(
        question_worker, "run", lambda event, context: calls.append(event) or {"status": "answered"}
    )
    payload = {"action": "ask", "project_id": "p", "question_id": "q"}
    assert question_worker.handler(payload, None) == {"status": "answered"}
    assert calls == [payload]


def test_a_wake_is_forwarded_with_its_project_alone(monkeypatch):
    calls = []
    monkeypatch.setattr(
        question_worker, "run", lambda event, context: calls.append(event) or {"awake": True}
    )
    payload = {"action": "wake", "project_id": "p"}
    assert question_worker.handler(payload, None) == {"awake": True}
    assert calls == [payload]


def test_a_turn_is_forwarded_by_its_stored_id_alone(monkeypatch):
    calls = []
    monkeypatch.setattr(
        question_worker, "run", lambda event, context: calls.append(event) or {"status": "unasked"}
    )
    payload = {"action": "ahead", "project_id": "p", "turn_id": "t"}
    assert question_worker.handler(payload, None) == {"status": "unasked"}
    assert calls == [payload]


@pytest.mark.parametrize(
    "payload",
    [
        {"action": "erase", "project_id": "p", "question_id": "q"},
        {"action": "compare", "project_id": "p", "question_id": "q"},
        {"action": "ask", "project_id": "p", "question_id": "q", "sql": "SELECT 1"},
        {"action": "ask", "project_id": "p", "question_id": "q", "model_id": "other"},
        {"action": "ask", "project_id": "p", "question_id": ""},
        {"action": "ask", "project_id": [], "question_id": "q"},
        {"action": "ask", "project_id": "p"},
        {"action": "ahead", "project_id": "p"},
        {"action": "ahead", "project_id": "p", "question_id": "q"},
        {"action": "ahead", "project_id": "p", "turn_id": "t", "question": "how many"},
        {"action": "ahead", "project_id": "p", "turn_id": " "},
        {"action": "wake"},
        {"action": "wake", "project_id": " "},
        {"action": "wake", "project_id": "p", "question_id": "q"},
        {"action": ["wake"], "project_id": "p"},
        None,
    ],
)
def test_other_worker_actions_and_payload_overrides_are_refused(monkeypatch, payload):
    def forbidden(*args):
        raise AssertionError("No worker call for a refused payload")

    monkeypatch.setattr(question_worker, "run", forbidden)
    with pytest.raises(ValueError, match="only stored question IDs"):
        question_worker.handler(payload, None)
