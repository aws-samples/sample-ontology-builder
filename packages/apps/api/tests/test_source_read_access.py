"""Source metadata is returned only while its reader keeps the checked permissions."""

from datetime import UTC, datetime

import pytest

from application.projects.access import Role
from application.projects.source_store import Source
from core.query.firewall import DataScope
from core.sources.athena_glue import AthenaGlueConfig


@pytest.fixture
def private_source(app, client, as_user):
    project = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    now = datetime.now(UTC)
    source = Source(
        id="source-private",
        project_id=project,
        kind="athena_glue",
        name="Warehouse",
        config=AthenaGlueConfig(
            role_arn="arn:aws:iam::123456789012:role/PrivateReader",
            region="ap-northeast-2",
            databases=["private_db"],
            output_location="s3://private-results/",
        ),
        last_error="private_db.payroll could not be read",
        created_at=now,
        updated_at=now,
    )
    app.state.sources.put(source)
    app.state.projects.add_member(project, "vera", Role.VIEWER)
    return source


@pytest.mark.parametrize("kind", ["list", "get"])
@pytest.mark.parametrize("at", ["project_read", "source_read"])
def test_a_source_read_overlapping_project_deletion_returns_no_metadata(
    app, client, as_user, private_source, monkeypatch, kind, at
):
    project = private_source.project_id
    projects = app.state.projects
    projects.set_scope(project, "vera", DataScope(tables=frozenset()))
    url = f"/projects/{project}/sources"
    if kind == "get":
        url += f"/{private_source.id}"
    before = client.get(url, headers=as_user("vera"))
    assert before.status_code == 200
    shown = before.json()["sources"][0] if kind == "list" else before.json()
    assert shown["config"]["databases"] == [] and shown["last_error"] == ""

    # The project passed authorization, or the source was loaded, just before another
    # request closed it. Its records still await the eraser.
    store, method = (projects, "get") if at == "project_read" else (app.state.sources, kind)
    read = getattr(store, method)

    def read_then_delete(*args, **kwargs):
        found = read(*args, **kwargs)
        projects.close(project)
        return found

    monkeypatch.setattr(store, method, read_then_delete)
    refused = client.get(url, headers=as_user("vera"))
    assert refused.status_code == 404, refused.text
    assert "private_db" not in refused.text
    assert projects.role_of(project, "vera") is None


@pytest.mark.parametrize("kind", ["list", "get"])
@pytest.mark.parametrize("change", ["scope", "role"])
def test_source_metadata_is_not_returned_with_permissions_changed_during_the_read(
    app, client, as_user, private_source, monkeypatch, kind, change
):
    project = private_source.project_id
    user = "vera" if change == "scope" else "alice"
    url = f"/projects/{project}/sources"
    if kind == "get":
        url += f"/{private_source.id}"
    before = client.get(url, headers=as_user(user))
    assert before.status_code == 200 and "private_db" in before.text
    if change == "role":
        assert "PrivateReader" in before.text
    read = getattr(app.state.sources, kind)

    def read_then_restrict(*args, **kwargs):
        found = read(*args, **kwargs)
        if change == "scope":
            app.state.projects.set_scope(project, user, DataScope(tables=frozenset()))
        else:
            app.state.projects.add_member(project, user, Role.VIEWER)
        return found

    monkeypatch.setattr(app.state.sources, kind, read_then_restrict)
    refused = client.get(url, headers=as_user(user))
    assert refused.status_code == 409, refused.text
    assert "private_db" not in refused.text and "PrivateReader" not in refused.text
    # Reading again uses the new permissions.
    after = client.get(url, headers=as_user(user))
    assert after.status_code == 200
    hidden = "private_db" if change == "scope" else "PrivateReader"
    assert hidden not in after.text
