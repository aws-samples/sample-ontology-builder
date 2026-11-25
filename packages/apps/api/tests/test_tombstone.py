"""An erased project keeps a tombstone (SK ERASED) and nothing else: every reader sees no
project, as before; the sweep finds what a job wrote after the erasure (records, files,
a Glue database made again, a graph loaded late) and erases it again; a tombstone
nothing was written beside for 30 days is forgotten. A job of a deleted project stops
before it writes."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.project_deletion import DynamoRecords, S3Prefixes
from adapters.persistence.repository import DynamoProjectRepository
from adapters.warehouse.project_deletion import glue_dropper, glue_existence
from application.documents.document_store import InMemoryDocumentRepository
from application.projects.project_deletion import (
    ERASED,
    GRAPH_WATCH,
    TOMBSTONE_KEPT,
    ProjectEraser,
    redrive,
)
from application.projects.repository import Project
from application.projects.source_store import InMemorySourceRepository

TABLE, BUCKET = "knoria-test", "knoria-artifacts"
P = "project-0000000000a1"
NOW = datetime.now(UTC)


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
        s3 = boto3.client("s3")
        s3.create_bucket(
            Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "ap-northeast-2"}
        )
        s3.put_bucket_versioning(Bucket=BUCKET, VersioningConfiguration={"Status": "Enabled"})
        yield


class World:
    def __init__(self):
        self.projects = DynamoProjectRepository(TABLE)
        self.records = DynamoRecords(TABLE)
        self.table = boto3.resource("dynamodb").Table(TABLE)
        self.s3 = boto3.client("s3")
        self.glue = boto3.client("glue")
        self.graphs = 0
        self.dropped_graphs: list[str] = []
        self.eraser = ProjectEraser(
            sources=InMemorySourceRepository(),
            documents=InMemoryDocumentRepository(),
            records=self.records,
            files=[(S3Prefixes(BUCKET), "projects/")],
            drop_database=glue_dropper(self.glue),
            glue_exists=glue_existence(self.glue),
            count_graphs=lambda p: self.graphs,
            drop_graphs=self.drop_graphs,
        )

    def drop_graphs(self, project_id, documents):
        self.dropped_graphs.append(project_id)
        self.graphs = 0

    def erased(self) -> None:
        self.projects.create(
            Project(id=P, name="p", description="", created_at=NOW, updated_at=NOW),
            owner_sub="alice",
        )
        self.table.put_item(Item={"PK": f"PROJECT#{P}", "SK": "QUESTION#q1", "question": "{}"})
        self.s3.put_object(Bucket=BUCKET, Key=f"projects/{P}/questions/q1/a.json", Body=b"{}")
        self.projects.close(P)
        self.eraser.erase(P)

    def keys(self) -> list[str]:
        items = self.table.query(
            KeyConditionExpression=boto3.dynamodb.conditions.Key("PK").eq(f"PROJECT#{P}")
        )["Items"]
        return sorted(i["SK"] for i in items)

    def files(self) -> int:
        page = self.s3.list_object_versions(Bucket=BUCKET, Prefix=f"projects/{P}/")
        return len(page.get("Versions", [])) + len(page.get("DeleteMarkers", []))

    def sweep(self, mode="on", now=None):
        return redrive(
            self.eraser, mode=mode, now=now or datetime.now(UTC), remaining_s=lambda: 900
        )


def test_an_erasure_leaves_a_tombstone_every_other_reader_reads_as_no_project(aws):
    world = World()
    world.erased()

    assert world.keys() == [ERASED] and world.files() == 0
    assert world.records.state(P) == "gone" and world.projects.get(P) is None
    assert world.projects.list_for("alice") == []
    [tomb] = world.records.tombstones()
    assert tomb.project_id == P and tomb.late_at is None


def test_what_a_job_wrote_after_the_erasure_is_erased_again_by_the_next_sweep(aws):
    world = World()
    world.erased()
    # A question answered after the erasure: its record and its body in S3.
    world.table.put_item(Item={"PK": f"PROJECT#{P}", "SK": "QUESTION#q2", "question": "{}"})
    world.s3.put_object(Bucket=BUCKET, Key=f"projects/{P}/questions/q2/b.json", Body=b"{}")

    [line] = world.sweep()

    assert line["late"] == {"records": 1, "files": 1} and line["ok"] is True
    assert world.keys() == [ERASED] and world.files() == 0
    [tomb] = world.records.tombstones()
    assert tomb.late_at is not None


def test_a_database_under_a_name_the_erasure_never_dropped_is_not_found(aws):
    # The limit: the catalog is not listed (the worker may not, and need not), so a
    # database is found by the names the erasure dropped alone.
    world = World()
    world.erased()
    world.glue.create_database(
        DatabaseInput={"Name": "knoria_source_abc", "Parameters": {"knoria_project": P}}
    )

    assert world.sweep() == []
    names = [d["Name"] for d in world.glue.get_databases()["DatabaseList"]]
    assert names == ["knoria_source_abc"]


def test_a_graph_loaded_late_is_counted_while_a_load_may_still_write_and_dropped(aws):
    world = World()
    world.erased()
    world.graphs = 2

    [line] = world.sweep()
    assert line["late"] == {"graphs": 2} and world.dropped_graphs[-1] == P

    # Past the loader's lifetime, graphs are not counted: a late graph comes with a
    # late file, which is.
    world.graphs = 2
    assert world.sweep(now=datetime.now(UTC) + GRAPH_WATCH + timedelta(minutes=1)) == []


def test_a_tombstone_nothing_was_written_beside_for_its_time_is_forgotten(aws):
    world = World()
    world.erased()
    later = datetime.now(UTC) + TOMBSTONE_KEPT + timedelta(days=1)

    assert world.sweep(mode="dry_run", now=later)[0]["tombstone"] == "forgotten"
    assert world.keys() == [ERASED]  # a dry run forgets nothing
    world.sweep(now=later)

    assert world.keys() == []


def test_a_tombstone_with_something_written_beside_it_is_erased_again_not_forgotten(aws):
    world = World()
    world.erased()
    world.table.put_item(Item={"PK": f"PROJECT#{P}", "SK": "CHAT#c1", "chat": "{}"})
    later = datetime.now(UTC) + TOMBSTONE_KEPT + timedelta(days=1)

    [line] = world.sweep(now=later)

    assert "late" in line and world.keys() == [ERASED]


def test_a_dry_run_erases_nothing_written_late(aws):
    world = World()
    world.erased()
    world.table.put_item(Item={"PK": f"PROJECT#{P}", "SK": "QUESTION#q2", "question": "{}"})

    [line] = world.sweep(mode="dry_run")

    assert line["late"] == {"records": 1} and "ok" not in line
    assert world.keys() == [ERASED, "QUESTION#q2"]


def test_a_job_of_a_deleted_project_stops_before_it_does_anything(monkeypatch):
    from knoria_worker import analysis_worker

    ran = []
    monkeypatch.setitem(analysis_worker.ACTIONS, "profile", lambda: ran.append)
    monkeypatch.setattr(analysis_worker, "project_open", lambda p: p != P)

    assert analysis_worker.handler({"action": "profile", "project_id": P}, None) == {
        "skipped": "project.deleted"
    }
    analysis_worker.handler({"action": "profile", "project_id": "project-open"}, None)
    assert ran == [{"project_id": "project-open"}]


def test_the_graph_loader_counts_a_projects_graphs_and_writes_nothing(monkeypatch):
    from knoria_worker import graph_loader

    asked: list[str] = []
    late = f"urn:knoria:{P}:graph/ontology/v0001"
    monkeypatch.setenv("KNORIA_GRAPH_ENDPOINT", "https://neptune")
    monkeypatch.setenv("KNORIA_AUTH_MODE", "dev")
    graph_loader.get_settings.cache_clear()
    # Its listing was erased with its records: a load that wrote after the erasure listed
    # its graph again, and only that is looked up (never all of Neptune).
    monkeypatch.setattr(
        graph_loader,
        "DynamoNamedGraphs",
        lambda _: SimpleNamespace(names=lambda project, under="": [late, late + "x"]),
    )
    monkeypatch.setattr(
        graph_loader.graph,
        "select",
        lambda endpoint, sparql, timeout=0: asked.append(sparql) or [{"g": {"value": late}}],
    )
    monkeypatch.setattr(
        graph_loader.graph, "update", lambda *a, **k: pytest.fail("the count wrote")
    )

    assert graph_loader.handler({"project_id": P, "count": True}, None) == {"graphs": 1}
    assert asked and asked[0].startswith("SELECT") and "STRSTARTS" not in asked[0]


def test_a_question_whose_project_was_deleted_while_it_was_answered_is_not_written(
    app, client, as_user, model
):
    from application.questions.question_store import Question

    project_id = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    runner = app.state.question_runner
    asked = Question(
        id="question-1",
        project_id=project_id,
        question="매출",
        asked_by="alice",
        asked_at=datetime.now(UTC),
        status="running",
    )
    app.state.questions.put(asked)
    runner.project_open = lambda p: False

    got = runner.run({"project_id": project_id, "question_id": "question-1"})

    assert got == {"status": "skipped"}
    stored = app.state.questions.get(project_id, "question-1")
    assert stored.status == "running" and stored.answer is None and stored.started_at


def test_a_project_is_open_to_jobs_until_its_owner_deletes_it(aws, monkeypatch):
    from application.settings import get_settings
    from knoria_worker import analysis_worker

    world = World()
    world.projects.create(
        Project(id=P, name="p", description="", created_at=NOW, updated_at=NOW),
        owner_sub="alice",
    )
    monkeypatch.setenv("KNORIA_AUTH_MODE", "dev")
    for table in ("", TABLE):
        monkeypatch.setenv("KNORIA_TABLE_NAME", table)
        get_settings.cache_clear()
        analysis_worker._records.cache_clear()
        assert analysis_worker.project_open(P)
    world.projects.close(P)
    assert not analysis_worker.project_open(P)
    world.eraser.erase(P)
    assert not analysis_worker.project_open(P)
    # Deployed (in Lambda) without its table: a fault, not a project taken as open.
    monkeypatch.setenv("KNORIA_TABLE_NAME", "")
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "Knoria-App-AnalysisWorker")
    get_settings.cache_clear()
    with pytest.raises(RuntimeError, match="KNORIA_TABLE_NAME"):
        analysis_worker.project_open(P)
    get_settings.cache_clear()
    analysis_worker._records.cache_clear()


class Refusing:
    """A client whose calls named in `refused` the caller's role may not make."""

    def __init__(self, client, *refused):
        self.client, self.refused = client, set(refused)
        self.asked: list[str] = []

    def _denied(self, name):
        from botocore.exceptions import ClientError

        raise ClientError({"Error": {"Code": "AccessDeniedException", "Message": "no"}}, name)

    def get_paginator(self, name):
        self.asked.append(name)
        if name in self.refused:
            self._denied(name)
        return self.client.get_paginator(name)

    def __getattr__(self, name):
        if name in self.refused:
            return lambda **_: self._denied(name)
        return getattr(self.client, name)


def test_a_sweep_whose_look_for_a_database_is_refused_says_so_and_finishes(aws, caplog):
    world = World()
    world.erased()
    world.eraser.glue_exists = glue_existence(Refusing(world.glue, "get_database"))
    world.table.put_item(Item={"PK": f"PROJECT#{P}", "SK": "QUESTION#q2", "question": "{}"})
    world.records._table.update_item(  # a name the erasure dropped
        Key={"PK": f"PROJECT#{P}", "SK": ERASED},
        UpdateExpression="ADD glue_databases :n",
        ExpressionAttributeValues={":n": {"knoria_source_abc"}},
    )

    [line] = world.sweep()

    # What it may read it still finds and erases; the store it could not read, it says.
    assert line["late"] == {"records": 1} and line["ok"] is True
    assert "late_write.unreadable store=glue" in caplog.text
    assert '"glue": 1' in caplog.text


def test_a_store_the_sweep_may_not_read_keeps_the_tombstone_it_cannot_vouch_for(aws, caplog):
    world = World()
    world.erased()
    world.eraser.files = [
        (S3Prefixes(BUCKET, Refusing(world.s3, "list_object_versions")), "projects/")
    ]
    later = datetime.now(UTC) + TOMBSTONE_KEPT + timedelta(days=1)

    assert world.sweep(now=later) == []

    assert world.keys() == [ERASED]  # not forgotten: a late file may be there unseen
    assert "late_write.unreadable store=s3" in caplog.text


def test_a_database_a_late_import_made_again_is_found_by_its_name_where_the_catalog_is_unlisted(
    aws, caplog
):
    from application.projects.csv_import import glue_database_for
    from application.projects.source_store import CsvConfig, Source

    world = World()
    source = Source(
        id="source-0000000000c1",
        project_id=P,
        kind="csv_upload",
        name="csv",
        config=CsvConfig(glue_database=glue_database_for("source-0000000000c1"), tables=[]),
        created_at=NOW,
        updated_at=NOW,
    )
    world.eraser.sources.put(source)
    name = glue_database_for(source.id)
    world.glue.create_database(DatabaseInput={"Name": name, "Parameters": {"knoria_project": P}})
    world.eraser.glue_exists = glue_existence(Refusing(world.glue, "get_databases"))
    world.erased()
    [tomb] = world.records.tombstones()
    assert tomb.databases == (name,)
    # An import that read its source before the erasure makes the database again.
    world.glue.create_database(DatabaseInput={"Name": name, "Parameters": {"knoria_project": P}})

    [line] = world.sweep()

    assert line["late"] == {"glue": 1} and line["ok"] is True
    assert [d["Name"] for d in world.glue.get_databases()["DatabaseList"]] == []


def test_each_sweep_says_once_which_mode_ran_and_what_it_did(aws, caplog):
    import logging

    caplog.set_level(logging.INFO, logger="application.projects.project_deletion")
    world = World()
    world.erased()
    world.table.put_item(Item={"PK": f"PROJECT#{P}", "SK": "QUESTION#q2", "question": "{}"})

    world.sweep(mode="dry_run")

    [summary] = [
        r.getMessage() for r in caplog.records if "project.redrive_summary" in r.getMessage()
    ]
    assert '"mode": "dry_run"' in summary and '"late": 1' in summary and '"errors": 0' in summary


def test_a_projects_graph_names_are_listed_by_project_and_erased_with_its_records(aws):
    """The listing a project's graphs are found by (named_graphs): its own partition, a
    prefix read under it, another project's apart; gone when its records are."""
    from adapters.persistence.named_graphs import DynamoNamedGraphs

    listed = DynamoNamedGraphs(TABLE)
    g = f"urn:knoria:{P}:graph/"
    listed.add(P, [g + "ontology/v0001", g + "document/d/v0001", g + "document/d/v0001"])
    listed.add("project-other", ["urn:knoria:project-other:graph/ontology/v0001"])
    assert sorted(listed.names(P)) == [g + "document/d/v0001", g + "ontology/v0001"]
    assert listed.names(P, g + "document/") == [g + "document/d/v0001"]
    DynamoRecords(TABLE).erase(P)
    assert listed.names(P) == []
    assert listed.names("project-other") == ["urn:knoria:project-other:graph/ontology/v0001"]


def test_an_owners_deletion_that_fails_is_kept_on_the_project_and_counted(capsys):
    """The first erasure raised: its error and an attempt are kept (the sweep reads them),
    a metric counts it (alarmed), and it is raised for the worker's own error."""
    from application.projects.project_deletion import erase_once

    tried: list[tuple[str, str]] = []

    def erase(project_id):
        raise RuntimeError("graph answer cut after 81922 bytes")

    eraser = SimpleNamespace(
        erase=erase, records=SimpleNamespace(tried=lambda p, e: tried.append((p, e)))
    )
    with pytest.raises(RuntimeError, match="81922"):
        erase_once(eraser, P)
    assert tried == [(P, "RuntimeError: graph answer cut after 81922 bytes")]
    assert '"ProjectEraseFailed": 1' in capsys.readouterr().out
