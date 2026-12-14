"""A source deleted by the owner, a CSV table by an editor: what is the source's (or the
table's) leaves the knowledge in a version of its own, then what Knoria made of it is
deleted; another source's knowledge, and its data, stay."""

import pytest

from application.knowledge.knowledge_store import load_snapshot, promote_version
from application.projects.access import Role

from .test_csv_sources import COUNTRY, SALES, create, upload


@pytest.fixture
def project_id(client, as_user):
    return client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]


def active(app, project_id):
    version = app.state.knowledge.active(project_id)
    return version, load_snapshot(app.state.artifacts, version)


def tables_of(app, project_id) -> dict[str, str]:
    """The active knowledge's tables, by name: the source each is of."""
    _, snapshot = active(app, project_id)
    return {t.name: t.source_id for t in snapshot.tables}


def two_sources(app, client, warehouse, project_id, as_user):
    """Two sources, both in the active knowledge: the second's analysis waits as a
    candidate (a change to review), applied here."""
    made = []
    for name, files in (("판매", {"sales.csv": SALES}), ("국가", {"country.csv": COUNTRY})):
        previews = upload(client, warehouse, project_id, as_user, files)
        made.append(create(client, project_id, as_user, previews, name).json())
    for version in app.state.knowledge.list(project_id):
        if version.status == "candidate":
            promote_version(
                app.state.artifacts,
                app.state.knowledge,
                project_id,
                version.version,
                by="alice",
                reason="both sources in the knowledge",
            )
    return made


def test_the_owner_deletes_a_source_its_knowledge_and_files_go_another_stays(
    app, client, warehouse, project_id, as_user
):
    sales, country = two_sources(app, client, warehouse, project_id, as_user)
    assert tables_of(app, project_id) == {"sales": sales["id"], "country": country["id"]}
    before, _ = active(app, project_id)
    published: list[tuple[str, int]] = []
    kept = app.state.published
    app.state.published = lambda p, v: (published.append((p, v)), kept(p, v))
    upload_id = sales["config"]["tables"][0]["upload_id"]
    assert any(k.startswith(f"uploads/{project_id}/{upload_id}/") for k in warehouse.objects)

    response = client.delete(
        f"/projects/{project_id}/sources/{sales['id']}", headers=as_user("alice")
    )
    assert response.status_code == 204, response.text
    after, _ = active(app, project_id)
    # A version of its own, published as a person's change is (its graph, its languages).
    assert after.version > before.version and after.origin == f"source.removed:{sales['id']}"
    assert published == [(project_id, after.version)]
    assert tables_of(app, project_id) == {"country": country["id"]}
    # Knoria's own of it gone: its Glue table, imported data and uploaded original.
    assert "sales" in warehouse.dropped
    assert not any(k.startswith(f"csv/{project_id}/{sales['id']}/") for k in warehouse.objects)
    assert not any(k.startswith(f"uploads/{project_id}/{upload_id}/") for k in warehouse.objects)
    # The other source's data stays; the deleted source is no longer listed.
    kept = country["config"]["tables"][0]["upload_id"]
    assert any(k.startswith(f"uploads/{project_id}/{kept}/") for k in warehouse.objects)
    assert "country" not in warehouse.dropped
    listed = client.get(f"/projects/{project_id}/sources", headers=as_user("alice")).json()
    assert [s["id"] for s in listed["sources"]] == [country["id"]]
    # Deleting again finds nothing: a stopped deletion is finished the same way.
    again = client.delete(f"/projects/{project_id}/sources/{sales['id']}", headers=as_user("alice"))
    assert again.status_code == 404


def test_only_the_owner_deletes_a_source_and_never_one_being_imported(
    app, client, warehouse, project_id, as_user
):
    sales, _ = two_sources(app, client, warehouse, project_id, as_user)
    app.state.projects.add_member(project_id, "eddie", Role.EDITOR)
    base = f"/projects/{project_id}/sources/{sales['id']}"
    assert client.delete(base, headers=as_user("eddie")).status_code == 403
    assert (
        client.delete(f"/projects/{project_id}/sources/nope", headers=as_user("alice")).status_code
        == 404
    )
    source = app.state.sources.get(project_id, sales["id"])
    app.state.sources.put(source.model_copy(update={"status": "importing"}))
    before, _ = active(app, project_id)
    refused = client.delete(base, headers=as_user("alice"))
    assert refused.status_code == 409 and "가져오는 중" in refused.json()["detail"]
    # Nothing changed: the knowledge, the source.
    assert active(app, project_id)[0].version == before.version
    assert app.state.sources.get(project_id, sales["id"]) is not None


def test_a_deleted_csv_table_leaves_the_knowledge_too(app, client, warehouse, project_id, as_user):
    previews = upload(
        client, warehouse, project_id, as_user, {"sales.csv": SALES, "country.csv": COUNTRY}
    )
    source = create(client, project_id, as_user, previews).json()
    assert set(tables_of(app, project_id)) == {"sales", "country"}
    response = client.delete(
        f"/projects/{project_id}/sources/{source['id']}/csv-tables/sales", headers=as_user("alice")
    )
    assert response.status_code == 200, response.text
    after, _ = active(app, project_id)
    assert after.origin == f"tables.removed:{source['id']}"
    assert set(tables_of(app, project_id)) == {"country"}


def test_a_version_naming_a_deleted_source_is_not_gone_back_to(
    app, client, warehouse, project_id, as_user
):
    """It would bring the source's tables back with nothing behind them."""
    sales, _ = two_sources(app, client, warehouse, project_id, as_user)
    before, _ = active(app, project_id)
    client.delete(f"/projects/{project_id}/sources/{sales['id']}", headers=as_user("alice"))
    back = client.post(
        f"/projects/{project_id}/knowledge/versions/{before.version}/restore",
        headers=as_user("alice"),
    )
    assert back.status_code == 409 and "삭제한 소스" in back.json()["detail"]
    assert set(tables_of(app, project_id)) == {"country"}


def confirmed_on(app, project_id, name: str, question: str):
    """A case confirmed on one table (by its name), its records in the knowledge index as
    the worker prepares them (verified_prepare), the index in memory."""
    from datetime import UTC, datetime

    from application.questions.verified_examples import ExampleIndex, prepare_case
    from application.questions.verified_store import VerifiedQuery
    from application.search.search_index import InMemorySearchIndex

    if not hasattr(app.state, "case_memory"):
        app.state.case_memory = InMemorySearchIndex(2)
        app.state.case_index = ExampleIndex(app.state.case_memory.index(), lambda t, p: [1.0, 0.0])
    runner = app.state.question_runner
    _, snapshot = active(app, project_id)
    [table] = [t for t in snapshot.tables if t.name == name]
    case = runner.verified.create(
        VerifiedQuery(
            id=f"verified-{name}",
            project_id=project_id,
            question=question,
            sql=f'SELECT count(*) FROM "{table.database}"."{table.name}"',
            tables=[f"{table.database}.{table.name}"],
            engine="direct",
            question_id=f"question-{name}",
            confirmed_by="alice",
            confirmed_at=datetime.now(UTC),
            knowledge_version=1,
            read_tables=[table.id],
        )
    )
    prepare_case(
        runner.verified, app.state.case_index, project_id, case.id, snapshot, ("ko",), None
    )
    return runner.verified.get(project_id, case.id)


def test_a_case_that_read_a_deleted_source_s_table_is_suspended_with_its_records(
    app, client, warehouse, project_id, as_user
):
    from application.search.search_index import KNOWLEDGE

    sales, _ = two_sources(app, client, warehouse, project_id, as_user)
    on_sales = confirmed_on(app, project_id, "sales", "판매 합계")
    on_country = confirmed_on(app, project_id, "country", "국가 수")
    assert on_sales.indexed and on_country.indexed

    client.delete(f"/projects/{project_id}/sources/{sales['id']}", headers=as_user("alice"))
    gone = app.state.question_runner.verified.get(project_id, on_sales.id)
    kept = app.state.question_runner.verified.get(project_id, on_country.id)
    assert (gone.status, gone.status_reason, gone.indexed) == ("suspended", "source_removed", [])
    assert kept.status == "usable" and kept.indexed == on_country.indexed
    assert set(app.state.case_memory.items[KNOWLEDGE]) == set(on_country.indexed)


def test_a_case_that_read_a_deleted_csv_table_is_suspended(
    app, client, warehouse, project_id, as_user
):
    previews = upload(
        client, warehouse, project_id, as_user, {"sales.csv": SALES, "country.csv": COUNTRY}
    )
    source = create(client, project_id, as_user, previews).json()
    on_sales = confirmed_on(app, project_id, "sales", "판매 합계")
    on_country = confirmed_on(app, project_id, "country", "국가 수")
    client.delete(
        f"/projects/{project_id}/sources/{source['id']}/csv-tables/sales", headers=as_user("alice")
    )
    runner = app.state.question_runner
    assert runner.verified.get(project_id, on_sales.id).status == "suspended"
    assert runner.verified.get(project_id, on_country.id).status == "usable"
