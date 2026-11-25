import re
from datetime import UTC, datetime
from types import SimpleNamespace

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.leftovers import Deleter, Stores, discover, render
from adapters.persistence.project_deletion import DynamoRecords, S3Prefixes
from adapters.persistence.repository import DynamoProjectRepository
from adapters.warehouse.project_deletion import glue_dropper
from application.projects.access import Role
from application.projects.project_deletion import Execution, Place, project_places
from application.projects.repository import Project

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
    from core.documents.model import Document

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


def test_project_erasure_includes_all_graph_partitions_but_preserves_other_projects(aws):
    from application.knowledge.project_graph_store import BUCKETS

    table = boto3.resource("dynamodb").Table(TABLE)
    for project_id in ("project-1", "project-2"):
        for bucket in range(BUCKETS):
            for key in ("HEAD#doc", "WORK#doc"):
                table.put_item(Item={"PK": f"PROJECT_GRAPH#{project_id}#{bucket:02d}", "SK": key})
    assert DynamoRecords(TABLE).erase("project-1") == BUCKETS * 2
    rows = table.scan()["Items"]
    assert len(rows) == BUCKETS * 2 + 1
    assert all(
        row["PK"].startswith("PROJECT_GRAPH#project-2#")
        or (row["PK"], row["SK"]) == ("PROJECT#project-1", "ERASED")
        for row in rows
    )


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
    # Of the erased project, its tombstone alone (project_deletion.ERASED).
    left = {(i["PK"], i["SK"]) for i in table.scan()["Items"] if i["PK"] == "PROJECT#project-1"}
    assert left == {("PROJECT#project-1", "ERASED")}
    assert {i["PK"] for i in table.scan()["Items"]} == {"PROJECT#project-1", "PROJECT#project-2"}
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


class Listed:
    def __init__(self, names=()):
        self.listed = list(names)

    def add(self, project_id, names):
        self.listed += [n for n in names if n not in self.listed]

    def names(self, project_id, under=""):
        return [n for n in self.listed if n.startswith(under)]


def neptune(held: set[str], asked: list[str], sent: list[str]):
    """A select answering those its VALUES name that are held; an update dropping."""

    def select(endpoint, query, timeout=20):
        asked.append(query)
        named = re.findall(r"<([^>]+)>", query.split("VALUES", 1)[1]) if "VALUES" in query else []
        return [{"g": {"value": n}} for n in named if n in held]

    def update(endpoint, update):
        sent.append(update)
        held.difference_update(re.findall(r"DROP SILENT GRAPH <([^>]+)>", update))

    return select, update


def test_the_graph_loader_drops_every_graph_of_a_deleted_project_by_name(monkeypatch):
    """Those listed beside its records and those its records say it may have (loaded
    before graphs were listed): its versions', their modules', each document's to its
    latest; another project's stay, and Neptune is never read whole (a quad scan of the
    install ran past the query timeout and stopped the erasure, upstream 2026-11-19)."""
    from knoria_worker import graph_loader

    g = "urn:knoria:p1:graph/"
    held = {
        g + "ontology/v0003",
        g + "mapping/v0003",
        g + "module/ontology/abc",
        g + "document/d1/v0001",
        g + "document/d1/v0002",
        "urn:knoria:p10:graph/ontology/v0003",
    }
    asked: list[str] = []
    sent: list[str] = []
    select, update = neptune(held, asked, sent)
    monkeypatch.setenv("KNORIA_GRAPH_ENDPOINT", "https://graph")
    monkeypatch.setenv("KNORIA_AUTH_MODE", "dev")
    monkeypatch.setattr(graph_loader.graph, "select", select)
    monkeypatch.setattr(graph_loader.graph, "update", update)
    monkeypatch.setattr(
        graph_loader, "DynamoNamedGraphs", lambda _: Listed([g + "module/ontology/abc"])
    )
    monkeypatch.setattr(
        graph_loader,
        "DynamoKnowledgeRepository",
        lambda table: SimpleNamespace(
            list=lambda p: [SimpleNamespace(version=3, graph_manifest_key="")]
        ),
    )
    monkeypatch.setattr(graph_loader, "S3ArtifactStore", lambda bucket: None)
    graph_loader.get_settings.cache_clear()
    found = graph_loader.handler({"project_id": "p1", "drop": {"d1": 2}}, None)
    assert found == {"dropped": 5, "remaining": 0}
    assert held == {"urn:knoria:p10:graph/ontology/v0003"}
    assert not any("STRSTARTS" in q for q in asked)


def test_an_erasure_with_graphs_left_stops_before_its_files_and_records(monkeypatch):
    """The loader drops what it can in its time and says what is left: past the calls one
    erasure makes, it raises, the files and records stay for the sweep to erase again."""
    from adapters.execution import project_deletion as execution

    calls: list[dict] = []
    monkeypatch.setattr(
        execution.lambdas,
        "call",
        lambda name, body, **kw: calls.append(body) or {"dropped": 10, "remaining": 4},
    )
    drop = execution.graph_dropper("loader")
    with pytest.raises(execution.GraphsRemain, match="4 graphs left"):
        drop("p1", {"d1": 2})
    assert len(calls) == execution.GRAPH_DROP_CALLS
    assert calls[0] == {"project_id": "p1", "drop": {"d1": 2}}


def bucket(name: str, versioned: bool = True):
    s3 = boto3.client("s3")
    s3.create_bucket(
        Bucket=name, CreateBucketConfiguration={"LocationConstraint": "ap-northeast-2"}
    )
    if versioned:
        s3.put_bucket_versioning(Bucket=name, VersioningConfiguration={"Status": "Enabled"})
    return s3


def everything(name: str) -> list[tuple[str, bool]]:
    """Every version and delete marker in the bucket, as (key, is a delete marker)."""
    found = boto3.client("s3").list_object_versions(Bucket=name)
    return sorted(
        [(v["Key"], False) for v in found.get("Versions", [])]
        + [(m["Key"], True) for m in found.get("DeleteMarkers", [])]
    )


def test_a_folder_goes_with_every_version_and_delete_marker_and_a_longer_id_stays(aws):
    s3 = bucket("artifacts")
    for body in (b"1", b"22"):
        s3.put_object(Bucket="artifacts", Key="projects/project-ab/a.json", Body=body)
    s3.delete_object(Bucket="artifacts", Key="projects/project-ab/a.json")  # a marker
    s3.put_object(Bucket="artifacts", Key="projects/project-ab/b.json", Body=b"333")
    s3.put_object(Bucket="artifacts", Key="projects/project-abc/x.json", Body=b"x")
    s3.delete_object(Bucket="artifacts", Key="projects/project-abc/x.json")

    removed = S3Prefixes("artifacts").delete_prefix("projects/project-ab/")
    assert (removed.versions, removed.markers, removed.bytes) == (3, 1, 6)
    assert everything("artifacts") == [
        ("projects/project-abc/x.json", False),
        ("projects/project-abc/x.json", True),
    ]
    again = S3Prefixes("artifacts").delete_prefix("projects/project-ab/")
    assert (again.versions, again.markers) == (0, 0)
    for not_a_folder in ("projects/", "projects/project-ab", ""):
        with pytest.raises(ValueError):
            S3Prefixes("artifacts").delete_prefix(not_a_folder)


def test_a_folder_of_an_unversioned_bucket_goes_too(aws):
    s3 = bucket("documents", versioned=False)
    s3.put_object(Bucket="documents", Key="projects/project-ab/d1/original", Body=b"doc")
    s3.put_object(Bucket="documents", Key="projects/project-abc/d2/original", Body=b"doc")
    assert S3Prefixes("documents").delete_prefix("projects/project-ab/").versions == 1
    assert everything("documents") == [("projects/project-abc/d2/original", False)]


def test_a_project_id_is_a_folder_name_or_nothing_is_erased():
    from application.projects.project_deletion import checked, folder

    assert folder("projects/", "project-ab") == "projects/project-ab/"
    for bad in ("", "project-ab/", "../x", "project*", " project-ab"):
        with pytest.raises(ValueError):
            checked(bad)
    with pytest.raises(ValueError):
        folder("projects", "project-ab")


QID = [f"{n:08x}-0000-4000-8000-00000000000{n}" for n in range(1, 6)]


def test_the_eraser_refuses_an_active_project_and_erases_a_deleted_one_everywhere(aws):
    from adapters.persistence.project_deletion import SharedQueryResults
    from application.documents.document_store import InMemoryDocumentRepository
    from application.projects.project_deletion import ProjectActive, ProjectEraser
    from application.projects.source_store import InMemorySourceRepository

    repo = DynamoProjectRepository(TABLE)
    table = boto3.resource("dynamodb").Table(TABLE)
    for p in ("project-ab", "project-abc"):
        now = datetime(2026, 9, 25, tzinfo=UTC)
        repo.create(Project(id=p, name=p, description="", created_at=now, updated_at=now), "alice")
        table.put_item(Item={"PK": f"PROJECT#{p}", "SK": "QUESTION#q1"})
    s3 = bucket("artifacts")
    bucket("documents", versioned=False)
    bucket("lake")
    source = {"project-ab": "source-aaa", "project-abc": "source-bbb"}
    for p in source:
        for body in (b"v1", b"v2"):
            s3.put_object(Bucket="artifacts", Key=f"projects/{p}/knowledge/v0001", Body=body)
        s3.put_object(Bucket="documents", Key=f"projects/{p}/documents/d1/original", Body=b"d")
        s3.put_object(Bucket="lake", Key=f"uploads/{p}/upload-1/sales.csv", Body=b"a,b")
        s3.delete_object(Bucket="lake", Key=f"uploads/{p}/upload-1/sales.csv")  # expired
        s3.put_object(Bucket="lake", Key=f"csv/{p}/{source[p]}/tables/t/1/x.parquet", Body=b"p")
        s3.put_object(Bucket="lake", Key=f"athena-results/{p}/{QID[0]}.csv", Body=b"r")
    # Before results had a folder per project: ab's, abc's, one forgotten, one read both.
    shared = [f"athena-results/{q}.csv" for q in QID] + [
        f"athena-results/tables/{QID[0]}-manifest.csv"
    ]
    for key in shared:
        s3.put_object(Bucket="lake", Key=key, Body=b"r")
    executions = [
        Execution(QID[0], "SELECT * FROM knoria_source_aaa.t"),
        Execution(QID[1], 'SELECT * FROM "knoria_source_bbb"."t"'),
        Execution(QID[3], "SELECT * FROM knoria_source_aaa.t JOIN knoria_source_bbb.t"),
    ]
    glue = boto3.client("glue")
    for s in source.values():
        database = "knoria_" + s.replace("-", "_")
        glue.create_database(DatabaseInput={"Name": database})
        glue.create_table(DatabaseName=database, TableInput={"Name": "t"})

    places = project_places("artifacts", "documents", "lake", "s3://lake/athena-results/")
    lake = S3Prefixes("lake")
    eraser = ProjectEraser(
        sources=InMemorySourceRepository(),  # the records name no source: the lake does
        documents=InMemoryDocumentRepository(),
        records=DynamoRecords(TABLE),
        files=[(S3Prefixes(p.bucket), p.parent) for p in places],
        drop_database=glue_dropper(),
        lake_sources=lambda p: lake.children(f"csv/{p}/"),
        shared_results=SharedQueryResults(
            Place("lake", "athena-results/"), "lake", lambda: executions
        ),
    )
    before = {b: everything(b) for b in ("artifacts", "documents", "lake")}
    with pytest.raises(ProjectActive):
        eraser.erase("project-ab")
    assert {b: everything(b) for b in before} == before

    repo.close("project-ab")
    erased = eraser.erase("project-ab")
    assert erased[0] == "project project-ab (deleting)"
    assert "glue: knoria_source_aaa (1 tables)" in erased
    assert "query results before project folders: 2 versions, 0 delete markers, 2 bytes" in erased
    assert "files: uploads/project-ab/ 1 versions, 1 delete markers, 3 bytes" in erased
    assert erased[-1] == "records: 2"
    for name in ("artifacts", "documents", "lake"):
        assert not [k for k, _ in everything(name) if "project-ab/" in k], name
    assert [k for k, _ in everything("lake") if k.count("/") == 1] == [
        f"athena-results/{q}.csv" for q in QID[1:]
    ]
    assert len([k for k, _ in everything("artifacts") if "project-abc/" in k]) == 2
    assert [d["Name"] for d in glue.get_databases()["DatabaseList"]] == ["knoria_source_bbb"]
    assert {i["PK"] for i in table.scan()["Items"] if i["SK"] != "ERASED"} == {
        "PROJECT#project-abc"
    }
    assert [i["PK"] for i in table.scan()["Items"] if i["SK"] == "ERASED"] == ["PROJECT#project-ab"]

    again = eraser.erase("project-ab")  # a run that stopped runs again
    assert again[0] == "project project-ab (gone)" and again[-1] == "records: 0"


def test_csv_queries_write_their_results_in_the_projects_folder(monkeypatch):
    from adapters.warehouse import csv_warehouse as aws_csv
    from application.projects.source_access import target_for
    from application.projects.source_store import CsvConfig, Source
    from application.settings import Settings
    from core.analysis.athena import AthenaTarget, QueryResult

    settings = Settings(csv_query_output="s3://lake/athena-results/", auth_mode="dev")
    now = datetime(2026, 9, 25, tzinfo=UTC)
    source = Source(
        id="source-aaa",
        project_id="project-ab",
        kind="csv_upload",
        name="csv",
        config=CsvConfig(glue_database="knoria_source_aaa", tables=[]),
        created_at=now,
        updated_at=now,
    )
    assert target_for(source, settings).output_location == "s3://lake/athena-results/project-ab/"

    ran: list[AthenaTarget] = []
    monkeypatch.setattr(
        aws_csv,
        "run_query",
        lambda s, target, sql: ran.append(target) or QueryResult([], [], 0),
    )
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    warehouse = aws_csv.AwsCsvWarehouse("lake", AthenaTarget("knoria", "s3://lake/athena-results/"))
    warehouse.query("SELECT 1", "project-ab")
    assert ran[0].output_location == "s3://lake/athena-results/project-ab/"


# What deleted projects left behind: the operator's dry run, and the deletion of exactly
# what it listed.
STORES = Stores(
    account="111122223333",
    region="ap-northeast-2",
    table=TABLE,
    artifact_bucket="artifacts",
    document_bucket="documents",
    datalake_bucket="lake",
    csv_query_output="s3://lake/athena-results/",
    workgroup="knoria",
)


def listed():
    s3 = boto3.client("s3")
    places = project_places("artifacts", "documents", "lake", STORES.csv_query_output)
    return discover(
        STORES,
        places,
        Place("lake", "athena-results/"),
        s3,
        boto3.resource("dynamodb").Table(TABLE),
        boto3.client("glue"),
        [
            Execution(QID[0], "SELECT * FROM knoria_source_ccc.t"),  # the deleted one's
            Execution(QID[1], "SELECT * FROM knoria_source_aaa.t"),  # the active one's
            Execution(QID[2], "SELECT * FROM knoria_source_aaa.t JOIN knoria_source_ccc.t"),
            Execution(QID[3], "SELECT * FROM knoria_source_zzz.t"),  # nobody's database
        ],
    )


@pytest.fixture
def stores(aws):
    """project-ab active; project-abc deleted, its files hidden by delete markers;
    project-dd being deleted; project-ee erased, its tombstone alone; and data no project
    can be told from."""
    table = boto3.resource("dynamodb").Table(TABLE)
    now = datetime(2026, 9, 25, tzinfo=UTC).isoformat()
    table.put_item(Item={"PK": "PROJECT#project-ab", "SK": "META", "id": "project-ab"})
    table.put_item(Item={"PK": "PROJECT#project-ab", "SK": "SOURCE#source-aaa"})
    table.put_item(Item={"PK": "PROJECT#project-dd", "SK": "META", "deleting_at": now})
    table.put_item(Item={"PK": "PROJECT#project-dd", "SK": "QUESTION#q1"})
    # An erased project's tombstone, and nothing beside it: no leftover.
    table.put_item(Item={"PK": "PROJECT#project-ee", "SK": "ERASED", "erased_at": now})
    table.put_item(Item={"PK": "SETTINGS", "SK": "GLOBAL"})
    s3 = bucket("artifacts")
    bucket("documents", versioned=False)
    bucket("lake")
    for p in ("project-ab", "project-abc"):
        for body in (b"v1", b"v22"):
            s3.put_object(Bucket="artifacts", Key=f"projects/{p}/knowledge/v0001", Body=body)
    s3.delete_object(Bucket="artifacts", Key="projects/project-abc/knowledge/v0001")
    s3.put_object(Bucket="artifacts", Key="projects/project-dd/x.json", Body=b"x")
    s3.put_object(Bucket="artifacts", Key="projects/notes.txt", Body=b"?")
    s3.put_object(Bucket="artifacts", Key="projects/tmp/x", Body=b"?")
    s3.put_object(Bucket="documents", Key="projects/project-ab/d1/original", Body=b"d")
    s3.put_object(Bucket="lake", Key="csv/project-ab/source-aaa/tables/t/1/x", Body=b"p")
    s3.put_object(Bucket="lake", Key="csv/project-abc/source-ccc/tables/t/1/x", Body=b"p")
    s3.delete_object(Bucket="lake", Key="csv/project-abc/source-ccc/tables/t/1/x")
    s3.put_object(Bucket="lake", Key="athena-results/project-abc/q.csv", Body=b"r")
    for q in QID:  # the last one Athena no longer remembers
        s3.put_object(Bucket="lake", Key=f"athena-results/{q}.csv", Body=b"r")
    glue = boto3.client("glue")
    for database, location in (
        ("knoria_source_aaa", "s3://lake/csv/project-ab/source-aaa/tables/t/1/"),
        ("knoria_source_ccc", "s3://lake/csv/project-abc/source-ccc/tables/t/1/"),
        ("knoria_source_zzz", ""),
    ):
        glue.create_database(DatabaseInput={"Name": database})
        descriptor = {"Location": location} if location else {}
        glue.create_table(
            DatabaseName=database, TableInput={"Name": "t", "StorageDescriptor": descriptor}
        )
    return s3


def test_the_dry_run_lists_what_projects_no_longer_active_left_and_changes_nothing(stores):
    before = {b: everything(b) for b in ("artifacts", "documents", "lake")}
    manifest = listed()
    assert {b: everything(b) for b in before} == before

    found = {p["project_id"]: p for p in manifest["projects"]}
    assert sorted(found) == ["project-abc", "project-dd"]
    assert found["project-dd"]["state"] == "deleting"
    abc = found["project-abc"]
    assert abc["state"] == "gone"
    by_prefix = {f"{f['bucket']}/{f['prefix']}": f["versions"] for f in abc["files"]}
    assert sorted(by_prefix) == [
        "artifacts/projects/project-abc/",
        "lake/athena-results/project-abc/",
        "lake/csv/project-abc/",
    ]
    assert len(by_prefix["artifacts/projects/project-abc/"]) == 3  # two versions, a marker
    assert [r[0] for r in abc["results"]] == [f"athena-results/{QID[0]}.csv"]
    assert abc["databases"] == {"knoria_source_ccc": ["t"]}
    assert abc["records"] == []
    assert sorted(r["SK"] for r in found["project-dd"]["records"]) == ["META", "QUESTION#q1"]

    assert list(manifest["kept"]) == ["project-ab"]
    assert manifest["kept"]["project-ab"]["databases"] == ["knoria_source_aaa"]
    assert sorted((a["what"], a["where"], a["why"], a["count"]) for a in manifest["ambiguous"]) == [
        ("files", "s3://artifacts/projects/", "not in a folder named as a project", 1),
        ("files", "s3://artifacts/projects/tmp/", "not in a folder named as a project", 1),
        ("glue", "knoria_source_zzz", "no project owns it", 1),
        ("query results", "s3://lake/athena-results/", "Athena no longer remembers the query", 1),
        (
            "query results",
            "s3://lake/athena-results/",
            "the query names a database no project owns",
            1,
        ),
        ("query results", "s3://lake/athena-results/", "the query read several projects' data", 1),
        ("records", "SETTINGS", "no project in the key", 1),
    ]
    report = render(manifest, "docs/local/deletion-dryrun.json")
    assert "DRY RUN" in report and "project-abc" in report and "project-ab]" in report


def test_the_listed_deletion_takes_exactly_what_was_listed(stores):
    manifest = listed()
    # Made after the listing: not listed, so not deleted.
    stores.put_object(Bucket="artifacts", Key="projects/project-abc/new.json", Body=b"n")
    boto3.client("glue").create_table(
        DatabaseName="knoria_source_ccc", TableInput={"Name": "later"}
    )
    # project-dd is active again: refused whole.
    table = boto3.resource("dynamodb").Table(TABLE)
    table.put_item(Item={"PK": "PROJECT#project-dd", "SK": "META", "id": "project-dd"})
    written: list[dict] = []
    dropped: list[str] = []
    Deleter(
        "111122223333",
        boto3.client("s3"),
        table,
        boto3.client("glue"),
        written.append,
        dropped.append,
    ).run(manifest)

    assert everything("artifacts") == [
        ("projects/notes.txt", False),
        ("projects/project-ab/knowledge/v0001", False),
        ("projects/project-ab/knowledge/v0001", False),
        ("projects/project-abc/new.json", False),
        ("projects/project-dd/x.json", False),
        ("projects/tmp/x", False),
    ]
    lake = [k for k, _ in everything("lake")]
    assert "athena-results/project-abc/q.csv" not in lake
    assert not [k for k in lake if k.startswith("csv/project-abc/")]
    assert f"athena-results/{QID[0]}.csv" not in lake
    assert [f"athena-results/{q}.csv" for q in QID[1:]] == [k for k in lake if k.count("/") == 1]
    tables = boto3.client("glue").get_tables(DatabaseName="knoria_source_ccc")["TableList"]
    assert [t["Name"] for t in tables] == ["later"]
    assert {i["PK"] for i in table.scan()["Items"]} == {
        "PROJECT#project-ab",
        "PROJECT#project-dd",
        "PROJECT#project-ee",  # its tombstone: not listed, not deleted
        "SETTINGS",
    }
    assert dropped == ["project-abc"]
    steps = [(w["project"], w["step"]) for w in written]
    assert ("project-dd", "refused") in steps
    assert steps[:2] == [("project-abc", "graphs"), ("project-abc", "shared query results")]


def test_a_manifest_of_another_account_is_refused(stores):
    manifest = listed()
    with pytest.raises(ValueError):
        Deleter("999999999999", None, None, None, print).run(manifest)


def test_a_split_question_and_its_parts_are_held_by_their_conversation_and_erased_with_it(aws):
    """A part is a question of its conversation (question_ids, written with it) and of its
    project: erasing the project takes the question, its parts and the conversation."""
    from adapters.persistence.question_store import (
        DynamoConversationRepository,
        DynamoQuestionRepository,
    )
    from application.artifacts import InMemoryArtifactStore
    from application.questions.question_store import Conversation, Question

    repo = DynamoProjectRepository(TABLE)
    repo.create(project(1), "alice")
    now = datetime(2026, 9, 25, tzinfo=UTC)
    DynamoConversationRepository(TABLE).put(
        Conversation(
            id="c1",
            project_id="project-1",
            title="t",
            created_by="alice",
            created_at=now,
            updated_at=now,
        )
    )
    questions = DynamoQuestionRepository(TABLE, InMemoryArtifactStore())

    def asked(i, **extra):
        return Question(
            id=i,
            project_id="project-1",
            conversation_id="c1",
            question=i,
            asked_by="alice",
            asked_at=now,
            status="running",
            **extra,
        )

    for part in ("q2", "q3"):
        questions.put(asked(part, parent_id="q1"))
    questions.put(asked("q1", parts=["q2", "q3"]).model_copy(update={"status": "split"}))
    held = [q.id for q in questions.in_conversation("project-1", "c1")]
    assert sorted(held) == ["q1", "q2", "q3"]

    repo.close("project-1")
    DynamoRecords(TABLE).erase("project-1")
    table = boto3.resource("dynamodb").Table(TABLE)
    left = {i["SK"] for i in table.scan()["Items"] if i["PK"] == "PROJECT#project-1"}
    assert left == {"ERASED"}


def test_management_admission_rows_are_not_ambiguous_project_leftovers(stores):
    table = boto3.resource("dynamodb").Table(TABLE)
    key = {"PK": "MCP_MANAGEMENT#" + "a" * 64, "SK": "ADMISSION"}
    table.put_item(Item=key | {"nonce": "held", "busy_until": 1000, "expires_at": 2000})
    before = listed()
    assert not any(item.get("where") == "MCP_MANAGEMENT" for item in before["ambiguous"])
    assert table.get_item(Key=key)["Item"]["nonce"] == "held"
    table.put_item(Item={"PK": "MCP_MANAGEMENT#unknown-layout", "SK": "OTHER"})
    assert any(item.get("where") == "MCP_MANAGEMENT" for item in listed()["ambiguous"])
