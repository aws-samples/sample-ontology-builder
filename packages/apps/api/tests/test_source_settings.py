"""A source's settings: what one analysis of it may scan, set by the project's owners."""

import json

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.source_store import DynamoSourceRepository
from application.projects.access import Role
from application.projects.source_store import Source

GIB = 1024**3
TIB = 1024**4
CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/SampleDataAccess",
    "region": "ap-northeast-2",
    "databases": ["sample_dw"],
    "workgroup": "primary",
    "output_location": "s3://sample-results/athena/",
}
SAMPLE_CSV = b"item_id,amount,day\ni1,10.5,2026-01-01\ni2,7,2026-01-02\n"


@pytest.fixture
def project_id(client, as_user):
    return client.post("/projects", json={"name": "p"}, headers=as_user("olivia")).json()["id"]


@pytest.fixture
def source(client, project_id, as_user):
    return client.post(
        f"/projects/{project_id}/sources",
        json={"name": "Sample DW", "config": CONFIG},
        headers=as_user("olivia"),
    ).json()


def change(client, source, as_user, body, user="olivia"):
    return client.patch(
        f"/projects/{source['project_id']}/sources/{source['id']}/settings",
        json=body,
        headers=as_user(user),
    )


def read(client, source, as_user, user="olivia"):
    return client.get(
        f"/projects/{source['project_id']}/sources/{source['id']}", headers=as_user(user)
    ).json()


def start(client, source, as_user):
    return client.post(
        f"/projects/{source['project_id']}/sources/{source['id']}/analyses",
        headers=as_user("olivia"),
    )


def test_a_source_reads_the_default_budget_until_one_is_set(client, source, as_user, settings):
    assert source["created_by"] == "olivia"
    assert source["analysis_budget_bytes"] is None
    assert read(client, source, as_user)["analysis_budget"] == {
        "bytes": settings.analysis_budget_bytes,
        "is_default": True,
        "default_bytes": settings.analysis_budget_bytes,
        "min_bytes": 10 * GIB,
        "max_bytes": 10 * TIB,
    }


def test_the_owner_sets_the_budget_and_who_and_when_is_kept(client, source, as_user):
    changed = change(client, source, as_user, {"analysis_budget_bytes": 2 * TIB})

    assert changed.status_code == 200
    stored = read(client, source, as_user)
    assert stored["analysis_budget_bytes"] == 2 * TIB
    assert stored["analysis_budget"]["bytes"] == 2 * TIB
    assert stored["analysis_budget"]["is_default"] is False
    assert stored["settings_changed_by"] == "olivia"
    assert stored["settings_changed_at"] is not None
    # A setting is no change to what the source reads: its capture's time stays.
    assert stored["updated_at"] == source["updated_at"]
    listed = client.get(
        f"/projects/{source['project_id']}/sources", headers=as_user("olivia")
    ).json()["sources"]
    assert listed[0]["analysis_budget"]["bytes"] == 2 * TIB


def test_null_sets_the_default_again_and_a_field_left_out_stays(client, source, as_user, settings):
    change(client, source, as_user, {"analysis_budget_bytes": 500 * GIB})

    assert change(client, source, as_user, {}).json()["analysis_budget_bytes"] == 500 * GIB
    reset = change(client, source, as_user, {"analysis_budget_bytes": None}).json()
    assert reset["analysis_budget_bytes"] is None
    assert reset["analysis_budget"]["bytes"] == settings.analysis_budget_bytes
    assert reset["analysis_budget"]["is_default"] is True


@pytest.mark.parametrize("value", [10 * GIB, 10 * TIB])
def test_the_range_s_ends_are_allowed(client, source, as_user, value):
    assert change(client, source, as_user, {"analysis_budget_bytes": value}).status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {"analysis_budget_bytes": 10 * GIB - 1},
        {"analysis_budget_bytes": 10 * TIB + 1},
        {"analysis_budget_bytes": 0},
        {"analysis_budget_bytes": "1TiB"},
        {"something_else": 1},
    ],
)
def test_a_budget_out_of_range_or_an_unknown_setting_is_a_422(client, source, as_user, body):
    assert change(client, source, as_user, body).status_code == 422
    assert read(client, source, as_user)["analysis_budget_bytes"] is None


@pytest.mark.parametrize(("role", "status"), [(Role.EDITOR, 403), (Role.VIEWER, 403)])
def test_only_owners_change_settings(app, client, source, as_user, role, status):
    app.state.projects.add_member(source["project_id"], "erin", role)

    assert change(client, source, as_user, {"analysis_budget_bytes": TIB}, "erin").status_code == (
        status
    )
    # They read it all the same.
    assert read(client, source, as_user, "erin")["analysis_budget"]["is_default"] is True


def test_a_non_member_is_told_the_project_is_not_there(client, source, as_user):
    response = change(client, source, as_user, {"analysis_budget_bytes": TIB}, "nobody")
    assert response.status_code == 404


def test_an_unknown_source_is_a_404(client, project_id, as_user):
    response = client.patch(
        f"/projects/{project_id}/sources/source-x/settings",
        json={"analysis_budget_bytes": TIB},
        headers=as_user("olivia"),
    )
    assert response.status_code == 404


def test_an_analysis_scans_within_the_source_s_budget(client, source, as_user, settings):
    first = start(client, source, as_user).json()
    assert first["budget_bytes"] == settings.analysis_budget_bytes

    change(client, source, as_user, {"analysis_budget_bytes": 300 * GIB})
    assert start(client, source, as_user).json()["budget_bytes"] == 300 * GIB


def test_a_source_importing_files_keeps_its_settings_until_it_is_done(app, client, source, as_user):
    stored = app.state.sources.get(source["project_id"], source["id"])
    app.state.sources.put(stored.model_copy(update={"status": "importing"}))

    assert change(client, source, as_user, {"analysis_budget_bytes": TIB}).status_code == 409


def test_a_csv_source_s_import_starts_its_analysis_within_the_source_s_budget(
    app, client, warehouse, project_id, as_user
):
    def files(name):
        """`name` uploaded and previewed: the table it is to become."""
        [ticket] = client.post(
            f"/projects/{project_id}/csv-uploads", json={"files": [name]}, headers=as_user("olivia")
        ).json()["uploads"]
        warehouse.objects[ticket["url"].removeprefix("https://upload.test/")] = SAMPLE_CSV
        preview = client.post(
            f"/projects/{project_id}/csv-uploads/{ticket['upload_id']}/preview",
            headers=as_user("olivia"),
        ).json()
        return [{"upload_id": preview["upload_id"], "spec": preview["spec"]}]

    made = client.post(
        f"/projects/{project_id}/csv-sources",
        json={"name": "Sample CSV", "tables": files("sales.csv")},
        headers=as_user("olivia"),
    ).json()
    change(client, made, as_user, {"analysis_budget_bytes": 50 * GIB})
    added = client.post(
        f"/projects/{project_id}/sources/{made['id']}/csv-tables",
        json={"tables": files("more.csv")},
        headers=as_user("olivia"),
    )

    assert added.status_code == 202
    # The import's own analysis, after the one the source started with.
    budgets = [
        r.budget_bytes
        for r in sorted(app.state.analyses.list(project_id, made["id"]), key=lambda r: r.started_at)
    ]
    assert budgets[-1] == 50 * GIB
    assert len(budgets) == 2


def test_a_source_stored_before_its_settings_existed_reads_as_the_default(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="sample-sources",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        # The record as it was written before: none of the settings' fields.
        old = {
            "id": "source-old",
            "project_id": "p",
            "kind": "athena_glue",
            "name": "Sample DW",
            "config": CONFIG,
            "status": "ready",
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-01T00:00:00Z",
            "capture": None,
            "last_error": "",
        }
        boto3.resource("dynamodb").Table("sample-sources").put_item(
            Item={"PK": "PROJECT#p", "SK": "SOURCE#source-old", "source": json.dumps(old)}
        )

        found = DynamoSourceRepository("sample-sources").get("p", "source-old")

    assert isinstance(found, Source)
    assert found.analysis_budget_bytes is None
    assert found.analysis_budget_or(TIB) == TIB
    assert (found.created_by, found.settings_changed_by, found.settings_changed_at) == (
        "",
        "",
        None,
    )


@pytest.mark.parametrize("connection", ["glue", "s3tables", "jdbc", "connector", "current"])
def test_connection_budget_is_saved_before_the_initial_analysis(
    app, client, project_id, as_user, connection
):
    from core.sources.athena_glue import AthenaGlueConfig

    config = {**CONFIG, "connection": connection if connection != "current" else "glue"}
    if connection == "s3tables":
        config["table_bucket"] = "sample-tables"
    if connection in ("jdbc", "connector"):
        config["catalog"] = "sample_catalog"
    if connection == "current":
        config.update(account_mode="current", role_arn="")
        app.state.connection_settings.current_account_connections[project_id] = [
            AthenaGlueConfig(**config)
        ]
    response = client.post(
        f"/projects/{project_id}/sources",
        json={"name": "Budgeted source", "config": config, "analysis_budget_bytes": 300 * GIB},
        headers=as_user("olivia"),
    )
    assert response.status_code == 201, response.text
    made = response.json()
    assert made["analysis_budget_bytes"] == 300 * GIB
    assert made["analysis_budget"]["bytes"] == 300 * GIB
    assert made["analysis_budget"]["is_default"] is False
    assert made["settings_changed_by"] == "olivia"
    [run] = app.state.analyses.list(project_id, made["id"])
    assert run.budget_bytes == 300 * GIB


@pytest.mark.parametrize("body", [{}, {"analysis_budget_bytes": None}])
def test_connection_without_custom_budget_uses_deployment_default(
    app, client, project_id, as_user, body
):
    app.state.analysis_budget_bytes = 2 * TIB
    made = client.post(
        f"/projects/{project_id}/sources",
        json={"name": "Default budget", "config": CONFIG, **body},
        headers=as_user("olivia"),
    ).json()
    assert made["analysis_budget_bytes"] is None
    assert made["analysis_budget"]["bytes"] == 2 * TIB
    [run] = app.state.analyses.list(project_id, made["id"])
    assert run.budget_bytes == 2 * TIB


@pytest.mark.parametrize("budget", [0, 10 * GIB - 1, 10 * TIB + 1])
def test_connection_budget_uses_the_same_limits_as_settings(
    app, client, project_id, as_user, connector, budget
):
    response = client.post(
        f"/projects/{project_id}/sources",
        json={"name": "Bad budget", "config": CONFIG, "analysis_budget_bytes": budget},
        headers=as_user("olivia"),
    )
    assert response.status_code == 422
    assert connector.sessions == []
    assert app.state.sources.list(project_id) == []


def test_editor_sees_default_budget_but_cannot_override_it_when_connecting(
    app, client, project_id, as_user, connector
):
    app.state.projects.add_member(project_id, "editor", Role.EDITOR)
    defaults = client.post(
        f"/projects/{project_id}/sources/athena-glue/databases",
        json={"role_arn": CONFIG["role_arn"], "region": CONFIG["region"]},
        headers=as_user("editor"),
    ).json()
    assert defaults["can_manage_budget"] is False
    assert defaults["analysis_budget"]["default_bytes"] == app.state.analysis_budget_bytes
    connector.sessions.clear()
    response = client.post(
        f"/projects/{project_id}/sources",
        json={"name": "Unauthorized budget", "config": CONFIG, "analysis_budget_bytes": 100 * GIB},
        headers=as_user("editor"),
    )
    assert response.status_code == 403
    assert connector.sessions == []
    assert app.state.sources.list(project_id) == []
    default_source = client.post(
        f"/projects/{project_id}/sources",
        json={"name": "Default budget", "config": CONFIG},
        headers=as_user("editor"),
    )
    assert default_source.status_code == 201
    assert default_source.json()["analysis_budget_bytes"] is None
