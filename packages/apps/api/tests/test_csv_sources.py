import pytest

from application.projects.access import Role

SALES = b"guid,payment_amount,base_dt\nu1,100.5,2026-09-01\nu2,7,2026-09-02\n"
COUNTRY = "국가코드,국가명\nKR,대한민국\nJP,일본\n".encode("cp949")


@pytest.fixture
def project_id(client, as_user):
    return client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]


def upload(client, warehouse, project_id, as_user, files: dict[str, bytes], user="alice"):
    """Request upload URLs, 'upload' the bytes, and preview each file."""
    tickets = client.post(
        f"/projects/{project_id}/csv-uploads", json={"files": list(files)}, headers=as_user(user)
    ).json()["uploads"]
    previews = []
    for ticket in tickets:
        key = ticket["url"].removeprefix("https://upload.test/")
        warehouse.objects[key] = files[ticket["file_name"]]
        previews.append(
            client.post(
                f"/projects/{project_id}/csv-uploads/{ticket['upload_id']}/preview",
                headers=as_user(user),
            ).json()
        )
    return previews


def as_tables(previews):
    return [{"upload_id": p["upload_id"], "spec": p["spec"]} for p in previews]


def create(client, project_id, as_user, previews, name="판매 CSV"):
    return client.post(
        f"/projects/{project_id}/csv-sources",
        json={"name": name, "tables": as_tables(previews)},
        headers=as_user("alice"),
    )


def test_preview_detects_encoding_and_schema(client, warehouse, project_id, as_user):
    sales, country = upload(
        client, warehouse, project_id, as_user, {"sales.csv": SALES, "country.csv": COUNTRY}
    )

    assert sales["encoding"] == "utf-8-sig"
    assert sales["spec"]["table_name"] == "sales"
    assert [c["type"] for c in sales["spec"]["columns"]] == ["string", "decimal", "date"]
    assert country["encoding"] == "cp949"
    assert [c["source_name"] for c in country["spec"]["columns"]] == ["국가코드", "국가명"]


def test_files_become_tables_of_one_source_and_are_analyzed(
    client, warehouse, project_id, as_user, profiler
):
    previews = upload(
        client, warehouse, project_id, as_user, {"sales.csv": SALES, "country.csv": COUNTRY}
    )
    source = create(client, project_id, as_user, previews).json()

    assert source["kind"] == "csv_upload"
    assert source["status"] == "ready"
    assert source["capture"]["table_count"] == 2
    assert {t["table_name"]: t["status"] for t in source["config"]["tables"]} == {
        "sales": "ready",
        "country": "ready",
    }
    # Parquet tables made by CTAS; the raw text tables were dropped afterwards.
    assert sum(sql.startswith("CREATE TABLE") for sql in warehouse.sql) == 2
    assert all("__raw_" in name for name in warehouse.dropped)
    assert not any("/raw/" in key for key in warehouse.objects)
    [run] = client.get(
        f"/projects/{project_id}/sources/{source['id']}/analyses", headers=as_user("alice")
    ).json()["analyses"]
    assert run["status"] == "succeeded"
    assert sorted(profiler.calls) == ["country", "sales"]


def test_values_that_do_not_fit_their_type_fail_that_table_only(
    client, warehouse, project_id, as_user
):
    previews = upload(
        client, warehouse, project_id, as_user, {"sales.csv": SALES, "country.csv": COUNTRY}
    )
    warehouse.lossy = {"payment_amount": 3}

    source = create(client, project_id, as_user, previews).json()

    tables = {t["table_name"]: t for t in source["config"]["tables"]}
    assert tables["sales"]["status"] == "failed"
    assert tables["sales"]["lossy_rows"] == {"payment_amount": 3}
    assert "payment_amount 3행" in tables["sales"]["error"]
    assert tables["country"]["status"] == "ready"
    assert source["capture"]["table_count"] == 1
    assert "sales" in source["last_error"]
    assert not any("/raw/" in key for key in warehouse.objects)  # cleaned up on failure too


def test_a_number_column_whose_lost_values_are_all_leading_zero_codes_imports_as_text(
    client, warehouse, project_id, as_user
):
    previews = upload(client, warehouse, project_id, as_user, {"sales.csv": SALES})
    # Further down the file than the preview read: amounts written 0100.5, a code's way.
    warehouse.lossy = {"payment_amount": 3}
    warehouse.zeros = {"payment_amount": 3}

    source = create(client, project_id, as_user, previews).json()

    [table] = source["config"]["tables"]
    assert table["status"] == "ready"
    assert table["lossy_rows"] == {}
    types = {c["name"]: c["type"] for c in table["spec"]["columns"]}
    assert types["payment_amount"] == "string"
    [ctas] = [sql for sql in warehouse.sql if sql.startswith("CREATE TABLE")]
    assert "TRY_CAST" not in ctas.split('"payment_amount"')[0].rsplit(",", 1)[-1]
    assert '"payment_amount" AS "payment_amount"' in ctas


def test_a_column_losing_more_than_leading_zero_codes_still_fails(
    client, warehouse, project_id, as_user
):
    previews = upload(client, warehouse, project_id, as_user, {"sales.csv": SALES})
    warehouse.lossy = {"payment_amount": 3}
    warehouse.zeros = {"payment_amount": 2}  # and one word

    source = create(client, project_id, as_user, previews).json()

    [table] = source["config"]["tables"]
    assert table["status"] == "failed"
    assert table["lossy_rows"] == {"payment_amount": 3}
    assert {c["name"]: c["type"] for c in table["spec"]["columns"]}["payment_amount"] == "decimal"


def test_tables_can_be_added_and_removed(client, warehouse, project_id, as_user):
    source = create(
        client,
        project_id,
        as_user,
        upload(client, warehouse, project_id, as_user, {"sales.csv": SALES}),
    ).json()
    base = f"/projects/{project_id}/sources/{source['id']}"

    more = upload(client, warehouse, project_id, as_user, {"country.csv": COUNTRY})
    added = client.post(
        f"{base}/csv-tables", json={"tables": as_tables(more)}, headers=as_user("alice")
    ).json()
    assert added["capture"]["table_count"] == 2

    again = upload(client, warehouse, project_id, as_user, {"sales.csv": SALES})
    duplicate = client.post(
        f"{base}/csv-tables", json={"tables": as_tables(again)}, headers=as_user("alice")
    )
    assert duplicate.status_code == 409

    removed = client.delete(f"{base}/csv-tables/sales", headers=as_user("alice")).json()
    assert removed["capture"]["table_count"] == 1
    assert [t["table_name"] for t in removed["config"]["tables"]] == ["country"]
    catalog = client.get(f"{base}/catalog", headers=as_user("alice")).json()
    assert [t["name"] for t in catalog["tables"]] == ["country"]


@pytest.mark.parametrize("route", ["csv-tables", "files"])
def test_deleting_failed_csv_tables_recalculates_only_remaining_errors(
    client, warehouse, project_id, as_user, route
):
    previews = upload(
        client,
        warehouse,
        project_id,
        as_user,
        {"bad_a.csv": SALES, "bad_b.csv": SALES, "country.csv": COUNTRY},
    )
    warehouse.lossy = {"payment_amount": 3}
    source = create(client, project_id, as_user, previews).json()
    tables = {table["table_name"]: table for table in source["config"]["tables"]}
    assert all(tables[name]["status"] == "failed" for name in ("bad_a", "bad_b"))
    base = f"/projects/{project_id}/sources/{source['id']}"

    def remove(name):
        target = name if route == "csv-tables" else tables[name]["upload_id"]
        response = client.delete(f"{base}/{route}/{target}", headers=as_user("alice"))
        assert response.status_code == 200, response.text
        return response.json()

    one_left = remove("bad_a")
    assert "bad_a" not in one_left["last_error"]
    assert "bad_b" in one_left["last_error"]
    assert "payment_amount 3행" in one_left["last_error"]
    none_left = remove("bad_b")
    assert none_left["last_error"] == ""
    assert [table["table_name"] for table in none_left["config"]["tables"]] == ["country"]
    assert none_left["capture"]["table_count"] == 1
    assert client.get(base, headers=as_user("alice")).json()["last_error"] == ""


def test_import_requires_a_preview_first(client, warehouse, project_id, as_user):
    [ticket] = client.post(
        f"/projects/{project_id}/csv-uploads", json={"files": ["s.csv"]}, headers=as_user("alice")
    ).json()["uploads"]
    spec = {"table_name": "s", "columns": [{"name": "a", "type": "string"}]}

    response = client.post(
        f"/projects/{project_id}/csv-sources",
        json={"name": "x", "tables": [{"upload_id": ticket["upload_id"], "spec": spec}]},
        headers=as_user("alice"),
    )
    assert response.status_code == 409


def test_preview_before_upload_and_oversized_files_are_refused(
    app, client, warehouse, project_id, as_user
):
    [ticket] = client.post(
        f"/projects/{project_id}/csv-uploads", json={"files": ["s.csv"]}, headers=as_user("alice")
    ).json()["uploads"]
    preview_url = f"/projects/{project_id}/csv-uploads/{ticket['upload_id']}/preview"
    assert client.post(preview_url, headers=as_user("alice")).status_code == 409

    app.state.csv_max_file_bytes = 10
    warehouse.objects[ticket["url"].removeprefix("https://upload.test/")] = SALES
    assert client.post(preview_url, headers=as_user("alice")).status_code == 413


def test_uploads_are_scoped_to_their_project(client, warehouse, project_id, as_user):
    [preview] = upload(client, warehouse, project_id, as_user, {"sales.csv": SALES})
    other = client.post("/projects", json={"name": "q"}, headers=as_user("alice")).json()["id"]

    response = create(client, other, as_user, [preview])
    assert response.status_code == 404


def test_viewers_cannot_upload(app, client, project_id, as_user):
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    response = client.post(
        f"/projects/{project_id}/csv-uploads", json={"files": ["a.csv"]}, headers=as_user("vera")
    )
    assert response.status_code == 403


def test_file_names_cannot_escape_the_upload_prefix(client, project_id, as_user):
    [ticket] = client.post(
        f"/projects/{project_id}/csv-uploads",
        json={"files": ["../../etc/passwd"]},
        headers=as_user("alice"),
    ).json()["uploads"]
    assert "/../" not in ticket["url"]
    assert ticket["url"].endswith("/passwd")


def test_a_failed_import_is_tried_again_from_the_files_it_kept(
    client, warehouse, project_id, as_user
):
    previews = upload(
        client, warehouse, project_id, as_user, {"sales.csv": SALES, "country.csv": COUNTRY}
    )
    warehouse.lossy = {"payment_amount": 3}
    source = create(client, project_id, as_user, previews).json()
    retry = f"/projects/{project_id}/sources/{source['id']}/csv-tables/retry"
    assert client.post(retry, headers=as_user("bob")).status_code == 404

    # Whatever made it fail is fixed: the same file imports, no new upload.
    warehouse.lossy = {}
    again = client.post(retry, headers=as_user("alice"))
    assert again.status_code == 202
    source = client.get(
        f"/projects/{project_id}/sources/{source['id']}", headers=as_user("alice")
    ).json()
    assert {t["table_name"]: t["status"] for t in source["config"]["tables"]} == {
        "sales": "ready",
        "country": "ready",
    }
    assert source["capture"]["table_count"] == 2
    assert client.post(retry, headers=as_user("alice")).status_code == 409


BRACKETED = b"[Date],[Value]\n2026-01-01,3\n2026-01-02,4\n"


def test_a_csv_whose_header_begins_with_a_bracket_imports_with_file_uploads_off(
    app, client, warehouse, project_id, as_user
):
    app.state.file_uploads = False
    [preview] = upload(client, warehouse, project_id, as_user, {"daily.csv": BRACKETED})
    assert preview["spec"]["table_name"] == "daily"
    source = create(client, project_id, as_user, [preview])
    assert source.status_code == 201, source.text
    assert source.json()["status"] == "ready"


@pytest.mark.parametrize(
    "file_uploads,refusal",
    [(False, "CSV로 가져올 수 없습니다"), (True, "파일 업로드에서 가져오세요")],
)
def test_json_is_refused_by_the_csv_preview_sent_where_it_can_go(
    app, client, warehouse, project_id, as_user, file_uploads, refusal
):
    """File uploads off, nowhere to send it; on, to the file upload."""
    app.state.file_uploads = file_uploads
    [ticket] = client.post(
        f"/projects/{project_id}/csv-uploads",
        json={"files": ["rows.csv"]},
        headers=as_user("alice"),
    ).json()["uploads"]
    warehouse.objects[ticket["url"].removeprefix("https://upload.test/")] = b'[{"a": 1}]'
    response = client.post(
        f"/projects/{project_id}/csv-uploads/{ticket['upload_id']}/preview",
        headers=as_user("alice"),
    )
    assert response.status_code == 422
    assert refusal in response.json()["detail"]
