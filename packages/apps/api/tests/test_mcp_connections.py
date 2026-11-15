import pytest

from application.mcp_oauth.connections import AuditContext, Scope

CONTEXT = AuditContext(actor_type="user", actor_id="alice", request_id="api-test")
RESOURCE = "https://knoria.example/api/mcp"


@pytest.fixture
def connections(app, client, as_user):
    project = client.post("/projects", json={"name": "One"}, headers=as_user("alice")).json()["id"]
    service = app.state.mcp_connections
    first = service.reserve(
        "alice", "external-app", RESOURCE, Scope(mode="selected", project_ids=(project,)), CONTEXT
    )
    all_projects = service.reserve("alice", "another-app", RESOURCE, Scope(mode="all"), CONTEXT)
    bobs = service.reserve("bob", "external-app", RESOURCE, Scope(mode="all"), CONTEXT)
    return project, first, all_projects, bobs


def test_listing_contains_only_owned_connections_including_all_mode(client, as_user, connections):
    project, first, all_projects, _ = connections
    response = client.get("/me/mcp-connections", headers=as_user("alice"))
    assert response.status_code == 200
    body = response.json()
    assert body["limit"] == 50 and body["count"] == 2
    assert [item["id"] for item in body["connections"]] == [first.id, all_projects.id]
    assert body["connections"][0]["projects"] == [{"id": project, "name": "One"}]
    assert body["connections"][1]["mode"] == "all"
    assert all(item["client_source"] == "dcr" for item in body["connections"])
    assert "refresh_digest" not in response.text
    assert "owner_epoch" not in response.text


def test_owner_can_revoke_after_losing_the_last_project(app, client, as_user, connections):
    project, first, all_projects, _ = connections
    app.state.projects.forget(project)
    listed = client.get("/me/mcp-connections", headers=as_user("alice")).json()
    assert listed["connections"][0]["projects"] == [{"id": project, "name": None}]
    for identifier in [first.id, all_projects.id]:
        assert (
            client.delete(f"/me/mcp-connections/{identifier}", headers=as_user("alice")).status_code
            == 204
        )
    assert client.get("/me/mcp-connections", headers=as_user("alice")).json()["count"] == 0
    assert app.state.mcp_connections.get(first.id)[1].status == "revoked"
    assert not hasattr(app.state, "mcp_client_issuer")


def test_other_owners_and_unknown_connections_are_indistinguishable(client, as_user, connections):
    _, _, _, bobs = connections
    for identifier in [bobs.id, "unknown"]:
        response = client.delete(f"/me/mcp-connections/{identifier}", headers=as_user("alice"))
        assert response.status_code == 404
        assert response.json() == {"detail": "MCP connection not found."}
    assert client.get("/me/mcp-connections", headers=as_user("bob")).json()["count"] == 1


def test_revoke_all_increments_owner_epoch_without_touching_other_people(
    app, client, as_user, connections
):
    _, first, _, bobs = connections
    before = app.state.mcp_connections.owner("alice")[1].epoch
    assert client.delete("/me/mcp-connections", headers=as_user("alice")).status_code == 204
    owner = app.state.mcp_connections.owner("alice")[1]
    assert owner.epoch == before + 1 and owner.connections == ()
    assert first.owner_epoch != owner.epoch
    assert app.state.mcp_connections.owner("bob")[1].connections == (bobs.id,)


def test_connections_can_only_be_created_through_oauth_consent(client, as_user, connections):
    project, _, _, _ = connections
    assert (
        client.post(
            "/me/mcp-connections", json={"mode": "all"}, headers=as_user("alice")
        ).status_code
        == 405
    )
    assert (
        client.post(
            f"/projects/{project}/mcp-connections", json={"mode": "all"}, headers=as_user("alice")
        ).status_code
        == 404
    )


def test_management_outage_is_503_with_retry_after(app, client, as_user, monkeypatch):
    from application.mcp_oauth.management import ManagementUnavailable

    def unavailable(*_):
        raise ManagementUnavailable("private provider message")

    monkeypatch.setattr(app.state.mcp_connections, "listed", unavailable)
    response = client.get("/me/mcp-connections", headers=as_user("alice"))
    assert response.status_code == 503
    assert response.headers["retry-after"] == "2"
    assert "private provider" not in response.text


def test_user_admission_refuses_before_invoking_management(app, client, as_user, monkeypatch):
    def forbidden(*_):
        pytest.fail("Management was invoked despite occupied owner lease")

    monkeypatch.setattr(app.state.mcp_connections, "listed", forbidden)
    with app.state.mcp_management_admission.hold("alice"):
        response = client.get("/me/mcp-connections", headers=as_user("alice"))
    assert response.status_code == 429
    assert response.headers["retry-after"] == "2"
