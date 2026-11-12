"""A turn no runner started within its claim window reads failed to every reader.

The web opens a turn's run right after taking it in; a run that never reaches the
runtime (unreachable, the tab closed) leaves it queued with nothing to end it. Past the
claim window every read of it says it failed to start and writes that end, so its
person sees it failed and their slot is free; a turn a runner holds is never touched.
"""

from datetime import UTC, datetime, timedelta

import pytest

from application.analysis.deadlines import START_FAILED
from application.questions.agent_models import AgentLimits
from application.questions.agent_store import CLAIM_SECONDS
from packages.apps.answerer.tests.test_agent import create

NEXT = {"request_id": "agent-request-00002", "question": "지표 설명"}


@pytest.fixture
def enabled(app):
    app.state.agent_chat = True
    app.state.agent_service.limits = AgentLimits(admission_wait_seconds=2)
    return app.state.agent_service


def aged(agent, project, turn_id, seconds):
    turn = agent.turns.get(project, turn_id)
    turn.created_at -= timedelta(seconds=seconds)
    agent.turns.save(turn)
    return agent.turns.get(project, turn_id)


def read(client, as_user, project, turn_id, conversation, reader):
    base = f"/projects/{project}/chat"
    if reader == "list":
        response = client.get(
            f"{base}/conversations/{conversation}/turns", headers=as_user("alice")
        )
        assert response.status_code == 200, response.text
        return next(t for t in response.json()["turns"] if t["id"] == turn_id)
    if reader == "get":
        response = client.get(f"{base}/turns/{turn_id}", headers=as_user("alice"))
    else:
        response = client.post(f"{base}/turns/{turn_id}/cancel", headers=as_user("alice"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["question"]["status"] == "failed"
    assert body["question"]["error"] == START_FAILED
    return body["turn"]


@pytest.mark.parametrize("reader", ["get", "list", "cancel"])
def test_a_turn_never_started_past_its_claim_window_reads_failed_and_frees_the_slot(
    app, client, as_user, connected, enabled, reader
):
    receipt = create(client, as_user, connected)
    turn_id, conversation = receipt["turn"]["id"], receipt["turn"]["conversation_id"]
    path = f"/projects/{connected}/chat/turns"
    assert client.post(path, headers=as_user("alice"), json=NEXT).status_code == 429
    aged(enabled, connected, turn_id, CLAIM_SECONDS + 1)

    shown = read(client, as_user, connected, turn_id, conversation, reader)
    assert shown["status"] == "failed"
    assert shown["finished_at"] is not None  # the screen's elapsed time stops there

    # The end is written as it is read: stored, its cleanup done, its projection shown.
    stored = enabled.turns.get(connected, turn_id)
    assert (stored.status, stored.error, stored.cleanup_pending) == ("failed", START_FAILED, False)
    projected = app.state.questions.get(connected, turn_id)
    assert (projected.status, projected.error) == ("failed", START_FAILED)
    # Every other reader sees the same end, and nothing starts it after.
    assert enabled.get(connected, turn_id, "alice").status == "failed"
    assert [t.status for t in enabled.list(connected, conversation, "alice")] == ["failed"]
    assert enabled.claim(enabled.get(connected, turn_id, "alice")) is None
    # The person's slot is free: availability says so and the next question is taken.
    assert enabled.turns.active("alice") is None
    availability = client.get(f"/projects/{connected}/chat/availability", headers=as_user("alice"))
    assert availability.json() == {"busy": False}
    assert client.post(path, headers=as_user("alice"), json=NEXT).status_code == 202


def test_a_turn_within_its_claim_window_is_left_queued(app, client, as_user, connected, enabled):
    receipt = create(client, as_user, connected)
    turn_id, conversation = receipt["turn"]["id"], receipt["turn"]["conversation_id"]
    before = aged(enabled, connected, turn_id, CLAIM_SECONDS - 30)

    assert read_status(client, as_user, connected, turn_id, conversation) == ["queued", "queued"]
    assert enabled.turns.get(connected, turn_id).revision == before.revision  # nothing written
    assert app.state.questions.get(connected, turn_id).status == "running"
    path = f"/projects/{connected}/chat/turns"
    assert client.post(path, headers=as_user("alice"), json=NEXT).status_code == 429


def test_a_claimed_turn_past_the_claim_window_is_its_runners(
    app, client, as_user, connected, enabled
):
    receipt = create(client, as_user, connected)
    turn_id, conversation = receipt["turn"]["id"], receipt["turn"]["conversation_id"]
    assert enabled.claim(enabled.get(connected, turn_id, "alice")) is not None
    before = aged(enabled, connected, turn_id, CLAIM_SECONDS * 10)
    assert before.lease_until is not None and before.lease_until > datetime.now(UTC)

    assert read_status(client, as_user, connected, turn_id, conversation) == [
        "running",
        "running",
    ]
    after = enabled.turns.get(connected, turn_id)
    assert (after.revision, after.lease, after.error) == (before.revision, before.lease, "")
    assert app.state.questions.get(connected, turn_id).status == "running"


def test_cancelling_a_turn_already_failed_to_start_is_idempotent(
    app, client, as_user, connected, enabled
):
    receipt = create(client, as_user, connected)
    turn_id = receipt["turn"]["id"]
    aged(enabled, connected, turn_id, CLAIM_SECONDS + 1)
    first = enabled.cancel(connected, turn_id, "alice")
    ended = enabled.turns.get(connected, turn_id)
    path = f"/projects/{connected}/chat/turns/{turn_id}/cancel"
    for _ in range(2):
        response = client.post(path, headers=as_user("alice"))
        assert response.status_code == 200, response.text
        assert response.json()["turn"]["status"] == "failed"
    again = enabled.turns.get(connected, turn_id)
    assert (first.status, first.error) == ("failed", START_FAILED)
    assert (again.revision, again.status, again.cancel_requested) == (
        ended.revision,
        "failed",
        False,
    )
    assert app.state.questions.get(connected, turn_id).error == START_FAILED


def read_status(client, as_user, project, turn_id, conversation):
    base = f"/projects/{project}/chat"
    got = client.get(f"{base}/turns/{turn_id}", headers=as_user("alice"))
    listed = client.get(f"{base}/conversations/{conversation}/turns", headers=as_user("alice"))
    assert got.status_code == listed.status_code == 200
    return [got.json()["turn"]["status"], listed.json()["turns"][0]["status"]]


def test_a_runner_that_claims_between_the_read_and_the_end_keeps_the_turn(
    client, as_user, connected, enabled
):
    """The end is written by the revision read: a claim since refuses it, and the reader
    is given the turn as its runner holds it."""
    turn_id = create(client, as_user, connected)["turn"]["id"]
    read_before_claim = aged(enabled, connected, turn_id, CLAIM_SECONDS + 1)
    claimed = enabled.claim(read_before_claim.model_copy(deep=True))
    assert claimed is not None
    shown = enabled.current(read_before_claim)
    assert (shown.status, shown.lease, shown.error) == ("running", claimed.lease, "")
    assert enabled.turns.get(connected, turn_id).status == "running"
