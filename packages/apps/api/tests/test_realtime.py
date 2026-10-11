from datetime import UTC, datetime

import pytest
from starlette.websockets import WebSocketDisconnect

from application.projects.access import Role
from application.questions.question_store import Question
from application.realtime import PROTOCOL
from core.query.firewall import DataScope


@pytest.fixture(autouse=True)
def realtime_settings(settings):
    settings.realtime = True


def project(client, as_user):
    return client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]


def issued(client, as_user, user="alice"):
    response = client.post("/realtime/ticket", headers=as_user(user))
    assert response.status_code == 200
    token = response.json()
    assert token["url"] == "/api/realtime/socket"
    assert token["ticket"] not in token["url"]
    return [PROTOCOL, token["ticket"]]


def subscribe(socket, project, kinds):
    socket.send_json(
        {
            "action": "subscribe",
            "revision": 1,
            "subscriptions": [{"project_id": project, "topics": [{"kind": k} for k in kinds]}],
        }
    )
    ack = socket.receive_json()
    assert ack["type"] == "subscribed"
    return ack


def question(project):
    return Question(
        id="q",
        project_id=project,
        question="private question text",
        asked_by="alice",
        asked_at=datetime.now(UTC),
        status="running",
    )


def test_local_socket_uses_real_auth_and_delivers_only_committed_identifiers(app, client, as_user):
    id = project(client, as_user)
    assert client.post("/realtime/ticket").status_code == 401
    protocols = issued(client, as_user)
    with client.websocket_connect("/realtime/socket", subprotocols=protocols) as socket:
        assert socket.accepted_subprotocol == PROTOCOL
        assert not subscribe(socket, id, ["question"])["rejected"]
        app.state.questions.put(question(id))
        event = socket.receive_json()
        assert (event["kind"], event["resource_id"], event["project_id"]) == ("question", "q", id)
        assert "private" not in str(event)
        # The result remains in the existing, authorized REST endpoint.
        assert (
            client.get(f"/projects/{id}/questions/q", headers=as_user("alice")).status_code == 200
        )
        socket.send_json({"action": "ping"})
        assert socket.receive_json() == {"type": "pong"}
    assert app.state.realtime.local.registry.members(id) == []
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/realtime/socket", subprotocols=protocols),
    ):
        pass


def test_socket_scope_change_redacts_before_any_more_notifications(app, client, as_user):
    id = project(client, as_user)
    app.state.projects.add_member(id, "bob", Role.VIEWER)
    with client.websocket_connect(
        "/realtime/socket", subprotocols=issued(client, as_user, "bob")
    ) as socket:
        subscribe(socket, id, ["question", "document"])
        app.state.projects.set_scope(id, "bob", DataScope(tables=frozenset({"dw.visible"})))
        assert socket.receive_json() == {"type": "access_changed", "project_id": id}
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()
