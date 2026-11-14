import pytest

from application.projects.access import Role


class Issuer:
    def __init__(self):
        self.created = []
        self.deleted = []

    def create(self, name):
        self.created.append(name)
        return f"scoped-{len(self.created)}"

    def delete(self, client_id):
        self.deleted.append(client_id)


@pytest.fixture
def setup(app, client, as_user):
    projects = [
        client.post("/projects", json={"name": name}, headers=as_user("alice")).json()["id"]
        for name in ["one", "two"]
    ]
    hidden = client.post("/projects", json={"name": "hidden"}, headers=as_user("bob")).json()["id"]
    issuer = Issuer()
    app.state.mcp_template_client_id = "all-projects-client"
    app.state.mcp_client_issuer = issuer
    return projects, hidden, issuer


def test_single_multiple_and_all_are_distinct_and_reuse_the_same_scope(client, as_user, setup):
    projects, _, issuer = setup
    url = f"/projects/{projects[0]}/mcp-connections"
    headers = as_user("alice")
    current = client.post(url, json={"mode": "current"}, headers=headers)
    assert current.status_code == 200, current.text
    assert current.json()["project_ids"] == [projects[0]]
    multiple = client.post(url, json={"mode": "selected", "project_ids": projects}, headers=headers)
    assert multiple.status_code == 200, multiple.text
    assert multiple.json()["project_ids"] == sorted(projects)
    assert multiple.json()["client_id"] != current.json()["client_id"]
    repeated = client.post(
        url, json={"mode": "selected", "project_ids": projects[::-1]}, headers=headers
    )
    assert repeated.json() == multiple.json()
    all_projects = client.post(url, json={"mode": "all"}, headers=headers)
    assert all_projects.json()["project_ids"] is None
    assert all_projects.json()["client_id"] == "all-projects-client"
    assert len(issuer.created) == 2


def test_empty_or_inaccessible_selections_create_no_oauth_clients(client, as_user, setup):
    projects, hidden, issuer = setup
    url = f"/projects/{projects[0]}/mcp-connections"
    assert (
        client.post(
            url, json={"mode": "selected", "project_ids": []}, headers=as_user("alice")
        ).status_code
        == 422
    )
    assert (
        client.post(
            url, json={"mode": "selected", "project_ids": [hidden]}, headers=as_user("alice")
        ).status_code
        == 404
    )
    assert client.post(url, json={"mode": "all"}, headers=as_user("outsider")).status_code == 404
    assert issuer.created == []


def test_a_shared_project_does_not_share_scoped_credentials_between_users(
    app, client, as_user, setup
):
    projects, _, issuer = setup
    app.state.projects.add_member(projects[0], "bob", Role.VIEWER)
    url = f"/projects/{projects[0]}/mcp-connections"
    first = client.post(url, json={"mode": "current"}, headers=as_user("alice")).json()
    second = client.post(url, json={"mode": "current"}, headers=as_user("bob")).json()
    assert first["client_id"] != second["client_id"]
    assert first["subject"] == "alice" and second["subject"] == "bob"
    assert len(issuer.created) == 2


def test_owners_list_and_revoke_only_their_own_connections(app, client, as_user, setup):
    projects, _, issuer = setup
    app.state.projects.add_member(projects[0], "bob", Role.VIEWER)
    url = f"/projects/{projects[0]}/mcp-connections"
    alice, bob = as_user("alice"), as_user("bob")
    one = client.post(url, json={"mode": "current"}, headers=alice).json()["client_id"]
    both = client.post(
        url, json={"mode": "selected", "project_ids": projects}, headers=alice
    ).json()["client_id"]
    bobs = client.post(url, json={"mode": "current"}, headers=bob).json()["client_id"]
    client.post(url, json={"mode": "all"}, headers=alice)

    listed = client.get(url, headers=alice)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert (body["count"], body["limit"]) == (2, 20)
    assert [c["client_id"] for c in body["connections"]] == [one, both]
    assert body["connections"][0]["projects"] == [{"id": projects[0], "name": "one"}]
    assert {p["name"] for p in body["connections"][1]["projects"]} == {"one", "two"}
    assert not any(c["revoking"] for c in body["connections"])
    assert [c["client_id"] for c in client.get(url, headers=bob).json()["connections"]] == [bobs]

    # Another person's connection, the shared client and an unknown one are the same 404.
    for other in [bobs, "all-projects-client", "never-made"]:
        assert client.delete(f"{url}/{other}", headers=alice).status_code == 404
    assert issuer.deleted == []
    assert client.delete(f"{url}/{one}", headers=as_user("outsider")).status_code == 404

    assert client.delete(f"{url}/{one}", headers=alice).status_code == 204
    assert issuer.deleted == [one]
    assert app.state.mcp_grants.get(one) is None
    after = client.get(url, headers=alice).json()
    assert (after["count"], [c["client_id"] for c in after["connections"]]) == (1, [both])
    assert client.delete(f"{url}/{one}", headers=alice).status_code == 404
    assert client.get(url, headers=bob).json()["count"] == 1

    # A project the owner can no longer see is listed by its ID alone.
    app.state.projects.forget(projects[1])
    named = client.get(url, headers=alice).json()["connections"][0]["projects"]
    assert {p["id"]: p["name"] for p in named} == {projects[0]: "one", projects[1]: None}
    # Revoked scopes can be made again, as a new client.
    again = client.post(url, json={"mode": "current"}, headers=alice).json()["client_id"]
    assert again not in {one, both}


def test_a_revoke_stopped_before_the_client_was_deleted_finishes_when_asked_again(
    app, client, as_user, setup
):
    projects, _, issuer = setup
    url = f"/projects/{projects[0]}/mcp-connections"
    made = client.post(url, json={"mode": "current"}, headers=as_user("alice")).json()["client_id"]
    deletes = issuer.delete

    def stops(client_id):
        raise RuntimeError("stopped before Cognito answered")

    issuer.delete = stops
    with pytest.raises(RuntimeError):
        client.delete(f"{url}/{made}", headers=as_user("alice"))
    # The grant is already gone, so no token of that client is accepted from here on.
    assert app.state.mcp_grants.get(made) is None
    listed = client.get(url, headers=as_user("alice")).json()
    assert listed["count"] == 0
    assert [(c["client_id"], c["revoking"]) for c in listed["connections"]] == [(made, True)]
    assert client.delete(f"{url}/{made}", headers=as_user("bob")).status_code == 404
    issuer.delete = deletes
    assert client.delete(f"{url}/{made}", headers=as_user("alice")).status_code == 204
    assert issuer.deleted == [made]
    assert client.get(url, headers=as_user("alice")).json()["connections"] == []


def test_revoke_is_unavailable_without_the_client_issuer(app, client, as_user, setup):
    projects, _, _ = setup
    app.state.mcp_client_issuer = None
    url = f"/projects/{projects[0]}/mcp-connections"
    assert client.get(url, headers=as_user("alice")).json() == {
        "connections": [],
        "count": 0,
        "limit": 20,
    }
    assert client.delete(f"{url}/anything", headers=as_user("alice")).status_code == 503
