"""A CSV source's tables imported again with today's types (csv-tables/reimport): the same
table and column names, the knowledge kept, only its column types the warehouse's new ones.
Synthetic files only."""

import pytest

from application.knowledge.knowledge_store import load_snapshot, next_version, publish_version
from application.projects.access import Role

ORDERS = b"order_id,amount,region\n1,12.50,north\n2,0.285,south\n3,7,north\n"
REGIONS = b"region,label\nnorth,N\nsouth,S\n"


@pytest.fixture
def project_id(client, as_user):
    return client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]


def upload(client, warehouse, project_id, as_user, files):
    """Upload URLs requested, the bytes 'uploaded', each file previewed."""
    tickets = client.post(
        f"/projects/{project_id}/csv-uploads", json={"files": list(files)}, headers=as_user("alice")
    ).json()["uploads"]
    previews = []
    for ticket in tickets:
        key = ticket["url"].removeprefix("https://upload.test/")
        warehouse.objects[key] = files[ticket["file_name"]]
        previewed = client.post(
            f"/projects/{project_id}/csv-uploads/{ticket['upload_id']}/preview",
            headers=as_user("alice"),
        ).json()
        previews.append({**previewed, "key": key})
    return previews


def imported_before(previews):
    """The tables as an import before exact numbers made them: a number written with a
    point a double."""
    return [
        {
            "upload_id": p["upload_id"],
            "spec": {
                **p["spec"],
                "columns": [
                    {**c, "type": "double" if c["type"] == "decimal" else c["type"]}
                    for c in p["spec"]["columns"]
                ],
            },
        }
        for p in previews
    ]


@pytest.fixture
def source(app, client, warehouse, project_id, as_user):
    """A CSV source of two tables imported with doubles, analyzed, a person's label on a
    column of it."""
    previews = upload(
        client, warehouse, project_id, as_user, {"orders.csv": ORDERS, "regions.csv": REGIONS}
    )
    made = client.post(
        f"/projects/{project_id}/csv-sources",
        json={"name": "주문", "tables": imported_before(previews)},
        headers=as_user("alice"),
    ).json()
    assert made["status"] == "ready", made
    state = app.state
    active = state.knowledge.active(project_id)
    snapshot = load_snapshot(state.artifacts, active)
    labeled = snapshot.model_copy(
        update={
            "version": next_version(state.knowledge, project_id),
            "tables": [
                t.model_copy(
                    update={
                        "columns": [
                            c.model_copy(update={"label": "주문 금액"}) if c.name == "amount" else c
                            for c in t.columns
                        ]
                    }
                )
                if t.name == "orders"
                else t
                for t in snapshot.tables
            ],
        }
    )
    publish_version(
        state.artifacts,
        state.knowledge,
        labeled,
        origin="test.label",
        applied="approved",
        replaces=active.version,
    )
    return {**made, "previews": {p["file_name"]: p for p in previews}}


def reimport(client, project_id, source, as_user, body=None, user="alice"):
    return client.post(
        f"/projects/{project_id}/sources/{source['id']}/csv-tables/reimport",
        json=body,
        headers=as_user(user),
    )


def known(app, project_id):
    return load_snapshot(app.state.artifacts, app.state.knowledge.active(project_id))


def column(snapshot, table, name):
    [found] = [c for t in snapshot.tables if t.name == table for c in t.columns if c.name == name]
    return found


def without_types(snapshot):
    """What the knowledge says, its column types, version and time aside."""
    data = snapshot.model_dump(mode="json", exclude={"version", "created_at"})
    for table in data["tables"]:
        for c in table["columns"]:
            c.pop("type")
    return data


def test_doubles_imported_again_are_decimals_under_the_same_names_and_keep_the_knowledge(
    app, client, warehouse, project_id, as_user, profiler, source
):
    database = source["config"]["glue_database"]
    assert warehouse.tables[(database, "orders")].columns[1].type == "double"
    before = known(app, project_id)
    assert column(before, "orders", "amount").type == "double"
    runs = client.get(
        f"/projects/{project_id}/sources/{source['id']}/analyses", headers=as_user("alice")
    ).json()["analyses"]
    profiled = list(profiler.calls)
    old_files = warehouse.tables[(database, "orders")].location
    old_part = f"{old_files.removeprefix('s3://lake/').rstrip('/')}/part-0.parquet"
    warehouse.objects[old_part] = b"old"

    response = reimport(client, project_id, source, as_user)

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["started"] is True
    assert {t["table_name"]: (t["outcome"], t["columns"]) for t in body["tables"]} == {
        "orders": ("reimporting", {"amount": "decimal"}),
        "regions": ("unchanged", {}),
    }
    now = client.get(
        f"/projects/{project_id}/sources/{source['id']}", headers=as_user("alice")
    ).json()
    assert now["status"] == "ready" and now["last_error"] == ""
    orders = next(t for t in now["config"]["tables"] if t["table_name"] == "orders")
    assert orders["status"] == "ready" and "replaces" not in orders
    assert [c["type"] for c in orders["spec"]["columns"]] == ["bigint", "decimal", "string"]
    # The warehouse's table, by its own name, of the decimal its file writes; the table
    # made beside it is gone, and so are the old files (the same file's copy).
    table = warehouse.tables[(database, "orders")]
    assert [c.type for c in table.columns] == ["bigint", "decimal(6,3)", "string"]
    assert not any("__next_" in name for _, name in warehouse.tables)
    assert table.location != old_files
    assert old_part not in warehouse.objects
    # The catalog and the knowledge say the new type; all else they knew is as it was,
    # the person's label too, and no analysis ran for it (no profile, no model).
    catalog = client.get(
        f"/projects/{project_id}/sources/{source['id']}/catalog", headers=as_user("alice")
    ).json()
    [captured] = [t for t in catalog["tables"] if t["name"] == "orders"]
    assert captured["columns"][1]["type"] == "decimal(6,3)"
    after = known(app, project_id)
    assert after.version == before.version + 1
    assert column(after, "orders", "amount").type == "decimal(6,3)"
    assert column(after, "orders", "amount").label == "주문 금액"
    assert without_types(after) == without_types(before)
    assert profiler.calls == profiled
    assert (
        client.get(
            f"/projects/{project_id}/sources/{source['id']}/analyses", headers=as_user("alice")
        ).json()["analyses"]
        == runs
    )

    # Nothing is left to change: no import, no version.
    again = reimport(client, project_id, source, as_user)
    assert again.status_code == 200, again.text
    assert again.json()["started"] is False
    assert again.json()["knowledge_version"] is None
    assert known(app, project_id).version == after.version


def test_a_table_whose_file_reads_other_columns_is_refused_and_kept_as_it_is(
    app, client, warehouse, project_id, as_user, source
):
    database = source["config"]["glue_database"]
    key = source["previews"]["orders.csv"]["key"]
    warehouse.objects[key] = b"order_id,total,region\n1,12.50,north\n"
    before = known(app, project_id)
    kept = warehouse.tables[(database, "orders")]

    response = reimport(client, project_id, source, as_user)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["started"] is False
    orders = next(t for t in body["tables"] if t["table_name"] == "orders")
    assert orders["outcome"] == "refused"
    assert "컬럼이 처음 가져온 때와 다릅니다" in orders["reason"]
    assert body["source"]["status"] == "ready"
    stored = next(
        t
        for t in client.get(
            f"/projects/{project_id}/sources/{source['id']}", headers=as_user("alice")
        ).json()["config"]["tables"]
        if t["table_name"] == "orders"
    )
    assert stored["spec"]["columns"][1] == {
        "name": "amount",
        "type": "double",
        "source_name": "amount",
    }
    assert warehouse.tables[(database, "orders")] == kept
    assert known(app, project_id).version == before.version


def test_a_failed_import_keeps_the_old_table_in_the_warehouse_and_the_knowledge(
    app, client, warehouse, project_id, as_user, source
):
    database = source["config"]["glue_database"]
    kept = warehouse.tables[(database, "orders")]
    before = known(app, project_id)
    warehouse.lossy = {"amount": 1}

    response = reimport(client, project_id, source, as_user)

    assert response.status_code == 202, response.text
    now = client.get(
        f"/projects/{project_id}/sources/{source['id']}", headers=as_user("alice")
    ).json()
    assert now["status"] == "ready"
    assert "orders: 다시 가져오지 못해 이전 테이블을 그대로 둡니다" in now["last_error"]
    orders = next(t for t in now["config"]["tables"] if t["table_name"] == "orders")
    assert orders["status"] == "ready" and orders["error"] == ""
    assert orders["spec"]["columns"][1]["type"] == "double"
    assert warehouse.tables[(database, "orders")] == kept
    assert not any("__next_" in name for _, name in warehouse.tables)
    assert known(app, project_id).version == before.version


def test_an_expired_upload_is_read_from_the_same_file_uploaded_again(
    app, client, warehouse, project_id, as_user, source
):
    database = source["config"]["glue_database"]
    del warehouse.objects[source["previews"]["orders.csv"]["key"]]
    gone = reimport(client, project_id, source, as_user)
    orders = next(t for t in gone.json()["tables"] if t["table_name"] == "orders")
    assert orders["outcome"] == "refused" and "보존 기간" in orders["reason"]

    [again] = upload(client, warehouse, project_id, as_user, {"orders.csv": ORDERS})
    old_files = warehouse.tables[(database, "orders")].location
    old_part = f"{old_files.removeprefix('s3://lake/').rstrip('/')}/part-0.parquet"
    warehouse.objects[old_part] = b"old"
    response = reimport(
        client, project_id, source, as_user, {"uploads": {"orders": again["upload_id"]}}
    )

    assert response.status_code == 202, response.text
    orders = next(
        t
        for t in client.get(
            f"/projects/{project_id}/sources/{source['id']}", headers=as_user("alice")
        ).json()["config"]["tables"]
        if t["table_name"] == "orders"
    )
    assert orders["upload_id"] == again["upload_id"]
    assert warehouse.tables[(database, "orders")].columns[1].type == "decimal(6,3)"
    assert column(known(app, project_id), "orders", "amount").type == "decimal(6,3)"
    # Read from another upload, the old files may be the one copy of what they held: kept.
    assert old_files != warehouse.tables[(database, "orders")].location
    assert warehouse.objects[old_part] == b"old"
    unknown = reimport(client, project_id, source, as_user, {"uploads": {"nope": "upload-x"}})
    assert unknown.status_code == 422


def test_reimport_is_refused_while_the_source_imports(app, client, project_id, as_user, source):
    stored = app.state.sources.get(project_id, source["id"])
    app.state.sources.put(stored.model_copy(update={"status": "importing"}))

    response = reimport(client, project_id, source, as_user)

    assert response.status_code == 409
    assert "가져오는 중" in response.json()["detail"]
    # Nor may an analysis start: it would publish the tables as they were.
    started = client.post(
        f"/projects/{project_id}/sources/{source['id']}/analyses", headers=as_user("alice")
    )
    assert started.status_code == 409


def test_viewers_and_outsiders_cannot_reimport(app, client, project_id, as_user, source):
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    assert reimport(client, project_id, source, as_user, user="vera").status_code == 403
    assert reimport(client, project_id, source, as_user, user="bob").status_code == 404
