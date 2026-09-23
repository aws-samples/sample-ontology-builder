def test_list_starts_empty(client, as_user):
    assert client.get("/projects", headers=as_user("alice")).json() == {"projects": []}


def test_requests_without_a_principal_are_rejected(client):
    assert client.get("/projects").status_code == 401
    assert client.post("/projects", json={"name": "x"}).status_code == 401


def test_creator_owns_the_project(client, as_user):
    created = client.post(
        "/projects",
        json={"name": "  customer_01  ", "description": "게임 DB"},
        headers=as_user("alice"),
    )

    assert created.status_code == 201
    project = created.json()
    assert project["name"] == "customer_01"
    assert project["role"] == "owner"
    assert client.get("/projects", headers=as_user("alice")).json()["projects"] == [project]
    assert client.get(f"/projects/{project['id']}", headers=as_user("alice")).json() == project


def test_other_users_cannot_see_the_project(client, as_user):
    project = client.post("/projects", json={"name": "a"}, headers=as_user("alice")).json()

    assert client.get("/projects", headers=as_user("bob")).json() == {"projects": []}
    # Same answer as a project that does not exist.
    assert client.get(f"/projects/{project['id']}", headers=as_user("bob")).status_code == 404


def test_blank_name_is_rejected(client, as_user):
    assert (
        client.post("/projects", json={"name": "   "}, headers=as_user("alice")).status_code == 422
    )


def test_unknown_project_is_404(client, as_user):
    assert client.get("/projects/project-missing", headers=as_user("alice")).status_code == 404
