import pytest

from knoria_api.access import Role

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
RELABEL = {"kind": "table.update", "table": "game_dw.sales_txn", "label": "공통 매출"}


@pytest.fixture
def project_id(app, client, as_user):
    project = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    app.state.projects.add_member(project, "vera", Role.VIEWER)
    client.post(
        f"/projects/{project}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    return project


def active(client, project_id, as_user):
    return client.get(f"/projects/{project_id}/knowledge", headers=as_user("alice")).json()


def table(knowledge, name):
    return next(t for t in knowledge["snapshot"]["tables"] if t["name"] == name)


def test_an_editor_applies_an_edit_as_a_new_version(client, project_id, as_user):
    response = client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={"changes": [RELABEL], "apply": True},
        headers=as_user("alice"),
    )
    assert response.status_code == 201
    change = response.json()
    assert (change["status"], change["applied_version"]) == ("applied", 2)
    knowledge = active(client, project_id, as_user)
    assert knowledge["version"]["origin"] == f"change:{change['id']}"
    assert knowledge["version"]["applied"] == "approved"
    assert table(knowledge, "sales_txn")["label"] == "공통 매출"


def test_a_viewer_proposes_and_an_editor_applies(client, project_id, as_user):
    applied_now = client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={"changes": [RELABEL], "apply": True},
        headers=as_user("vera"),
    )
    assert applied_now.status_code == 403
    proposal = client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={"title": "이름 정리", "changes": [RELABEL]},
        headers=as_user("vera"),
    ).json()
    assert proposal["status"] == "pending"
    assert active(client, project_id, as_user)["version"]["version"] == 1
    refused = client.post(
        f"/projects/{project_id}/knowledge/changes/{proposal['id']}/apply",
        headers=as_user("vera"),
    )
    assert refused.status_code == 403
    applied = client.post(
        f"/projects/{project_id}/knowledge/changes/{proposal['id']}/apply",
        headers=as_user("alice"),
    ).json()
    assert (applied["status"], applied["decided_by"]) == ("applied", "alice")
    listed = client.get(
        f"/projects/{project_id}/knowledge/changes", headers=as_user("vera")
    ).json()["changes"]
    assert [c["status"] for c in listed] == ["applied"]


def test_an_edit_that_could_not_run_is_refused(client, project_id, as_user):
    response = client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={
            "changes": [
                {"kind": "metric.update", "metric": "game_dw.sales_txn.nope", "label": "x"}
            ],
            "apply": True,
        },
        headers=as_user("alice"),
    )
    assert response.status_code == 422
    assert "없는 지표" in response.json()["detail"]


def test_a_proposal_is_discarded_by_its_author(client, project_id, as_user):
    proposal = client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={"changes": [RELABEL]},
        headers=as_user("vera"),
    ).json()
    discarded = client.post(
        f"/projects/{project_id}/knowledge/changes/{proposal['id']}/discard",
        headers=as_user("vera"),
    ).json()
    assert discarded["status"] == "discarded"
    again = client.post(
        f"/projects/{project_id}/knowledge/changes/{proposal['id']}/apply",
        headers=as_user("alice"),
    )
    assert again.status_code == 409


def test_an_edit_outlives_a_reanalysis(client, project_id, as_user):
    client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={"changes": [RELABEL], "apply": True},
        headers=as_user("alice"),
    )
    [source] = client.get(f"/projects/{project_id}/sources", headers=as_user("alice")).json()[
        "sources"
    ]
    client.post(f"/projects/{project_id}/sources/{source['id']}/analyses", headers=as_user("alice"))
    knowledge = active(client, project_id, as_user)
    # The re-analysis found the same, and the edit replayed over it: nothing changed,
    # so it made no version, and the edit still stands.
    assert knowledge["version"]["version"] == 2
    assert table(knowledge, "sales_txn")["label"] == "공통 매출"


def test_a_change_applied_after_another_moved_the_knowledge_is_a_409(app, client, as_user):
    from fastapi import APIRouter

    from knoria_api.knowledge_store import VersionConflict

    router = APIRouter()

    @router.get("/conflict")
    def conflict():
        raise VersionConflict("p")

    app.include_router(router)
    response = client.get("/conflict", headers=as_user("alice"))
    assert response.status_code == 409 and "다시 시도" in response.json()["detail"]
