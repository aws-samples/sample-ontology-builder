def test_list_starts_empty(client, as_user):
    assert client.get("/projects", headers=as_user("alice")).json() == {"projects": []}


def test_requests_without_a_principal_are_rejected(client):
    assert client.get("/projects").status_code == 401
    assert client.post("/projects", json={"name": "x"}).status_code == 401


def test_creator_owns_the_project(client, as_user):
    created = client.post(
        "/projects",
        json={"name": "  Gamecorp  ", "description": "게임 DB"},
        headers=as_user("alice"),
    )

    assert created.status_code == 201
    project = created.json()
    assert project["name"] == "Gamecorp"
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


def test_changing_a_members_scope_persists_the_verified_actor(client, as_user):
    from application.projects.access import Role
    from core.query.firewall import EVERYTHING, DataScope

    project = client.post("/projects", json={"name": "a"}, headers=as_user("alice")).json()["id"]
    projects = client.app.state.projects
    projects.add_member(project, "vera", Role.VIEWER)
    path = f"/projects/{project}/members/vera/scope"
    assert client.put(path, json={"tables": []}, headers=as_user("vera")).status_code == 403
    assert projects.scope_changes(project, "vera") == []
    assert client.put(path, json={"tables": []}, headers=as_user("alice")).status_code == 200
    [change] = projects.scope_changes(project, "vera")
    assert (change.actor, change.member_sub) == ("alice", "vera")
    assert change.before == EVERYTHING and change.after == DataScope(tables=frozenset())
    assert change.at.tzinfo is not None


def test_an_editor_renames_a_project_and_a_viewer_cannot(client, as_user):
    from application.projects.access import Role

    project = client.post("/projects", json={"name": "a"}, headers=as_user("alice")).json()
    client.app.state.projects.add_member(project["id"], "bob", Role.VIEWER)
    renamed = client.patch(
        f"/projects/{project['id']}",
        json={"name": " 게임 분석 ", "description": "게임사 DW"},
        headers=as_user("alice"),
    ).json()
    assert (renamed["name"], renamed["description"], renamed["role"]) == (
        "게임 분석",
        "게임사 DW",
        "owner",
    )
    assert client.get("/projects", headers=as_user("alice")).json()["projects"] == [renamed]
    refused = client.patch(f"/projects/{project['id']}", json={"name": "b"}, headers=as_user("bob"))
    assert refused.status_code == 403
    # A rename that leaves the description out keeps it; an empty one clears it.
    kept = client.patch(
        f"/projects/{project['id']}", json={"name": "새 이름"}, headers=as_user("alice")
    ).json()
    assert (kept["name"], kept["description"]) == ("새 이름", "게임사 DW")
    cleared = client.patch(
        f"/projects/{project['id']}",
        json={"name": "새 이름", "description": ""},
        headers=as_user("alice"),
    ).json()
    assert cleared["description"] == ""


def test_a_new_project_is_in_every_language_unless_it_says(client, as_user):
    every = client.post("/projects", json={"name": "a"}, headers=as_user("alice")).json()
    assert every["knowledge_languages"] == ["ko", "en", "ja"]
    english = client.post(
        "/projects", json={"name": "b", "knowledge_languages": ["en"]}, headers=as_user("alice")
    ).json()
    assert english["knowledge_languages"] == ["en"]
    for wrong in (["ko", "ko"], [], ["zh"]):
        refused = client.post(
            "/projects", json={"name": "c", "knowledge_languages": wrong}, headers=as_user("alice")
        )
        assert refused.status_code == 422, wrong


def test_an_editor_changes_the_languages_and_the_base_is_held_once_analysed(
    client, as_user, monkeypatch
):
    from application.projects.access import Role

    project = client.post(
        "/projects", json={"name": "a", "knowledge_languages": ["ko"]}, headers=as_user("alice")
    ).json()
    path = f"/projects/{project['id']}"
    client.app.state.projects.add_member(project["id"], "bob", Role.VIEWER)
    body = {"name": "a", "knowledge_languages": ["ko", "en", "ja"]}
    assert client.patch(path, json=body, headers=as_user("bob")).status_code == 403
    widened = client.patch(path, json=body, headers=as_user("alice")).json()
    assert widened["knowledge_languages"] == ["ko", "en", "ja"]
    # Left out, they stay as they are.
    kept = client.patch(path, json={"name": "b"}, headers=as_user("alice")).json()
    assert kept["knowledge_languages"] == ["ko", "en", "ja"]
    # Before any analysis the first chosen is the base the analysis will write in.
    english = {"name": "b", "knowledge_languages": ["en"]}
    assert client.patch(path, json=english, headers=as_user("alice")).status_code == 200
    assert client.app.state.projects.get(project["id"]).base_language == "en"
    # After one, the base stays (its knowledge is written in it) and the languages it is
    # offered in are any: every language, then one alone, not the base.
    monkeypatch.setattr(client.app.state.knowledge, "list", lambda project_id: [object()])
    every = client.patch(
        path,
        json={"name": "b", "knowledge_languages": ["ko", "en", "ja"]},
        headers=as_user("alice"),
    )
    assert every.status_code == 200 and every.json()["knowledge_languages"] == ["ko", "en", "ja"]
    japanese = client.patch(
        path, json={"name": "b", "knowledge_languages": ["ja"]}, headers=as_user("alice")
    )
    assert japanese.status_code == 200 and japanese.json()["knowledge_languages"] == ["ja"]
    assert client.app.state.projects.get(project["id"]).base_language == "en"
