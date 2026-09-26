from datetime import UTC, datetime

import boto3
import pytest
from moto import mock_aws

from knoria_api.access import Role
from knoria_api.project_deletion import DynamoRecords, S3Prefixes, glue_dropper
from knoria_api.repository import DynamoProjectRepository, Project

TABLE = "knoria-test"


def test_the_owner_deletes_a_project_by_its_name_and_it_leaves_every_list(client, as_user):
    project = client.post("/projects", json={"name": "게임 DW"}, headers=as_user("alice")).json()
    client.app.state.projects.add_member(project["id"], "bob", Role.EDITOR)
    url = f"/projects/{project['id']}"

    refused = client.request("DELETE", url, json={"confirm": "게임 DW"}, headers=as_user("bob"))
    assert refused.status_code == 403
    wrong = client.request("DELETE", url, json={"confirm": "게임"}, headers=as_user("alice"))
    assert wrong.status_code == 422

    deleted = client.request("DELETE", url, json={"confirm": " 게임 DW "}, headers=as_user("alice"))
    assert deleted.status_code == 202
    for who in ("alice", "bob"):
        assert client.get("/projects", headers=as_user(who)).json() == {"projects": []}
    assert client.get(url, headers=as_user("alice")).status_code == 404


def test_a_project_still_analysing_a_document_is_not_deleted(client, as_user):
    from knoria_core.documents.model import Document

    project = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()
    client.app.state.documents.put(
        Document(
            id="d1",
            project_id=project["id"],
            name="memo.md",
            media_type="text/markdown",
            uploaded_by="alice",
            uploaded_at=datetime.now(UTC),
            status="processing",
        )
    )
    busy = client.request(
        "DELETE", f"/projects/{project['id']}", json={"confirm": "p"}, headers=as_user("alice")
    )
    assert busy.status_code == 409 and "memo.md" in busy.json()["detail"]


@pytest.fixture
def aws(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    for name in ("AWS_PROFILE", "AWS_REGION"):
        monkeypatch.delenv(name, raising=False)
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName=TABLE,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK", "GSI1PK", "GSI1SK")
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "GSI1",
                    "KeySchema": [
                        {"AttributeName": "GSI1PK", "KeyType": "HASH"},
                        {"AttributeName": "GSI1SK", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
        )
        yield


def project(i: int) -> Project:
    now = datetime(2026, 9, 25, tzinfo=UTC)
    return Project(id=f"project-{i}", name=f"p{i}", description="", created_at=now, updated_at=now)


def test_erasing_takes_every_record_file_and_database_of_that_project_and_nothing_else(aws):
    repo = DynamoProjectRepository(TABLE)
    table = boto3.resource("dynamodb").Table(TABLE)
    for i in (1, 2):
        repo.create(project(i), "alice")
        for sk in ("SOURCE#s1", "KNOWLEDGE#v000001", "QUESTION#q1", "CHAT#c1"):
            table.put_item(Item={"PK": f"PROJECT#project-{i}", "SK": sk})
    repo.add_member("project-1", "bob", Role.VIEWER)

    repo.close("project-1")
    assert [p.id for p, _ in repo.list_for("alice")] == ["project-2"]
    assert repo.list_for("bob") == []
    DynamoRecords(TABLE).erase("project-1")
    left = {i["PK"] for i in table.scan()["Items"]}
    assert left == {"PROJECT#project-2"}
    assert repo.get("project-2") is not None

    s3 = boto3.client("s3")
    s3.create_bucket(
        Bucket="artifacts", CreateBucketConfiguration={"LocationConstraint": "ap-northeast-2"}
    )
    for key in ("projects/project-1/knowledge/v1/snapshot.json", "projects/project-10/x.json"):
        s3.put_object(Bucket="artifacts", Key=key, Body=b"{}")
    S3Prefixes("artifacts").delete_prefix("projects/project-1/")
    kept = [o["Key"] for o in s3.list_objects_v2(Bucket="artifacts")["Contents"]]
    assert kept == ["projects/project-10/x.json"]

    glue = boto3.client("glue")
    glue.create_database(DatabaseInput={"Name": "knoria_source_1"})
    glue.create_table(DatabaseName="knoria_source_1", TableInput={"Name": "sales"})
    drop = glue_dropper()
    drop("knoria_source_1")
    drop("knoria_source_1")  # a run that stopped runs again
    assert glue.get_databases()["DatabaseList"] == []


def test_the_graph_loader_drops_every_graph_of_a_deleted_project(monkeypatch):
    from knoria_api.workers import graph_loader

    sent: list[str] = []
    graphs = [
        "urn:knoria:p1:graph/ontology/v0003",
        "urn:knoria:p1:graph/mapping/v0003",
        "urn:knoria:p1:graph/document/d1/v0002",
    ]
    monkeypatch.setenv("KNORIA_GRAPH_ENDPOINT", "https://graph")
    monkeypatch.setenv("KNORIA_AUTH_MODE", "dev")
    monkeypatch.setattr(graph_loader.graph, "update", lambda endpoint, update: sent.append(update))
    monkeypatch.setattr(
        graph_loader.graph,
        "select",
        lambda endpoint, query, timeout=20: [{"g": {"value": g}} for g in graphs],
    )
    monkeypatch.setattr(graph_loader, "DynamoKnowledgeRepository", lambda table: None)
    monkeypatch.setattr(graph_loader, "S3ArtifactStore", lambda bucket: None)
    graph_loader.get_settings.cache_clear()
    found = graph_loader.handler({"project_id": "p1", "drop": ["d1"]}, None)
    assert found == {"dropped": 3}
    assert sent == [f"DROP SILENT GRAPH <{g}>" for g in graphs]


def test_a_new_version_is_loaded_whole_before_the_ones_it_replaces_are_dropped(monkeypatch):
    from knoria_api.workers import graph_loader

    sent: list[str] = []
    monkeypatch.setattr(graph_loader.graph, "update", lambda endpoint, update: sent.append(update))
    monkeypatch.setattr(
        graph_loader.graph,
        "select",
        lambda endpoint, query, timeout=20: [
            {"g": {"value": g}}
            for g in (
                "urn:knoria:p1:graph/document/d1",  # loaded before graphs had versions
                "urn:knoria:p1:graph/document/d1/v0001",
                "urn:knoria:p1:graph/document/d1/v0002",
                "urn:knoria:p1:graph/document/d10/v0001",  # another document
            )
        ],
    )
    turtle = "<urn:knoria:p1:document/d1> a <urn:knoria:vocab#Document> ."
    name = "urn:knoria:p1:graph/document/d1/v0002"
    assert graph_loader.load("graph", name, turtle) == 1
    dropped = graph_loader.drop_others("graph", "urn:knoria:p1:graph/document/d1", {name})
    assert dropped == ["urn:knoria:p1:graph/document/d1", "urn:knoria:p1:graph/document/d1/v0001"]
    inserted = next(i for i, u in enumerate(sent) if u.startswith("INSERT DATA"))
    first_old_drop = sent.index("DROP SILENT GRAPH <urn:knoria:p1:graph/document/d1>")
    assert inserted < first_old_drop
