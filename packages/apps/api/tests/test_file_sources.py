import hashlib
import io
import json
import re
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest

from application.projects.access import Role
from application.projects.csv_warehouse import ObjectVersion
from application.projects.source_store import FileConfig, Source, SourceChanged


@pytest.fixture(autouse=True)
def json_warehouse(warehouse, monkeypatch):
    def version(key):
        data = warehouse.objects[key]
        return ObjectVersion(etag=hashlib.sha256(data).hexdigest(), size=len(data))

    @contextmanager
    def open_object(key, expected):
        assert version(key) == expected
        yield io.BytesIO(warehouse.objects[key])

    def put_file(key, stream):
        warehouse.objects[key] = stream.read()

    query = warehouse.query

    def query_with_locations(sql, project):
        result = query(sql, project)
        if sql.startswith("CREATE TABLE"):
            database, table = [p.strip('"') for p in sql.split()[2].split(".")]
            location = re.search(r"external_location = '([^']+)'", sql)
            if location:
                warehouse.tables[(database, table)].location = location[1]
        return result

    monkeypatch.setattr(warehouse, "object_version", version, raising=False)
    monkeypatch.setattr(warehouse, "open_object", open_object, raising=False)
    monkeypatch.setattr(warehouse, "put_file", put_file, raising=False)
    monkeypatch.setattr(warehouse, "query", query_with_locations)


@pytest.fixture
def project_id(client, as_user):
    return client.post("/projects", json={"name": "files"}, headers=as_user("alice")).json()["id"]


def upload(client, warehouse, project, as_user, name, content):
    response = client.post(
        f"/projects/{project}/file-uploads", json={"files": [name]}, headers=as_user("alice")
    )
    assert response.status_code == 201, response.text
    [ticket] = response.json()["uploads"]
    key = ticket["url"].removeprefix("https://upload.test/")
    warehouse.objects[key] = content if isinstance(content, bytes) else json.dumps(content).encode()
    response = client.post(
        f"/projects/{project}/file-uploads/{ticket['upload_id']}/preview",
        headers=as_user("alice"),
    )
    assert response.status_code == 200, response.text
    return response.json()


def inputs(*previews):
    return deepcopy(
        [
            {
                "upload_id": preview["upload_id"],
                "spec": table["spec"],
                "json_input": table["json_input"],
            }
            for preview in previews
            for table in preview["tables"]
        ]
    )


def create(client, project, as_user, *previews):
    return client.post(
        f"/projects/{project}/file-sources",
        json={"name": "files", "tables": inputs(*previews)},
        headers=as_user("alice"),
    )


def test_file_import_with_context_waits_for_review_without_changing_the_manifest(
    app, client, warehouse, project_id, as_user, monkeypatch
):
    from core.sources.catalog import Column
    from packages.apps.api.tests.test_source_context import attach

    view = attach(app, client, as_user, project_id)
    data = upload(client, warehouse, project_id, as_user, "sales_txn.json", [{"guid": "one"}])
    captured = warehouse.capture
    specs = {table["spec"]["table_name"]: table["spec"] for table in data["tables"]}

    def capture(database):
        # The general warehouse fake exposes a placeholder column named "c". This
        # binding test needs the physical columns its JSON import actually declared.
        catalog = captured(database)
        for table in catalog.tables:
            table.columns = [
                Column(name=column["name"], type=column["type"])
                for column in specs[table.name]["columns"]
            ]
        return catalog

    monkeypatch.setattr(warehouse, "capture", capture)
    revision = data["tables"][0]["json_input"]["revision"]
    response = client.post(
        f"/projects/{project_id}/file-sources",
        json={
            "name": "With context",
            "tables": inputs(data),
            "context_draft_id": view["draft"]["id"],
        },
        headers=as_user("alice"),
    )
    assert response.status_code == 201, response.text
    source = response.json()
    assert source["status"] == "ready"
    assert not app.state.analyses.list(project_id, source["id"])
    assert source["config"]["tables"][0]["json_input"]["revision"] == revision
    read = client.get(
        f"/projects/{project_id}/source-context/{view['draft']['id']}", headers=as_user("alice")
    ).json()
    assert read["draft"]["phase"] == "review"
    assert read["counts"]["exact"] == 1


def test_csv_and_json_arrays_create_one_source_and_related_tables(
    client, warehouse, project_id, as_user, profiler
):
    csv = upload(client, warehouse, project_id, as_user, "accounts.csv", b"id,name\n1,A\n")
    data = upload(
        client,
        warehouse,
        project_id,
        as_user,
        "events.json",
        [
            {"id": "one", "items": [{"amount": 4}, {"amount": 8}], "tags": ["a", "b"]},
            {"id": "two", "items": [], "tags": []},
        ],
    )
    assert data["status"] == "ready" and len(data["tables"]) == 3
    assert sorted(t["row_count"] for t in data["tables"]) == [2, 2, 2]
    result = create(client, project_id, as_user, csv, data)
    assert result.status_code == 201, result.text
    source = result.json()
    assert source["kind"] == "file_upload" and source["status"] == "ready"
    assert source["capture"]["table_count"] == 4
    assert source["config"]["format_version"] == 1
    assert sorted(profiler.calls) == ["accounts", "events", "events_items", "events_tags"]
    assert {t["status"] for t in source["config"]["tables"]} == {"ready"}
    assert any("JsonSerDe" in sql for sql in warehouse.sql)
    # The prepared tables alone: no copy of the original, which nothing reads.
    assert not any("/original/" in key for key in warehouse.objects)


def test_json_preparation_is_queued_and_repeated_requests_do_not_start_twice(
    app, client, warehouse, project_id, as_user
):
    calls = []

    class Delayed:
        def start(self, *args):
            calls.append(args)

    worker = app.state.json_preparer
    app.state.json_preparer = Delayed()
    found = upload(client, warehouse, project_id, as_user, "rows.jsonl", b'{"a":1}\n')
    assert found["status"] == "queued"
    path = f"/projects/{project_id}/file-uploads/{found['upload_id']}/preview"
    assert client.post(path, headers=as_user("alice")).json()["status"] == "queued"
    assert len(calls) == 1
    worker.start(*calls[0])
    worker.start(*calls[0])
    assert client.get(path, headers=as_user("alice")).json()["status"] == "ready"


def test_changed_preview_omitted_child_and_modified_structure_key_are_refused(
    client, warehouse, project_id, as_user
):
    found = upload(client, warehouse, project_id, as_user, "rows.json", [{"items": [1]}])
    body = {"name": "files", "tables": inputs(found)}
    body["tables"][0]["json_input"]["revision"] = "0" * 64
    assert (
        client.post(
            f"/projects/{project_id}/file-sources", json=body, headers=as_user("alice")
        ).status_code
        == 409
    )
    body["tables"] = inputs(found)[:1]
    assert (
        client.post(
            f"/projects/{project_id}/file-sources", json=body, headers=as_user("alice")
        ).status_code
        == 422
    )
    body["tables"] = inputs(found)
    body["tables"][0]["spec"]["columns"][0]["type"] = "bigint"
    assert (
        client.post(
            f"/projects/{project_id}/file-sources", json=body, headers=as_user("alice")
        ).status_code
        == 422
    )


def test_json_cannot_be_sent_through_the_legacy_csv_writer(client, warehouse, project_id, as_user):
    found = upload(client, warehouse, project_id, as_user, "rows.json", [{"a": 1}])
    result = client.post(
        f"/projects/{project_id}/csv-sources",
        json={
            "name": "bad",
            "tables": [{"upload_id": found["upload_id"], "spec": found["tables"][0]["spec"]}],
        },
        headers=as_user("alice"),
    )
    assert result.status_code == 409


def test_json_can_be_added_to_a_legacy_csv_source_without_changing_its_id(
    client, warehouse, project_id, as_user
):
    csv = upload(client, warehouse, project_id, as_user, "accounts.csv", b"id\n1\n")
    legacy = client.post(
        f"/projects/{project_id}/csv-sources",
        json={
            "name": "old",
            "tables": [{"upload_id": csv["upload_id"], "spec": csv["tables"][0]["spec"]}],
        },
        headers=as_user("alice"),
    ).json()
    data = upload(client, warehouse, project_id, as_user, "events.json", [{"a": 1}])
    result = client.post(
        f"/projects/{project_id}/sources/{legacy['id']}/file-tables",
        json={"tables": inputs(data)},
        headers=as_user("alice"),
    )
    assert result.status_code == 202, result.text
    assert result.json()["id"] == legacy["id"]
    assert result.json()["config"]["glue_database"] == legacy["config"]["glue_database"]
    assert result.json()["capture"]["table_count"] == 2


def test_removing_json_removes_all_children_and_prepared_versions_only(
    app, client, warehouse, project_id, as_user
):
    found = upload(client, warehouse, project_id, as_user, "rows.json", [{"children": [1, 2]}])
    other = upload(client, warehouse, project_id, as_user, "other.csv", b"id\n1\n")
    created = create(client, project_id, as_user, found, other).json()
    entry = app.state.csv_uploads.get(project_id, found["upload_id"])
    assert entry.json_prefix
    response = client.delete(
        f"/projects/{project_id}/sources/{created['id']}/files/{found['upload_id']}",
        headers=as_user("alice"),
    )
    assert response.status_code == 200, response.text
    assert response.json()["capture"]["table_count"] == 1
    assert not any(key.startswith(entry.json_prefix) for key in warehouse.objects)
    assert any("other" in key for key in warehouse.objects)


def test_previews_and_prepared_files_are_project_scoped_and_editors_only(
    app, client, warehouse, project_id, as_user
):
    found = upload(client, warehouse, project_id, as_user, "rows.json", [{"a": 1}])
    app.state.projects.add_member(project_id, "viewer", Role.VIEWER)
    path = f"/projects/{project_id}/file-uploads/{found['upload_id']}/preview"
    assert client.get(path, headers=as_user("viewer")).status_code == 403
    other = client.post("/projects", json={"name": "other"}, headers=as_user("alice")).json()["id"]
    assert create(client, other, as_user, found).status_code == 404


def test_one_json_upload_has_one_owner_source(client, warehouse, project_id, as_user):
    found = upload(client, warehouse, project_id, as_user, "rows.json", [{"a": 1}])
    assert create(client, project_id, as_user, found).status_code == 201
    assert create(client, project_id, as_user, found).status_code == 409


def test_file_source_compare_and_put_refuses_stale_mutation(
    app, client, warehouse, project_id, as_user
):
    found = upload(client, warehouse, project_id, as_user, "rows.json", [{"a": 1}])
    source = create(client, project_id, as_user, found).json()
    current = app.state.sources.get(project_id, source["id"])
    stale = current.model_copy(deep=True)
    app.state.sources.put(current.model_copy(update={"name": "changed"}))
    with pytest.raises(SourceChanged):
        app.state.sources.put(stale)
    assert app.state.sources.get(project_id, source["id"]).name == "changed"


def test_file_config_is_not_read_as_a_legacy_csv_config(client, warehouse, project_id, as_user):
    data = upload(client, warehouse, project_id, as_user, "rows.json", [{"a": 1}])
    created = create(client, project_id, as_user, data).json()
    assert isinstance(Source.model_validate(created).config, FileConfig)
    created["config"].pop("format_version")
    with pytest.raises(ValueError):
        Source.model_validate(created)


def test_preparation_timeout_is_failed_and_a_late_worker_cannot_resurrect_it(
    app, client, warehouse, project_id, as_user
):
    pending = []
    worker = app.state.json_preparer

    class Delayed:
        def start(self, *args):
            pending.append(args)

    app.state.json_preparer = Delayed()
    found = upload(client, warehouse, project_id, as_user, "rows.json", [{"a": 1}])
    upload_record = app.state.csv_uploads.get(project_id, found["upload_id"])
    app.state.csv_uploads.put(
        upload_record.model_copy(
            update={
                "json_started_at": datetime.now(UTC) - timedelta(hours=1),
            }
        )
    )
    path = f"/projects/{project_id}/file-uploads/{found['upload_id']}/preview"
    assert client.get(path, headers=as_user("alice")).json()["status"] == "failed"
    worker.start(*pending[0])
    assert client.get(path, headers=as_user("alice")).json()["status"] == "failed"


def test_disabled_writer_does_not_start_preparation(app, client, project_id, as_user):
    app.state.file_uploads = False
    response = client.post(
        f"/projects/{project_id}/file-uploads", json={"files": ["a.json"]}, headers=as_user("alice")
    )
    assert response.status_code == 409


def test_one_failed_child_rolls_back_that_file_and_retry_keeps_other_files(
    app, client, warehouse, project_id, as_user
):
    data = upload(
        client, warehouse, project_id, as_user, "records.json", [{"items": [{"amount": 3}]}]
    )
    other = upload(client, warehouse, project_id, as_user, "other.csv", b"id\n1\n")
    warehouse.lossy = {"amount": 1}
    created = create(client, project_id, as_user, data, other)
    assert created.status_code == 201, created.text
    source = created.json()
    assert source["capture"]["table_count"] == 1
    assert {
        t["status"] for t in source["config"]["tables"] if t["upload_id"] == data["upload_id"]
    } == {"failed"}
    previous_attempt = source["config"]["import_id"]
    warehouse.lossy = {}
    retried = client.post(
        f"/projects/{project_id}/sources/{source['id']}/file-tables/retry",
        headers=as_user("alice"),
    )
    assert retried.status_code == 202, retried.text
    assert retried.json()["capture"]["table_count"] == 3
    assert retried.json()["config"]["import_id"] != previous_attempt
    with pytest.raises(SourceChanged):
        app.state.csv_import_starter._pipeline.finalize(
            {
                "project_id": project_id,
                "source_id": source["id"],
                "import_id": previous_attempt,
                "results": [],
            }
        )


def test_deleting_a_failed_json_file_removes_all_its_errors_but_keeps_other_files_errors(
    client, warehouse, project_id, as_user
):
    first = upload(
        client, warehouse, project_id, as_user, "first.json", [{"items": [{"amount": 3}]}]
    )
    second = upload(
        client, warehouse, project_id, as_user, "second.json", [{"items": [{"amount": 4}]}]
    )
    good = upload(client, warehouse, project_id, as_user, "good.csv", b"id\n1\n")
    warehouse.lossy = {"amount": 1}
    response = create(client, project_id, as_user, first, second, good)
    assert response.status_code == 201, response.text
    source = response.json()
    removed = [t for t in source["config"]["tables"] if t["upload_id"] == first["upload_id"]]
    retained = [t for t in source["config"]["tables"] if t["upload_id"] == second["upload_id"]]
    assert len(removed) == len(retained) == 2
    assert all(t["status"] == "failed" for t in [*removed, *retained])
    base = f"/projects/{project_id}/sources/{source['id']}/files"
    deleted = client.delete(f"{base}/{first['upload_id']}", headers=as_user("alice"))
    assert deleted.status_code == 200, deleted.text
    assert all(t["table_name"] not in deleted.json()["last_error"] for t in removed)
    assert all(t["table_name"] in deleted.json()["last_error"] for t in retained)
    last = client.delete(f"{base}/{second['upload_id']}", headers=as_user("alice"))
    assert last.status_code == 200, last.text
    assert last.json()["last_error"] == ""
    assert last.json()["capture"]["table_count"] == 1


def test_a_duplicate_finalize_does_not_start_a_second_analysis(
    app, client, warehouse, project_id, as_user
):
    data = upload(client, warehouse, project_id, as_user, "records.json", [{"a": 1}])
    source = create(client, project_id, as_user, data).json()
    result = app.state.csv_import_starter._pipeline.finalize(
        {
            "project_id": project_id,
            "source_id": source["id"],
            "import_id": source["config"]["import_id"],
            "results": [],
        }
    )
    assert result == {"analysis": None}


def test_file_cleanup_failure_keeps_references_for_a_second_delete(
    app, client, warehouse, project_id, as_user, monkeypatch
):
    data = upload(client, warehouse, project_id, as_user, "records.json", [{"items": [1]}])
    source = create(client, project_id, as_user, data).json()
    original = warehouse.delete_prefix
    refused = False

    def delete(prefix):
        nonlocal refused
        if prefix.startswith("json-prepared/") and not refused:
            refused = True
            raise OSError("temporary failure")
        original(prefix)

    monkeypatch.setattr(warehouse, "delete_prefix", delete)
    path = f"/projects/{project_id}/sources/{source['id']}/files/{data['upload_id']}"
    first = client.delete(path, headers=as_user("alice"))
    assert first.status_code == 503
    failed = app.state.sources.get(project_id, source["id"])
    assert failed.status == "failed"
    assert len(failed.config.tables) == 2
    second = client.delete(path, headers=as_user("alice"))
    assert second.status_code == 200, second.text
    assert second.json()["config"]["tables"] == []
    assert second.json()["last_error"] == ""


def _age_preparation(app, project_id, upload_id, days):
    entry = app.state.csv_uploads.get(project_id, upload_id)
    app.state.csv_uploads.put(
        entry.model_copy(update={"json_started_at": entry.json_started_at - timedelta(days=days)})
    )


def test_prepared_json_past_its_days_is_not_imported(app, client, warehouse, project_id, as_user):
    """json-prepared/ expires after 7 days; an import never starts after 6 (an empty
    location would read as an empty table)."""
    found = upload(client, warehouse, project_id, as_user, "rows.json", [{"a": 1}])
    _age_preparation(app, project_id, found["upload_id"], 6.1)
    refused = create(client, project_id, as_user, found)
    assert refused.status_code == 409
    assert "보존 기간" in refused.json()["detail"]


def test_a_retry_past_the_prepared_days_fails_the_table_instead_of_an_empty_one(
    app, client, warehouse, project_id, as_user
):
    data = upload(client, warehouse, project_id, as_user, "records.json", [{"items": [1]}])
    warehouse.lossy = {"value": 1}
    source = create(client, project_id, as_user, data).json()
    assert {t["status"] for t in source["config"]["tables"]} == {"failed"}
    warehouse.lossy = {}
    _age_preparation(app, project_id, data["upload_id"], 6.1)
    path = f"/projects/{project_id}/sources/{source['id']}/file-tables/retry"
    retried = client.post(path, headers=as_user("alice")).json()
    assert {t["status"] for t in retried["config"]["tables"]} == {"failed"}
    assert all("보존 기간" in t["error"] for t in retried["config"]["tables"])
    # Within its days but with the data gone (taken by anything): failed alike.
    _age_preparation(app, project_id, data["upload_id"], -6.1)
    entry = app.state.csv_uploads.get(project_id, data["upload_id"])
    for key in [k for k in warehouse.objects if k.startswith(entry.json_prefix)]:
        del warehouse.objects[key]
    retried = client.post(path, headers=as_user("alice")).json()
    assert all("보존 기간" in t["error"] for t in retried["config"]["tables"])


@pytest.mark.parametrize(
    "functions,invoked",
    [
        ({"source_function_name": "worker", "json_function_name": "json-worker"}, "json-worker"),
        # Deployed without its own worker: no preparation, not the shared worker's.
        ({"source_function_name": "worker"}, None),
    ],
)
def test_deployed_json_preparation_runs_on_its_own_worker(
    monkeypatch, settings, warehouse, functions, invoked
):
    from core.knowledge.translate import Batch
    from knoria_api.app import create_app

    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    # A translation run inline is the fake's: a real model's thread would outlive the test.
    built = create_app(
        settings=settings.model_copy(update=functions),
        csv_warehouse=warehouse,
        translate_fn=lambda _items, _base: Batch(),
    )
    preparer = built.state.json_preparer
    assert (preparer and preparer._function) == invoked


def test_a_csv_whose_header_begins_with_a_bracket_is_previewed_as_csv(
    client, warehouse, project_id, as_user
):
    found = upload(
        client, warehouse, project_id, as_user, "daily.csv", b"[Date],[Value]\n2026-01-01,3\n"
    )
    assert found["format"] == "csv" and found["status"] == "ready"
    assert create(client, project_id, as_user, found).status_code == 201


def test_a_browser_upload_keeps_its_bound_while_an_operator_attach_carries_its_own(
    app, client, warehouse, project_id, as_user
):
    """The operator's raised input bound (file_attach.OPERATOR_LIMITS) is the attached
    upload's alone: a person's upload is refused past the default, here made small."""
    from application.projects.csv_warehouse import Upload
    from application.projects.file_sources import as_previewed, create_file_source
    from application.projects.json_import import begin_preparation, manifest_of
    from core.sources.json_files import JSON_LIMITS, JsonLimits

    preparer = app.state.json_preparer
    assert preparer.limits == JSON_LIMITS and JSON_LIMITS.bytes == 1024**3
    preparer.limits = JsonLimits(bytes=40)
    content = b'{"id": "one", "note": "past forty bytes of input"}\n'
    found = upload(client, warehouse, project_id, as_user, "people.jsonl", content)
    assert (found["status"], found["error"]) == ("failed", "파일 크기가 상한을 넘었습니다.")
    stored = app.state.csv_uploads.get(project_id, found["upload_id"])
    assert stored.json_input_bytes == 0  # a browser's upload never says a bound

    attached = Upload(
        id="upload-attached",
        project_id=project_id,
        file_name="people_all.jsonl",
        key=f"uploads/{project_id}/upload-attached/people_all.jsonl",
        created_by="owner",
        created_at=datetime.now(UTC),
        size=len(content),
        json_input_bytes=1000,
    )
    warehouse.objects[attached.key] = content
    app.state.csv_uploads.put(attached)
    begin_preparation(app.state.csv_uploads, preparer, attached, len(content))
    ready = app.state.csv_uploads.get(project_id, attached.id)
    assert ready.json_status == "ready"
    # Made a source by the API's path, as the operator's file-import source makes it.
    made = create_file_source(
        app.state.sources,
        app.state.csv_import_starter,
        app.state.csv_uploads,
        app.state.artifacts,
        project_id=project_id,
        source_id="source-attached",
        name="attached",
        choices=as_previewed(ready, manifest_of(app.state.artifacts, ready)),
        created_by="operator",
    )
    assert made.kind == "file_upload"
    assert [t.table_name for t in made.config.tables] == ["people_all"]
