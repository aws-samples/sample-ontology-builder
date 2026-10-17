"""A web site added as a document source through the API: an editor gives its URL (the
guard checks it; a viewer may not), its preview is the worker's, the sections and caps
are chosen with a confirmation, and its crawl is started in the worker, never here."""

import json
from types import SimpleNamespace

from application.projects.access import Role

ORIGIN = "https://d.example"
SITEMAP = f"""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>{ORIGIN}/docs/a/x/</loc></url><url><loc>{ORIGIN}/docs/a/y/</loc></url>
<url><loc>{ORIGIN}/docs/b/z/</loc></url></urlset>"""


class _Site:
    def get(self, url, *, max_bytes=None):
        body = {
            f"{ORIGIN}/robots.txt": f"User-agent: *\nSitemap: {ORIGIN}/sitemap.xml\n",
            f"{ORIGIN}/sitemap.xml": SITEMAP,
        }.get(url)
        return SimpleNamespace(
            url=url,
            final_url=url,
            status=200 if body else 404,
            headers={},
            body=(body or "").encode(),
            error=None,
            from_cache=False,
            ok=body is not None,
            text=lambda: body or "",
        )


def _refuse_private(url):
    if "internal" in url:
        raise ValueError("refused: private: internal.example 10.0.0.5")


def test_a_web_source_is_added_previewed_and_started_in_the_worker(app, client, as_user):
    project = client.post("/projects", json={"name": "Docs"}, headers=as_user("alice")).json()["id"]
    app.state.projects.add_member(project, "viewer", Role.VIEWER)
    started = []
    app.state.collection_starter = SimpleNamespace(
        start_web=lambda source, mode: started.append((source.id, mode))
    )
    sources = app.state.web_sources
    sources.check_url = _refuse_private
    sources.fetcher_for = lambda scope: _Site()
    root = f"/projects/{project}/web-sources"
    assert (
        client.post(root, json={"start_url": f"{ORIGIN}/docs/"}, headers=as_user("viewer"))
    ).status_code == 403
    refused = client.post(
        root, json={"start_url": "https://internal.example/"}, headers=as_user("alice")
    )
    assert refused.status_code == 422 and "private" in refused.json()["detail"]
    assert (
        client.post(
            root, json={"start_url": "ftp://d.example/x/"}, headers=as_user("alice")
        ).status_code
        == 422
    )
    created = client.post(root, json={"start_url": f"{ORIGIN}/docs/"}, headers=as_user("alice"))
    assert created.status_code == 201
    source = created.json()["source"]
    assert source["phase"] == "previewing" and started == [(source["id"], "web_preview")]
    # The worker's preview.
    sources.preview(
        {"project_id": project, "web_source_id": source["id"], "token": source["run_token"]}
    )
    view = client.get(f"{root}/{source['id']}", headers=as_user("viewer")).json()
    assert view["source"]["phase"] == "previewed" and view["source"]["in_scope"] == 3
    assert [(s["name"], s["pages"]) for s in view["preview"]["sections"]["children"]] == [
        ("a", 2),
        ("b", 1),
    ]
    version = view["source"]["version"]
    asked = {"version": version, "sections": ["a"], "caps": {"pages": 10}}
    assert (
        client.post(
            f"{root}/{source['id']}/start",
            json={**asked, "confirm": False},
            headers=as_user("alice"),
        ).status_code
        == 422
    )
    over = client.post(
        f"{root}/{source['id']}/start",
        json={**asked, "sections": [], "caps": {"pages": 2}, "confirm": True},
        headers=as_user("alice"),
    )
    assert over.status_code == 422 and "more than the cap of 2" in over.json()["detail"]
    unknown = client.post(
        f"{root}/{source['id']}/start",
        json={**asked, "sections": ["c"], "confirm": True},
        headers=as_user("alice"),
    )
    assert unknown.status_code == 422
    assert (
        client.post(
            f"{root}/{source['id']}/start",
            json={**asked, "confirm": True},
            headers=as_user("viewer"),
        ).status_code
        == 403
    )
    begun = client.post(
        f"{root}/{source['id']}/start", json={**asked, "confirm": True}, headers=as_user("alice")
    )
    assert begun.status_code == 202
    assert begun.json()["source"]["phase"] == "crawling" and begun.json()["source"]["sections"] == [
        "a"
    ]
    assert started[-1] == (source["id"], "web_crawl")
    # Started again with the version it had: refused, it changed.
    assert (
        client.post(
            f"{root}/{source['id']}/start",
            json={**asked, "confirm": True},
            headers=as_user("alice"),
        ).status_code
        == 409
    )
    # Its caps are raised only once its reading went past them.
    assert (
        client.post(
            f"{root}/{source['id']}/caps",
            json={"version": begun.json()["source"]["version"], "caps": {"usd": 50}},
            headers=as_user("alice"),
        ).status_code
        == 409
    )
    listed = client.get(root, headers=as_user("viewer")).json()["sources"]
    assert [s["id"] for s in listed] == [source["id"]]
    assert client.get(f"{root}/web-missing", headers=as_user("viewer")).status_code == 404


def test_only_an_imported_web_source_is_fetched_again(app, client, as_user):
    project = client.post("/projects", json={"name": "Docs"}, headers=as_user("alice")).json()["id"]
    started = []
    app.state.collection_starter = SimpleNamespace(
        start_web=lambda source, mode: started.append(mode)
    )
    sources = app.state.web_sources
    sources.check_url = _refuse_private
    sources.fetcher_for = lambda scope: _Site()
    root = f"/projects/{project}/web-sources"
    source = client.post(
        root, json={"start_url": f"{ORIGIN}/docs/"}, headers=as_user("alice")
    ).json()["source"]
    asked = client.post(
        f"{root}/{source['id']}/refresh",
        json={"version": source["version"]},
        headers=as_user("alice"),
    )
    assert asked.status_code == 409 and started == ["web_preview"]
    found = sources.get(project, source["id"])
    imported = sources.records.put(found.model_copy(update={"phase": "imported"}), found.version)
    again = client.post(
        f"{root}/{source['id']}/refresh",
        json={"version": imported.version},
        headers=as_user("alice"),
    )
    assert again.status_code == 202 and again.json()["source"]["refresh"] is True
    assert started == ["web_preview", "web_crawl"]


def test_a_summary_is_asked_of_an_imported_source_only(app, client, as_user):
    project = client.post("/projects", json={"name": "Docs"}, headers=as_user("alice")).json()["id"]
    app.state.collection_starter = SimpleNamespace(start_web=lambda source, mode: None)
    sources = app.state.web_sources
    sources.check_url = _refuse_private
    root = f"/projects/{project}/web-sources"
    source = client.post(
        root, json={"start_url": f"{ORIGIN}/docs/"}, headers=as_user("alice")
    ).json()["source"]
    assert (
        client.post(
            f"{root}/{source['id']}/summary",
            json={"version": source["version"]},
            headers=as_user("alice"),
        ).status_code
        == 409
    )
    assert client.get(f"{root}/{source['id']}/summary", headers=as_user("alice")).status_code == 404


def test_summary_pages_and_lightweight_management_do_not_read_unrelated_artifacts(
    app, client, as_user, monkeypatch
):
    project = client.post(
        "/projects", json={"name": "Paged summary"}, headers=as_user("alice")
    ).json()["id"]
    svc = app.state.web_sources
    svc.check_url = _refuse_private
    source = svc.create(project, f"{ORIGIN}/docs/", "alice")
    key = f"projects/{project}/web-sources/{source.id}/summary/summary.md"
    source = svc.records.put(
        source.model_copy(update={"phase": "imported", "summary_key": key}), source.version
    )
    svc.files.put_json(
        key.rsplit("/", 1)[0] + "/summary.json",
        json.dumps(
            {
                "site": {
                    "findings": [
                        {"text": f"Overview {n}", "links": [f"{ORIGIN}/{n}"]} for n in range(12)
                    ]
                },
                "sections": [
                    {
                        "section": "admin",
                        "pages": 682,
                        "findings": [{"text": f"Admin {n}", "links": []} for n in range(23)],
                    }
                ],
            }
        ),
    )
    reads = []
    original = svc.files.get_json
    monkeypatch.setattr(svc.files, "get_json", lambda path: (reads.append(path), original(path))[1])
    root = f"/projects/{project}/web-sources/{source.id}"
    light = client.get(root + "?details=false", headers=as_user("alice"))
    assert light.status_code == 200 and light.json()["report"] is None and not reads
    first = client.get(root + "/summary?paged=true", headers=as_user("alice")).json()
    second = client.get(
        root + "/summary?paged=true&section=admin&offset=6", headers=as_user("alice")
    ).json()
    assert first["total"] == 12 and len(first["items"]) == 6
    assert second["total"] == 23 and second["items"][0]["text"] == "Admin 6"
    assert len(reads) == 1
    assert "findings" not in first["sections"][1]
    assert (
        client.get(
            root + "/summary?paged=true&section=unknown", headers=as_user("alice")
        ).status_code
        == 404
    )
