"""A person's shared agent slot is visible without reading another conversation."""

from datetime import UTC, datetime, timedelta

import pytest

from application.projects.access import Role
from application.questions.agent_store import CLAIM_SECONDS, LEASE_GRACE_SECONDS
from core.query.firewall import DataScope


def project(client, as_user, name="Project"):
    response = client.post("/projects", headers=as_user("alice"), json={"name": name})
    assert response.status_code == 201
    return response.json()["id"]


def create(client, as_user, project_id, nonce):
    return client.post(
        f"/projects/{project_id}/chat/turns",
        headers=as_user("alice"),
        json={"request_id": f"availability-test-{nonce}", "question": "Read selected records"},
    )


def status(client, as_user, project_id, user="alice"):
    response = client.get(f"/projects/{project_id}/chat/availability", headers=as_user(user))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert set(response.json()) == {"busy"}
    return response.json()["busy"]


def test_busy_status_is_global_to_the_current_user_and_contains_no_turn_data(app, client, as_user):
    app.state.agent_chat = True
    first, second = project(client, as_user, "Private A"), project(client, as_user, "B")
    app.state.projects.add_member(second, "bob", Role.VIEWER)
    assert not status(client, as_user, second)
    created = create(client, as_user, first, "one")
    assert created.status_code == 202
    turn_id = created.json()["turn"]["id"]
    assert status(client, as_user, first) and status(client, as_user, second)
    assert not status(client, as_user, second, "bob")
    assert create(client, as_user, second, "two").status_code == 429
    # A user who can no longer read the busy project's contents still sees only their
    # own admission state while using another project, never that turn's identifiers.
    app.state.projects.close(first)
    assert status(client, as_user, second)
    assert app.state.agent_service.turns.active("alice").id == turn_id


@pytest.mark.parametrize("state", ["queued", "running", "waiting", "lease-grace", "cancelling"])
def test_live_slot_read_never_renews_or_releases_the_turn(app, client, as_user, state):
    app.state.agent_chat = True
    p = project(client, as_user)
    result = create(client, as_user, p, "live")
    service = app.state.agent_service
    turn = service.turns.get(p, result.json()["turn"]["id"])
    if state != "queued":
        turn = service.claim(turn)
        assert turn is not None
        if state == "waiting":
            turn.status = "waiting"
        elif state == "lease-grace":
            turn.lease_until = datetime.now(UTC) - timedelta(seconds=1)
        elif state == "cancelling":
            turn.cancel_requested = True
        service.turns.save(turn)
    before = service.turns.get(p, turn.id).model_dump()
    assert status(client, as_user, p)
    assert service.turns.get(p, turn.id).model_dump() == before


@pytest.mark.parametrize("state", ["unclaimed", "expired-lease", "cleanup", "ended", "deadline"])
def test_reclaimable_status_matches_new_intake_without_mutating_on_get(app, client, as_user, state):
    app.state.agent_chat = True
    p = project(client, as_user)
    result = create(client, as_user, p, "old")
    service = app.state.agent_service
    turn = service.turns.get(p, result.json()["turn"]["id"])
    now = datetime.now(UTC)
    if state == "unclaimed":
        turn.created_at = now - timedelta(seconds=CLAIM_SECONDS + 1)
    elif state == "expired-lease":
        turn.status, turn.lease = "running", "old-runner"
        turn.lease_until = now - timedelta(seconds=LEASE_GRACE_SECONDS + 1)
    elif state in {"cleanup", "ended"}:
        turn.status, turn.finished_at = "failed", now
        turn.cleanup_pending = state == "cleanup"
    else:
        turn.deadline = now - timedelta(seconds=1)
    service.turns.save(turn)
    before = service.turns.get(p, turn.id).model_dump()
    assert not status(client, as_user, p)
    assert service.turns.get(p, turn.id).model_dump() == before
    admitted = create(client, as_user, p, "new")
    assert admitted.status_code == 202, admitted.text
    assert admitted.json()["turn"]["id"] != turn.id


def test_availability_requires_current_project_membership_before_reading_slot(
    app, client, as_user, monkeypatch
):
    p = project(client, as_user)
    reads = []
    original = app.state.agent_service.turns.active

    def active(user):
        reads.append(user)
        return original(user)

    monkeypatch.setattr(app.state.agent_service.turns, "active", active)
    assert client.get(f"/projects/{p}/chat/availability").status_code == 401
    assert client.get(f"/projects/{p}/chat/availability", headers=as_user("bob")).status_code == 404
    assert (
        client.get(
            "/projects/not-a-project/chat/availability", headers=as_user("alice")
        ).status_code
        == 404
    )
    assert reads == []
    # A viewer with no database rows can still check their own admission state.
    app.state.projects.add_member(p, "bob", Role.VIEWER)
    app.state.projects.set_scope(p, "bob", DataScope(tables=frozenset()))
    assert not status(client, as_user, p, "bob")
    assert reads == ["bob"]
    app.state.projects.close(p)
    assert client.get(f"/projects/{p}/chat/availability", headers=as_user("bob")).status_code == 404
    assert reads == ["bob"]
