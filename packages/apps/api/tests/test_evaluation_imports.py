from io import BytesIO

import pytest
from openpyxl import Workbook

from adapters.models.evaluation_sources import read_source
from application.knowledge.evaluation_import_models import DraftReference, ImportDraft
from application.projects.access import Role


def project(client, as_user, app):
    id = client.post(
        "/projects", json={"name": "reference import"}, headers=as_user("alice")
    ).json()["id"]
    app.state.projects.add_member(id, "reader", Role.VIEWER)
    app.state.projects.add_member(id, "editor", Role.EDITOR)
    return id


def test_upload_is_private_versioned_and_does_not_create_a_knowledge_document(client, as_user, app):
    p = project(client, as_user, app)
    root = f"/projects/{p}/evaluations/imports"
    assert client.post(root, headers=as_user("reader")).status_code == 403
    session = client.post(root, headers=as_user("alice")).json()
    assert client.get(f"{root}/{session['id']}", headers=as_user("editor")).status_code == 404
    assert client.get(f"{root}/{session['id']}", headers=as_user("reader")).status_code == 403
    data = (
        b"category,question,judgment,executed SQL\n"
        b"Sales,How many orders?,X,SELECT 0 FROM shop.orders\n"
    )
    upload = client.post(
        f"{root}/{session['id']}/files",
        json={"revision": session["revision"], "name": "../../reference.csv", "size": len(data)},
        headers=as_user("alice"),
    ).json()
    assert (
        client.put(
            upload["url"].removeprefix("/api"), content=data, headers=as_user("alice")
        ).status_code
        == 204
    )
    done = client.post(
        f"{root}/{session['id']}/files/{upload['file']['id']}/complete",
        json={"revision": upload["revision"]},
        headers=as_user("alice"),
    )
    assert done.status_code == 200, done.text
    stored = app.state.evaluation_imports.get(p, session["id"])
    [file] = stored.files
    assert file.ready and file.version and file.digest
    assert ".." not in file.key and file.key.startswith(f"projects/{p}/evaluation-imports/")
    original = app.state.document_files.read(file.key, file.version)
    app.state.document_files.write(file.key, b"changed later", "text/csv")
    assert app.state.document_files.read(file.key, file.version) == original
    assert app.state.documents.list(p) == []
    assert app.state.knowledge_changes.pending(p) == []


def test_only_selected_current_drafts_are_registered_and_execution_sql_is_not_gold(
    client, as_user, app
):
    p = project(client, as_user, app)
    root = f"/projects/{p}/evaluations/imports"
    made = client.post(root, headers=as_user("alice")).json()
    service = app.state.evaluation_registration
    session = service.owned(p, made["id"], "alice")
    wrong = "SELECT count(*) FROM shop.orders"
    session.drafts = [
        ImportDraft(
            id="ready",
            reference=DraftReference(
                question="How many orders?",
                checks=[
                    {"kind": "number", "minimum": 12, "maximum": 12},
                    {"kind": "latency", "maximum": 5000},
                ],
                reference_source="model_proposal",
                category="Sales",
            ),
        ),
        ImportDraft(
            id="wrong",
            reference=DraftReference(
                question="Previous wrong answer",
                observed_sql=wrong,
                observed_outcome="incorrect",
                checks=[{"kind": "sql_result", "value": wrong}],
            ),
        ),
    ]
    service.write(session)
    view = client.get(f"{root}/{session.id}", headers=as_user("alice")).json()
    assert view["selectable"] == {"ready": 1}
    assert app.state.evaluations.cases(p) == []
    refused = client.post(
        f"{root}/{session.id}/register",
        json={"revision": view["revision"], "drafts": {"wrong": 1}, "reviewed": True},
        headers=as_user("alice"),
    )
    assert refused.status_code == 409 and app.state.evaluations.cases(p) == []
    done = client.post(
        f"{root}/{session.id}/register",
        json={"revision": view["revision"], "drafts": {"ready": 1}, "reviewed": True},
        headers=as_user("alice"),
    )
    assert done.status_code == 200, done.text
    [reference] = app.state.evaluations.cases(p)
    assert reference.question == "How many orders?" and reference.category == "Sales"
    assert [c.kind for c in reference.checks] == ["number", "latency"]
    assert done.json()["registered"] == 1
    assert app.state.knowledge_changes.pending(p) == []
    assert app.state.questions.list(p, 100) == []
    retry = client.post(
        f"{root}/{session.id}/register",
        json={"revision": done.json()["revision"], "drafts": {"ready": 1}, "reviewed": True},
        headers=as_user("alice"),
    )
    assert retry.status_code == 200 and len(app.state.evaluations.cases(p)) == 1


def test_editing_invalidates_old_registration_selection(client, as_user, app):
    p = project(client, as_user, app)
    root = f"/projects/{p}/evaluations/imports"
    view = client.post(root, headers=as_user("alice")).json()
    service = app.state.evaluation_registration
    session = service.owned(p, view["id"], "alice")
    session.drafts = [
        ImportDraft(
            id="d",
            reference=DraftReference(
                question="Count?", checks=[{"kind": "status", "value": "answered"}]
            ),
        )
    ]
    service.write(session)
    before = session.revision
    edit = client.put(
        f"{root}/{session.id}/drafts/d",
        json={
            "revision": before,
            "draft_revision": 1,
            "reference": {
                "question": "Count?",
                "checks": [{"kind": "number", "minimum": 5, "maximum": 5}],
            },
        },
        headers=as_user("alice"),
    )
    assert edit.status_code == 200
    for revision in (before, edit.json()["revision"]):
        result = client.post(
            f"{root}/{session.id}/register",
            json={"revision": revision, "drafts": {"d": 1}, "reviewed": True},
            headers=as_user("alice"),
        )
        assert result.status_code == 409
    assert app.state.evaluations.cases(p) == []


def test_incomplete_drafts_on_later_pages_can_be_saved_twice_then_registered(client, as_user, app):
    p = project(client, as_user, app)
    root = f"/projects/{p}/evaluations/imports"
    made = client.post(root, headers=as_user("alice")).json()
    service = app.state.evaluation_registration
    session = service.owned(p, made["id"], "alice")
    session.drafts = [
        ImportDraft(
            id=f"d{i}",
            reference=DraftReference(
                question=f"Question {i}?",
                checks=[{"kind": "status", "value": "answered"}],
            ),
        )
        for i in range(26)
    ]
    service.write(session)
    first_page = client.get(f"{root}/{session.id}", headers=as_user("alice")).json()
    assert len(first_page["drafts"]) == 25 and first_page["selectable"] == {}
    url = f"{root}/{session.id}/drafts/d25"
    body = {
        "revision": session.revision,
        "draft_revision": 1,
        "reference": {
            "question": "Orders?",
            "checks": [{"kind": "status", "value": "answered"}],
        },
    }
    first = client.put(url, json=body, headers=as_user("alice"))
    assert first.status_code == 200, first.text
    first = first.json()
    assert first["draft"]["id"] == "d25" and first["draft"]["revision"] == 2
    assert not first["draft"]["ready"] and first["draft"]["issues"]
    assert client.put(url, json=body, headers=as_user("alice")).status_code == 409
    body.update(revision=first["revision"], draft_revision=first["draft"]["revision"])
    body["reference"]["checks"].append({"kind": "number", "minimum": 12, "maximum": 12})
    second = client.put(url, json=body, headers=as_user("alice"))
    assert second.status_code == 200, second.text
    second = second.json()
    assert second["draft"]["id"] == "d25" and second["draft"]["revision"] == 3
    assert second["draft"]["ready"] and second["draft"]["issues"] == []
    assert (
        client.post(
            f"{root}/{session.id}/register",
            json={
                "revision": second["revision"],
                "drafts": {"d25": second["draft"]["revision"]},
                "reviewed": True,
            },
            headers=as_user("alice"),
        ).status_code
        == 200
    )
    [registered] = app.state.evaluations.cases(p)
    assert registered.question == "Orders?"
    assert registered.checks[-1].minimum == registered.checks[-1].maximum == 12


@pytest.mark.parametrize("outcome", ["unknown", "correct", "incorrect", "not_applicable"])
def test_imports_cannot_publish_status_only_expectations(client, as_user, app, outcome):
    p = project(client, as_user, app)
    root = f"/projects/{p}/evaluations/imports"
    made = client.post(root, headers=as_user("alice")).json()
    service = app.state.evaluation_registration
    session = service.owned(p, made["id"], "alice")
    session.drafts = [
        ImportDraft(
            id="status-only",
            reviewed=True,
            reference=DraftReference(
                question="Count?",
                observed_outcome=outcome,
                checks=[{"kind": "status", "value": "answered"}],
            ),
        )
    ]
    service.write(session)
    found = client.get(f"{root}/{session.id}", headers=as_user("alice")).json()
    assert found["selectable"] == {} and not found["drafts"][0]["ready"]
    response = client.post(
        f"{root}/{session.id}/register",
        json={"revision": session.revision, "drafts": {"status-only": 1}, "reviewed": True},
        headers=as_user("alice"),
    )
    assert response.status_code == 409 and app.state.evaluations.cases(p) == []


def test_spreadsheets_keep_locations_and_formulas_are_never_executed():
    from application.knowledge.evaluation_import_models import ImportFile

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Cases"
    sheet.append(["Group", "Question", "Judgment", "Executed SQL"])
    sheet.append(["Sales", "How many orders?", "X", "SELECT 0 FROM shop.orders"])
    sheet.append(["Sales", "How many users?", "N/A", '=HYPERLINK("https://invalid.example")'])
    data = BytesIO()
    workbook.save(data)
    file = ImportFile(
        id="f",
        name="reference.xlsx",
        format="xlsx",
        media_type="application/octet-stream",
        size=len(data.getvalue()),
        key="unused",
    )
    result = read_source(file, data.getvalue())
    assert [r.location for r in result.rows] == ["Cases!1", "Cases!2", "Cases!3"]
    assert "X" in result.rows[1].text and "N/A" in result.rows[2].text
    assert "HYPERLINK" not in result.rows[2].text
