"""Intake reuses its owned turn while keeping live response authorization checks."""

import pytest

from core.query.firewall import DataScope
from packages.apps.answerer.tests.test_agent import create


@pytest.fixture
def agent(app):
    app.state.agent_chat = True
    return app.state.agent_service


def test_post_reuses_the_created_turn_and_get_still_reads_it(
    client, as_user, project_id, agent, monkeypatch
):
    calls = []
    get = agent.get

    def counted(*args):
        calls.append(args)
        return get(*args)

    monkeypatch.setattr(agent, "get", counted)
    first = create(client, as_user, project_id)
    again = create(client, as_user, project_id)
    assert calls == []
    assert again["turn"]["id"] == first["turn"]["id"]
    assert again["question"] == first["question"]
    shown = client.get(
        f"/projects/{project_id}/chat/turns/{first['turn']['id']}",
        headers=as_user("alice"),
    )
    assert shown.status_code == 200
    assert calls == [(project_id, first["turn"]["id"], "alice")]
    assert shown.json() == again


def test_repeated_intake_returns_the_current_completed_answer(client, as_user, project_id, agent):
    first = create(client, as_user, project_id)
    turn = agent.claim(agent.turns.get(project_id, first["turn"]["id"]))
    turn.status = "completed"
    turn.text = "The requested answer is ready."
    agent.save(turn)
    again = create(client, as_user, project_id)
    assert again["turn"]["id"] == first["turn"]["id"]
    assert again["turn"]["status"] == "completed"
    assert again["turn"]["revision"] == turn.revision
    assert again["question"]["answer"]["message"] == turn.text


@pytest.mark.parametrize("completed", [False, True])
def test_intake_rechecks_scope_after_returning_an_existing_turn(
    app, client, as_user, project_id, agent, monkeypatch, completed
):
    first = create(client, as_user, project_id)
    turn = agent.claim(agent.turns.get(project_id, first["turn"]["id"]))
    secret = "private answer must be withheld"
    if completed:
        turn.status, turn.text = "completed", secret
    else:
        turn.draft = secret
    agent.save(turn)
    original = agent.create

    def narrowed(*args):
        found = original(*args)
        app.state.projects.set_scope(project_id, "alice", DataScope(tables=frozenset()))
        return found

    monkeypatch.setattr(agent, "create", narrowed)
    response = client.post(
        f"/projects/{project_id}/chat/turns",
        headers=as_user("alice"),
        json={"request_id": "agent-request-00001", "question": "결제 건수"},
    )
    assert response.status_code == 202
    assert secret not in response.text
    assert response.json()["turn"]["withheld"] == "access.narrowed"
    assert response.json()["turn"]["draft"] == ""
    assert response.json()["question"]["answer"] is None


def test_intake_refuses_membership_revoked_after_the_turn_was_created(
    app, client, as_user, project_id, agent, monkeypatch
):
    original = agent.create
    role_of = app.state.projects.role_of

    def revoked(*args):
        found = original(*args)
        monkeypatch.setattr(
            app.state.projects,
            "role_of",
            lambda project, user: (
                None if (project, user) == (project_id, "alice") else role_of(project, user)
            ),
        )
        return found

    monkeypatch.setattr(agent, "create", revoked)
    response = client.post(
        f"/projects/{project_id}/chat/turns",
        headers=as_user("alice"),
        json={"request_id": "agent-request-00001", "question": "결제 건수"},
    )
    assert response.status_code == 404
    assert "turn" not in response.json()


def test_repeated_intake_still_finishes_a_terminal_turns_pending_cleanup(
    client, as_user, project_id, agent
):
    first = create(client, as_user, project_id)
    turn = agent.claim(agent.turns.get(project_id, first["turn"]["id"]))
    turn.status = "completed"
    turn.text = "The requested answer is ready."
    turn.cleanup_pending = True
    agent.save(turn)
    assert agent.turns.get(project_id, turn.id).cleanup_pending
    again = create(client, as_user, project_id)
    stored = agent.turns.get(project_id, turn.id)
    assert not stored.cleanup_pending
    assert again["turn"]["revision"] == stored.revision
    assert again["question"]["answer"]["message"] == turn.text
