"""Managed JDBC connections over the API (knoria_api.connections, way B): who may find the
account's DBs and start one, the consent each change needs, saving a ready one as a source
(its config from the record), and removing it with its source and before its project.
A new DB user's password comes in the start form alone (CloudFront encrypts its field):
passed to the provisioner unread, and a value it cannot read makes nothing."""

import base64
import json
from urllib.parse import urlencode

import pytest
from mangum import Mangum

from application.projects.access import Role
from application.projects.connection_service import ConnectionRefused, ConnectionService
from application.projects.managed_connections import InMemoryManagedConnections
from core.sources.managed_connection import (
    Database,
    Network,
    Route,
    SecretCandidate,
    Subnet,
)

DB = Database(
    engine="postgresql",
    kind="aurora",
    identifier="dvd",
    host="dvd.cluster.example",
    port=5432,
    database="dvd",
    security_groups=["sg-db"],
    network=Network(
        vpc="vpc-1",
        subnets=[
            Subnet(
                id="subnet-a",
                cidr="10.0.2.0/24",
                availability_zone="ap-northeast-2a",
                routes=[Route(destination="0.0.0.0/0", target="nat-1")],
            )
        ],
    ),
    secrets=[
        SecretCandidate(
            arn="arn:aws:secretsmanager:r:1:secret:rds!cluster-x",
            name="rds!cluster-x",
            origin="managed",
        )
    ],
)


class Discovery:
    def databases(self):
        return [DB]


class Provisioner:
    """Makes the connection ready at once, as the provisioner function would in minutes."""

    def __init__(self, store):
        self.store, self.calls, self.unreadable = store, [], False

    def secret(self, project_id, connection_id, username, encrypted_password):
        self.calls.append(("secret", connection_id, username, encrypted_password))
        if self.unreadable:  # no value CloudFront encrypted with the install's key
            raise ConnectionRefused("password_unreadable")

    def provision(self, project_id, connection_id):
        self.calls.append(("provision", connection_id))
        c = self.store.get(project_id, connection_id)
        c.status, c.catalog, c.databases = (
            "ready",
            f"knoria_apne2_{connection_id[:8]}",
            ["public", "sales"],
        )
        c.reader_role_arn = (
            f"arn:aws:iam::123456789012:role/knoria-apne2-conn-{connection_id[:8]}-reader"
        )
        c.workgroup, c.output_location = (
            "knoria-apne2-conn",
            f"s3://knoria-apne2-conn-1/results/{project_id}/",
        )
        self.store.put(c)

    def remove(self, project_id, connection_id):
        self.calls.append(("remove", connection_id))
        self.store.delete(project_id, connection_id)


@pytest.fixture
def service(app):
    store = InMemoryManagedConnections()
    provisioner = Provisioner(store)
    app.state.connections = ConnectionService("apne2", store, Discovery(), provisioner)
    return provisioner


@pytest.fixture
def project_id(client, as_user):
    return client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]


PICKED = {
    "kind": "aurora",
    "identifier": "dvd",
    "secret_arn": "arn:aws:secretsmanager:r:1:secret:rds!cluster-x",
}
NEW_USER = {"kind": "aurora", "identifier": "dvd", "new_secret": {"username": "reader"}}
# A stand-in for the field as CloudFront encrypted it (base64): the API passes it on unread.
CIPHER = "AgV4dGhlK2ZpZWxk/2VuY3J5cHRlZA=="


def form(picked: dict, password: str | None = None) -> dict[str, str]:
    """The start form as the screen sends it: the choice as JSON, and a new user's password
    in the field CloudFront encrypts."""
    return {"picked": json.dumps(picked)} | ({} if password is None else {"password": password})


def consents(client, project_id, as_user):
    plan = client.post(
        f"/projects/{project_id}/connections/plan", json=PICKED, headers=as_user("alice")
    )
    assert plan.status_code == 200, plan.text
    return plan.json()["changes"]


def test_only_the_owner_over_all_data_finds_the_dbs_and_starts_one(
    client, app, project_id, as_user, service
):
    app.state.projects.add_member(project_id, "eddie", Role.EDITOR)
    assert (
        client.get(f"/projects/{project_id}/connections/discover", headers=as_user("alice")).json()[
            "databases"
        ][0]["identifier"]
        == "dvd"
    )
    for path, sent in (
        ("/discover", None),
        ("/plan", {"json": PICKED}),
        ("/start", {"data": form(PICKED)}),
    ):
        method = client.get if sent is None else client.post
        assert (
            method(
                f"/projects/{project_id}/connections{path}",
                headers=as_user("eddie"),
                **(sent or {}),
            ).status_code
            == 403
        )
    assert service.calls == []


def test_a_change_not_agreed_is_refused_and_said_and_the_db_is_the_accounts(
    client, project_id, as_user, service
):
    changes = consents(client, project_id, as_user)
    assert [c["kind"] for c in changes] == ["db_rule", "secret_read"]
    refused = client.post(
        f"/projects/{project_id}/connections/start", data=form(PICKED), headers=as_user("alice")
    )
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "consent_needed"
    assert [c["kind"] for c in refused.json()["detail"]["changes"]] == ["db_rule", "secret_read"]
    unknown = client.post(
        f"/projects/{project_id}/connections/start",
        data=form({**PICKED, "identifier": "not-in-the-account", "consents": changes}),
        headers=as_user("alice"),
    )
    assert unknown.status_code == 404 and unknown.json()["detail"]["code"] == "db_not_found"
    assert service.calls == []


def start(client, project_id, as_user):
    changes = consents(client, project_id, as_user)
    started = client.post(
        f"/projects/{project_id}/connections/start",
        data=form({**PICKED, "consents": changes}),
        headers=as_user("alice"),
    )
    assert started.status_code == 202, started.text
    return started.json()


def test_a_started_connection_records_each_consent_and_is_followed_by_an_editor(
    client, app, project_id, as_user, service
):
    made = start(client, project_id, as_user)
    assert made["status"] == "ready" and made["databases"] == ["public", "sales"]
    assert [(c["change"]["kind"], c["agreed_by"]) for c in made["consents"]] == [
        ("db_rule", "alice"),
        ("secret_read", "alice"),
    ]
    assert made["db"]["host"] == "dvd.cluster.example"  # the account's, not the request's
    app.state.projects.add_member(project_id, "eddie", Role.EDITOR)
    got = client.get(f"/projects/{project_id}/connections/{made['id']}", headers=as_user("eddie"))
    assert got.status_code == 200 and got.json()["id"] == made["id"]


def new_user_form(client, project_id, as_user, password: str | None = CIPHER) -> dict:
    plan = client.post(
        f"/projects/{project_id}/connections/plan", json=NEW_USER, headers=as_user("alice")
    )
    assert plan.status_code == 200 and [c["kind"] for c in plan.json()["changes"]] == ["db_rule"]
    return form({**NEW_USER, "consents": plan.json()["changes"]}, password)


def test_a_new_db_user_is_made_a_secret_first_and_asks_no_secret_consent(
    client, project_id, as_user, service
):
    made = client.post(
        f"/projects/{project_id}/connections/start",
        data=new_user_form(client, project_id, as_user),
        headers=as_user("alice"),
    ).json()
    # The field goes to the provisioner as it came (CloudFront's ciphertext), read by none here.
    assert service.calls[:2] == [
        ("secret", made["id"], "reader", CIPHER),
        ("provision", made["id"]),
    ]
    assert CIPHER not in str(made)


def test_a_password_the_provisioner_cannot_read_makes_nothing_and_says_so(
    client, app, project_id, as_user, service
):
    service.unreadable = True  # e.g. sent past CloudFront, so never encrypted
    refused = client.post(
        f"/projects/{project_id}/connections/start",
        data=new_user_form(client, project_id, as_user, password="hunter2"),
        headers=as_user("alice"),
    )
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "password_unreadable"
    assert [call[0] for call in service.calls] == ["secret"]  # nothing provisioned
    assert app.state.connections.list(project_id) == []  # and no record left
    assert "hunter2" not in refused.text


def test_the_password_comes_in_the_start_form_alone_never_in_json(
    client, project_id, as_user, service
):
    agreed = json.loads(new_user_form(client, project_id, as_user, password=None)["picked"])
    body = {**agreed, "new_secret": {"username": "reader", "password": "pw"}}
    # The JSON start of before is gone, and the start takes no JSON body: CloudFront
    # encrypts a form's field alone, and refuses any other body on this path.
    gone = client.post(f"/projects/{project_id}/connections", json=body, headers=as_user("alice"))
    assert gone.status_code == 405
    not_a_form = client.post(
        f"/projects/{project_id}/connections/start", json=body, headers=as_user("alice")
    )
    assert not_a_form.status_code == 422
    # A password said in the choice is not read: without the form's field there is none.
    refused = client.post(
        f"/projects/{project_id}/connections/start", data=form(body), headers=as_user("alice")
    )
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "no_secret"
    assert service.calls == []


@pytest.mark.parametrize("encoded", [True, False])
def test_the_start_form_is_read_through_api_gateway_its_body_base64_or_not(
    app, client, project_id, as_user, service, encoded
):
    body = urlencode(new_user_form(client, project_id, as_user))
    path = f"/api/projects/{project_id}/connections/start"
    event = {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "rawQueryString": "",
        "headers": {
            "host": "example.com",
            "content-type": "application/x-www-form-urlencoded",
            **as_user("alice"),
        },
        "requestContext": {
            "http": {"method": "POST", "path": path, "protocol": "HTTP/1.1", "sourceIp": "1.1.1.1"},
            "stage": "$default",
        },
        "body": base64.b64encode(body.encode()).decode() if encoded else body,
        "isBase64Encoded": encoded,
    }
    # As lambda_handler wraps the app.
    response = Mangum(app, lifespan="off", api_gateway_base_path="/api")(event, None)
    assert response["statusCode"] == 202, response["body"]
    made = json.loads(response["body"])
    assert service.calls[:2] == [
        ("secret", made["id"], "reader", CIPHER),
        ("provision", made["id"]),
    ]


def test_saved_as_a_source_its_config_is_the_records_and_it_goes_with_the_source(
    client, app, project_id, as_user, service
):
    made = start(client, project_id, as_user)
    asked = {
        "name": "DVD",
        "managed_connection": made["id"],
        # What a request says of how it is reached is not read: the record's is.
        "config": {
            "role_arn": "arn:aws:iam::123456789012:role/Other",
            "region": "ap-northeast-2",
            "databases": ["public"],
            "workgroup": "primary",
            "output_location": "s3://elsewhere/",
        },
    }
    source = client.post(f"/projects/{project_id}/sources", json=asked, headers=as_user("alice"))
    assert source.status_code == 201, source.text
    config = source.json()["config"]
    assert config["role_arn"] == made["reader_role_arn"]
    assert config["catalog"] == made["catalog"] and config["connection"] == "jdbc"
    assert (
        config["workgroup"] == "knoria-apne2-conn"
        and config["output_location"] == made["output_location"]
    )
    # Not removable on its own while a source reads it; removed with the source.
    kept = client.delete(
        f"/projects/{project_id}/connections/{made['id']}", headers=as_user("alice")
    )
    assert kept.status_code == 409 and kept.json()["detail"]["code"] == "in_use"
    gone = client.delete(
        f"/projects/{project_id}/sources/{source.json()['id']}", headers=as_user("alice")
    )
    assert gone.status_code == 204
    assert ("remove", made["id"]) in service.calls


def test_a_schema_the_connection_does_not_list_is_refused(client, project_id, as_user, service):
    made = start(client, project_id, as_user)
    asked = {
        "name": "DVD",
        "managed_connection": made["id"],
        "config": {
            "role_arn": "arn:aws:iam::123456789012:role/x",
            "region": "ap-northeast-2",
            "databases": ["secret_schema"],
            "output_location": "s3://x/",
        },
    }
    refused = client.post(f"/projects/{project_id}/sources", json=asked, headers=as_user("alice"))
    assert refused.status_code == 400


def test_a_project_with_a_connection_left_is_not_deleted_until_it_is_removed(
    client, app, project_id, as_user, service
):
    made = start(client, project_id, as_user)
    first = client.request(
        "DELETE", f"/projects/{project_id}", json={"confirm": "p"}, headers=as_user("alice")
    )
    assert first.status_code == 409
    assert ("remove", made["id"]) in service.calls
    second = client.request(
        "DELETE", f"/projects/{project_id}", json={"confirm": "p"}, headers=as_user("alice")
    )
    assert second.status_code == 202


def test_an_install_without_the_functions_offers_no_connection(client, app, project_id, as_user):
    app.state.connections = None
    assert (
        client.get(
            f"/projects/{project_id}/connections/discover", headers=as_user("alice")
        ).status_code
        == 404
    )


def test_a_plan_needs_no_password_and_a_start_without_one_is_refused(
    client, project_id, as_user, service
):
    refused = client.post(
        f"/projects/{project_id}/connections/start",
        data=new_user_form(client, project_id, as_user, password=None),
        headers=as_user("alice"),
    )
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "no_secret"
    assert service.calls == []


def test_a_connection_making_with_no_step_moved_is_said_failed(
    client, app, project_id, as_user, service
):
    from datetime import UTC, datetime, timedelta

    service.provision = lambda project, connection: None  # its function died at start
    made = start(client, project_id, as_user)
    assert made["status"] == "provisioning"
    store = app.state.connections._connections
    record = store.get(project_id, made["id"])
    record.created_at = datetime.now(UTC) - timedelta(minutes=21)
    store.put(record)
    got = client.get(
        f"/projects/{project_id}/connections/{made['id']}", headers=as_user("alice")
    ).json()
    assert got["status"] == "failed" and got["error"] == "stalled"


def test_a_removal_that_stopped_with_something_left_is_started_again_with_the_project(
    client, app, project_id, as_user, service
):
    from datetime import UTC, datetime, timedelta

    made = start(client, project_id, as_user)
    store = app.state.connections._connections
    record = store.get(project_id, made["id"])
    # Its removal gave up on the connector's group (an ENI still held it): left deleting.
    record.status, record.error = "deleting", "remove:security_group:in_use"
    record.updated_at = datetime.now(UTC)
    store.put(record)
    service.remove = lambda project, connection: service.calls.append(("remove", connection))
    client.request(
        "DELETE", f"/projects/{project_id}", json={"confirm": "p"}, headers=as_user("alice")
    )
    assert ("remove", made["id"]) not in service.calls  # a removal may be running still
    record.created_at = record.updated_at = datetime.now(UTC) - timedelta(minutes=21)
    store.put(record)
    again = client.request(
        "DELETE", f"/projects/{project_id}", json={"confirm": "p"}, headers=as_user("alice")
    )
    assert again.status_code == 409
    assert ("remove", made["id"]) in service.calls


def test_a_listed_connection_making_with_no_step_moved_is_said_failed_as_one_got(
    client, app, project_id, as_user, service
):
    from datetime import UTC, datetime, timedelta

    service.provision = lambda project, connection: None
    made = start(client, project_id, as_user)
    store = app.state.connections._connections
    record = store.get(project_id, made["id"])
    record.created_at = datetime.now(UTC) - timedelta(minutes=21)
    store.put(record)
    listed = app.state.connections.list(project_id)
    assert [(c.status, c.error) for c in listed] == [("failed", "stalled")]
    assert app.state.connections.removable(listed[0])
