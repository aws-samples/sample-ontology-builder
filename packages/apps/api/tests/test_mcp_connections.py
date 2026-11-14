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
