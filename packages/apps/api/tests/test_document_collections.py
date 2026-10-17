import json
from datetime import UTC, datetime
from types import SimpleNamespace

from application.documents.collection_store import Collection, CollectionImport
from application.documents.collections import prefix
from application.projects.access import Role
from core.documents.model import Document
from core.query.firewall import DataScope


def test_collection_preview_requires_permission_and_does_not_start_document_models(
    app, client, as_user
):
    project = client.post("/projects", json={"name": "Bundle"}, headers=as_user("alice")).json()[
        "id"
    ]
    app.state.projects.add_member(project, "viewer", Role.VIEWER)
    app.state.projects.add_member(project, "limited", Role.VIEWER)
    app.state.projects.set_scope(project, "limited", DataScope(tables=["dw.only"]))
    root = f"/projects/{project}/document-collections"
    started = []
    app.state.collection_starter = SimpleNamespace(
        start=lambda item, mode: started.append((item, mode))
    )
    files = {
        "guides/a.md": b"# A\nA profile belongs to a service.",
        "guides/counts.csv": b"Product,Hours\nA,2\nA,4\nB,8\n",
        "guides/old.zip": b"PK",
    }
    picked = [{"path": f"Guides/{p}", "size": len(b)} for p, b in files.items()]
    response = client.post(root, json={"name": "Guides", "files": picked}, headers=as_user("alice"))
    assert response.status_code == 201
    created = response.json()
    item = created["import"]
    # An archive is not opened: said, never uploaded.
    assert created["skipped"] == [{"path": "guides/old.zip", "reason": "archive"}]
    assert created["uploads"] == 2
    assert not started
    assert (
        client.post(
            root, json={"name": "Denied", "files": picked}, headers=as_user("viewer")
        ).status_code
        == 403
    )
    assert client.get(root, headers=as_user("limited")).status_code == 403
    links = client.post(
        root + f"/imports/{item['id']}/uploads", json={"offset": 0}, headers=as_user("alice")
    ).json()["links"]
    assert [link["path"] for link in links] == ["guides/a.md", "guides/counts.csv"]
    assert (
        client.post(
            root + f"/imports/{item['id']}/uploads", json={}, headers=as_user("viewer")
        ).status_code
        == 403
    )
    listing = json.loads(
        app.state.document_files.get_json(
            prefix(project, item["collection_id"], item["id"]) + "/listing.json"
        )
    )
    for entry in listing["files"]:
        app.state.document_files.write(entry["key"], files[entry["path"]], "x")
    prepared = client.post(
        root + f"/imports/{item['id']}/prepare",
        json={"version": item["version"]},
        headers=as_user("alice"),
    )
    assert prepared.status_code == 202
    assert [mode for _, mode in started] == ["prepare"]
    app.state.document_collections.prepare({"project_id": project, "import_id": item["id"]})
    view = client.get(root + f"/imports/{item['id']}", headers=as_user("viewer")).json()
    assert view["import"]["phase"] == "ready" and view["total"] == 2
    assert all(u["document"]["status"] == "uploaded" for u in view["items"])
    assert (
        client.get(
            root + f"/imports/{item['id']}/file",
            params={"path": "../listing.json"},
            headers=as_user("alice"),
        ).status_code
        == 404
    )
    counts = client.get(
        root + f"/imports/{item['id']}/records",
        params={"path": "guides/counts.csv", "group_by": "Product"},
        headers=as_user("viewer"),
    ).json()
    assert counts["rows"] == [{"Product": "A", "count": 2}, {"Product": "B", "count": 1}]
    assert (
        client.get(root + f"/imports/{item['id']}", headers=as_user("limited")).status_code == 403
    )
    stale = client.post(
        root + f"/imports/{item['id']}/analyze",
        json={"version": item["version"]},
        headers=as_user("alice"),
    )
    assert stale.status_code == 409
    current = client.post(
        root + f"/imports/{item['id']}/analyze",
        json={"version": view["import"]["version"]},
        headers=as_user("alice"),
    )
    assert current.status_code == 202 and [mode for _, mode in started] == ["prepare", "analyze"]


def test_collection_pages_read_only_the_visible_documents(app, client, as_user, monkeypatch):
    project = client.post("/projects", json={"name": "Paged"}, headers=as_user("alice")).json()[
        "id"
    ]
    svc = app.state.document_collections
    now = datetime.now(UTC)
    svc.records.put(
        Collection(
            id="c",
            project_id=project,
            name="Site",
            created_at=now,
            created_by="alice",
            active_import="i",
        ),
        None,
    )
    item = svc.records.put_import(
        CollectionImport(
            id="i",
            collection_id="c",
            project_id=project,
            created_at=now,
            created_by="alice",
            phase="review",
            total=2854,
        ),
        None,
    )
    units = [
        {"path": f"admin/{n}.md", "title": str(n), "document_id": f"d{n}", "change": "new"}
        for n in range(2854)
    ]
    svc.files.put_json(
        prefix(project, "c", item.id) + "/manifest.json",
        json.dumps(
            {
                "units": units,
                "missing": [],
                "skipped": [],
                "warnings": [],
                "tables": [],
            }
        ),
    )
    read = []

    def get_many(project_id, ids):
        assert project_id == project
        read.append(ids)
        return [
            Document(
                id=id,
                project_id=project,
                name=id,
                media_type="text/markdown",
                uploaded_by="alice",
                uploaded_at=now,
                status="analyzed",
            )
            for id in ids
        ]

    monkeypatch.setattr(svc.documents, "get_many", get_many)
    monkeypatch.setattr(
        svc.documents, "list", lambda *_: (_ for _ in ()).throw(AssertionError("full scan"))
    )
    response = client.get(
        f"/projects/{project}/document-collections/imports/i?offset=50&limit=20",
        headers=as_user("alice"),
    )
    assert response.status_code == 200
    assert response.json()["total"] == 2854
    assert read == [[f"d{n}" for n in range(50, 70)]]
    assert len(response.json()["items"]) == 20
    metadata = client.get(
        f"/projects/{project}/document-collections/imports/i?part=metadata",
        headers=as_user("alice"),
    )
    assert metadata.status_code == 200 and metadata.json()["items"] == []
    assert len(read) == 1
