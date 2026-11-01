"""History source checks overlap; response authority stays fresh and order is preserved."""

from datetime import UTC, datetime, timedelta
from threading import Barrier, Event, Lock

import pytest

from application.projects.access import Role
from application.questions.agent_models import AgentTurn
from application.questions.question_store import AnsweredScope, Conversation, Question
from core.query.answer import Answer
from core.query.firewall import EVERYTHING, DataScope


@pytest.fixture
def history(app, client, as_user):
    project = client.post("/projects", json={"name": "history"}, headers=as_user("alice")).json()[
        "id"
    ]
    now = datetime.now(UTC)
    conversation = Conversation(
        id="conversation",
        project_id=project,
        title="History",
        created_by="alice",
        created_at=now,
        updated_at=now,
    )
    app.state.conversations.put(conversation)
    for index in range(8):
        at = now + timedelta(seconds=index)
        id = f"question-{index}"
        app.state.questions.put(
            Question(
                id=id,
                project_id=project,
                conversation_id=conversation.id,
                question=id,
                asked_by="alice",
                asked_at=at,
                status="chat",
                answer=Answer(
                    question=id, status="chat", message=f"private-{index}", knowledge_version=0
                ),
                answered_within=AnsweredScope.of(EVERYTHING),
            )
        )
        app.state.agent_service.turns.create(
            AgentTurn(
                id=id,
                project_id=project,
                conversation_id=conversation.id,
                user="alice",
                request_id=f"request-0000000{index}",
                question=id,
                model_id="fake",
                created_at=at,
                deadline=at + timedelta(minutes=5),
                status="completed",
                finished_at=at,
                scope=AnsweredScope.of(EVERYTHING),
            )
        )
    return project, conversation.id


def install_check(app, monkeypatch, kind, check):
    if kind == "questions":
        original = app.state.agent_service.presented

        def checked(question, user):
            check(question.id)
            return original(question, user)

        monkeypatch.setattr(app.state.agent_service, "presented", checked)
    else:
        original = app.state.agent_service.readable

        def checked(turn, scope=None):
            check(turn.id)
            return original(turn, scope)

        monkeypatch.setattr(app.state.agent_service, "readable", checked)


def endpoint(history, kind):
    project, conversation = history
    return f"/projects/{project}/chat/conversations/{conversation}/{kind}"


@pytest.mark.parametrize("kind", ["questions", "turns"])
def test_history_checks_are_bounded_parallel_fresh_and_ordered(
    app, client, as_user, history, monkeypatch, kind
):
    barrier = Barrier(4, timeout=3)
    release = [Event() for _ in range(8)]
    lock = Lock()
    active, peak, scopes = 0, 0, 0
    completed = []

    def check(id):
        nonlocal active, peak
        index = int(id.rsplit("-", 1)[1])
        with lock:
            active += 1
            peak = max(peak, active)
        barrier.wait()
        if index % 4 != 3:
            assert release[index + 1].wait(3)
        with lock:
            completed.append(id)
            active -= 1
        release[index].set()

    scope_of = app.state.projects.scope_of

    def fresh_scope(*args):
        nonlocal scopes
        with lock:
            scopes += 1
        return scope_of(*args)

    monkeypatch.setattr(app.state.projects, "scope_of", fresh_scope)
    install_check(app, monkeypatch, kind, check)
    response = client.get(endpoint(history, kind), headers=as_user("alice"))
    assert response.status_code == 200, response.text
    assert peak == 4
    # Questions share one scope during presentation and revalidate it at the end.
    # Turn readers still check their own scope for each turn.
    assert scopes == (2 if kind == "questions" else 8)
    assert completed == [f"question-{i}" for i in (3, 2, 1, 0, 7, 6, 5, 4)]
    assert [item["id"] for item in response.json()[kind]] == [f"question-{i}" for i in range(8)]


@pytest.mark.parametrize("kind", ["questions", "turns"])
def test_history_applies_mid_read_scope_narrowing_to_every_item(
    app, client, as_user, history, monkeypatch, kind
):
    project, _ = history
    checked = []

    def narrow(id):
        checked.append(id)
        app.state.projects.set_scope(project, "alice", DataScope(tables=frozenset()))

    install_check(app, monkeypatch, kind, narrow)
    response = client.get(endpoint(history, kind), headers=as_user("alice"))
    assert response.status_code == 200, response.text
    assert len(checked) == 8
    assert all(item["withheld"] for item in response.json()[kind])
    assert "private-" not in response.text


@pytest.mark.parametrize("kind", ["questions", "turns"])
def test_other_member_cannot_start_history_checks(app, client, as_user, history, monkeypatch, kind):
    project, _ = history
    app.state.projects.add_member(project, "bob", Role.VIEWER)
    checked = []
    install_check(app, monkeypatch, kind, checked.append)
    response = client.get(endpoint(history, kind), headers=as_user("bob"))
    assert response.status_code == 404
    assert checked == []
