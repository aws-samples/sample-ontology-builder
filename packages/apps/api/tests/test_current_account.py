"""A current-account connection uses runtime credentials, within project-owned grants."""

from datetime import UTC, datetime
from unittest.mock import Mock

import boto3
import pytest
from moto import mock_aws
from pydantic import ValidationError

from adapters.execution.source_catalog import connect
from adapters.warehouse import source_access as warehouse_access
from adapters.warehouse.source_catalog import BotoAthenaGlueConnector
from application.projects import current_account, source_access
from application.projects.access import Role
from application.projects.source_store import Source, WarehouseCopyConfig
from application.settings import Settings
from core.sources.athena_glue import AthenaGlueAccess, AthenaGlueConfig, SourceUnreachable

REGION = "ap-northeast-2"


def config(**changes):
    return AthenaGlueConfig(
        **{
            "account_mode": "current",
            "region": REGION,
            "databases": ["dw"],
            "workgroup": "ours",
            "output_location": "s3://results/p1/",
            **changes,
        }
    )


def copy(app, project_id, name="kcopy_i1"):
    now = datetime.now(UTC)
    app.state.sources.put(
        Source(
            id="copy",
            project_id=project_id,
            name="copy",
            kind="warehouse_copy",
            config=WarehouseCopyConfig(import_id="i1", glue_database=name),
            created_at=now,
            updated_at=now,
        )
    )


def project(client, as_user, owner="alice"):
    return client.post("/projects", json={"name": owner}, headers=as_user(owner)).json()["id"]


def test_empty_role_requires_explicit_current_account():
    for body in ({}, {"role_arn": ""}, {"role_arn": " "}):
        with pytest.raises(ValidationError):
            AthenaGlueAccess(region=REGION, **body)
    assert AthenaGlueAccess(account_mode="current", region=REGION).role_arn == ""
    with pytest.raises(ValidationError):
        config(role_arn="arn:aws:iam::123456789012:role/Other")


def test_only_owned_copies_are_granted_and_grants_are_not_transitive(app, client, as_user):
    origin = project(client, as_user)
    destination = project(client, as_user)
    other = project(client, as_user, "bob")
    copy(app, origin)
    copy(app, other, "kcopy_secret")
    app.state.projects.add_member(other, "alice", Role.EDITOR)
    assert current_account.databases(destination, app.state.projects, app.state.sources) == [
        "kcopy_i1"
    ]
    app.state.projects.add_member(origin, "bob", Role.VIEWER)
    assert current_account.databases(other, app.state.projects, app.state.sources) == [
        "kcopy_secret"
    ]
    app.state.projects.close(origin)
    assert current_account.databases(destination, app.state.projects, app.state.sources) == []


def test_current_connection_cannot_forge_database_or_output(app, client, as_user):
    owned = project(client, as_user)
    copy(app, project(client, as_user))
    app.state.connection_settings.copies_bucket = "copies"
    granted = config(
        databases=["kcopy_i1"],
        workgroup="knoria-copy",
        output_location=current_account.output(app.state.connection_settings, owned),
    )
    for change in (
        {"databases": ["kcopy_secret"]},
        {"output_location": "s3://elsewhere/"},
        {"workgroup": "primary"},
        {"catalog": "ungranted"},
    ):
        response = client.post(
            f"/projects/{owned}/sources",
            headers=as_user("alice"),
            json={
                "name": "current",
                "config": {**granted.model_dump(), **change},
            },
        )
        assert response.status_code == 422, response.text
    response = client.post(
        f"/projects/{owned}/sources",
        headers=as_user("alice"),
        json={
            "name": "current",
            "config": granted.model_dump(),
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["config"]["account_mode"] == "current"
    app.state.projects.add_member(owned, "viewer", Role.VIEWER)
    listed = client.get(f"/projects/{owned}/sources", headers=as_user("viewer"))
    assert listed.status_code == 200
    current = next(s for s in listed.json()["sources"] if s["kind"] == "athena_glue")
    assert current["config"]["region"] == ""
    assert current["config"]["output_location"] == ""


def test_current_list_returns_server_targets_and_refuses_other_owners(app, client, as_user):
    owned = project(client, as_user)
    copy(app, owned)
    app.state.connection_settings.copies_bucket = "copies"
    access = {"account_mode": "current", "region": REGION}
    response = client.post(
        f"/projects/{owned}/sources/athena-glue/databases", headers=as_user("alice"), json=access
    )
    assert response.status_code == 200, response.text
    assert response.json()["workgroup"] == "knoria-copy"
    assert owned in response.json()["output_location"]
    other = project(client, as_user, "bob")
    denied = client.post(
        f"/projects/{other}/sources/athena-glue/databases", headers=as_user("bob"), json=access
    )
    assert denied.status_code == 422


@pytest.mark.parametrize(
    "catalog,table_bucket", [("", ""), ("", "lake"), ("postgres", ""), ("custom", "")]
)
def test_all_catalog_types_capture_without_assume_role(monkeypatch, catalog, table_bucket):
    granted = config(catalog=catalog, table_bucket=table_bucket)
    settings = Settings(auth_mode="dev", current_account_connections={"p1": [granted]})
    connector = BotoAthenaGlueConnector(current_databases=lambda _: [], settings=settings)
    sessions = []
    session = Mock()
    session.client.return_value.get_caller_identity.return_value = {"Account": "123456789012"}
    session.client.return_value.get_paginator.return_value.paginate.return_value = []
    monkeypatch.setattr(
        "adapters.warehouse.source_catalog.boto3.Session",
        lambda **kwargs: sessions.append(kwargs) or session,
    )
    access = AthenaGlueAccess(**granted.model_dump())
    assert connector.list_databases(access, "p1") == ["dw"]
    result = connect(
        connector, {"op": "capture", "project_id": "p1", "config": granted.model_dump()}
    )
    assert result["result"]["databases"] == ["dw"]
    session.client.return_value.assume_role.assert_not_called()
    if table_bucket:
        assert session.client.return_value.get_paginator.return_value.paginate.call_args.kwargs == {
            "DatabaseName": "dw",
            "CatalogId": "123456789012:s3tablescatalog/lake",
        }
    elif catalog:
        assert session.client.return_value.get_paginator.return_value.paginate.call_args.kwargs == {
            "CatalogName": catalog,
            "DatabaseName": "dw",
        }
    # No account-wide database enumeration, and forged selection is refused before AWS.
    session.reset_mock()
    with pytest.raises(SourceUnreachable):
        connector.capture(
            config(catalog=catalog, table_bucket=table_bucket, databases=["secret"]), "p1"
        )
    session.client.assert_not_called()
    assert all(s in ({}, {"region_name": REGION}) for s in sessions)


def test_actual_glue_capture_uses_local_session(monkeypatch):
    with mock_aws():
        glue = boto3.client("glue", region_name=REGION)
        glue.create_database(DatabaseInput={"Name": "dw"})
        glue.create_table(
            DatabaseName="dw",
            TableInput={
                "Name": "sales",
                "StorageDescriptor": {
                    "Columns": [{"Name": "amount", "Type": "double"}],
                    "Location": "s3://lake/sales/",
                },
            },
        )
        granted = config()
        connector = BotoAthenaGlueConnector(
            current_databases=lambda _: [],
            settings=Settings(
                auth_mode="dev",
                current_account_connections={"p1": [granted]},
            ),
        )
        monkeypatch.setattr(
            "adapters.warehouse.source_catalog.athena_glue.assume", Mock(side_effect=AssertionError)
        )
        assert connector.capture(granted, "p1").tables[0].qualified_name == "dw.sales"


def test_current_query_session_preserves_region_and_target(monkeypatch):
    now = datetime.now(UTC)
    source = Source(
        id="s",
        project_id="p1",
        kind="athena_glue",
        name="ours",
        config=config(),
        created_at=now,
        updated_at=now,
    )
    session = Mock(return_value="local-session")
    monkeypatch.setattr(warehouse_access.boto3, "Session", session)
    assert warehouse_access.session_for(source) == "local-session"
    session.assert_called_once_with(region_name=REGION)
    target = source_access.target_for(source, Settings(auth_mode="dev"))
    assert target.workgroup == "ours" and target.output_location == "s3://results/p1/"


def test_current_scope_passes_policy_to_internal_reader_without_external_id(monkeypatch):
    now = datetime.now(UTC)
    source = Source(
        id="s",
        project_id="p1",
        kind="athena_glue",
        name="ours",
        config=config(),
        created_at=now,
        updated_at=now,
    )
    settings = Settings(
        auth_mode="dev",
        current_account_scoped_reader_role_arn="arn:aws:iam::123456789012:role/Reader",
    )
    monkeypatch.setattr(warehouse_access, "get_settings", lambda: settings)
    sts = Mock()
    sts.assume_role.return_value = {
        "Credentials": {
            "AccessKeyId": "key",
            "SecretAccessKey": "secret",
            "SessionToken": "token",
        }
    }
    monkeypatch.setattr(warehouse_access.boto3, "client", Mock(return_value=sts))
    session = Mock(return_value="scoped-session")
    monkeypatch.setattr(warehouse_access.boto3, "Session", session)
    assert warehouse_access.session_for(source, '{"Statement": []}') == "scoped-session"
    request = sts.assume_role.call_args.kwargs
    assert request["RoleArn"] == settings.current_account_scoped_reader_role_arn
    assert request["Policy"] == '{"Statement": []}'
    assert "ExternalId" not in request
    assert session.call_args.kwargs["region_name"] == REGION


def test_scoped_editor_cannot_list_current_account_metadata(app, client, as_user):
    from core.query.firewall import DataScope

    owned = project(client, as_user)
    copy(app, owned)
    app.state.connection_settings.copies_bucket = "copies"
    app.state.projects.add_member(owned, "editor", Role.EDITOR)
    app.state.projects.set_scope(owned, "editor", DataScope(tables=frozenset({"kcopy_i1.sales"})))
    response = client.post(
        f"/projects/{owned}/sources/athena-glue/databases",
        json={
            "account_mode": "current",
            "region": REGION,
        },
        headers=as_user("editor"),
    )
    assert response.status_code == 403


def test_a_copy_already_connected_in_this_project_is_not_duplicated(app, client, as_user):
    owned = project(client, as_user)
    copy(app, owned)
    app.state.connection_settings.copies_bucket = "copies"
    response = client.post(
        f"/projects/{owned}/sources",
        headers=as_user("alice"),
        json={
            "name": "duplicate",
            "config": config(
                databases=["kcopy_i1"],
                workgroup="knoria-copy",
                output_location=current_account.output(app.state.connection_settings, owned),
            ).model_dump(),
        },
    )
    assert response.status_code == 409
