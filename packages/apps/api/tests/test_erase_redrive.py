"""A project its owner deleted is closed from the moment it is marked, whatever
membership a stopped close left; and one whose erasure did not end is erased again by
the sweep (project_deletion.redrive), a few at a time, within the sweep's time, saying
first (dry_run) what it would erase."""

from datetime import UTC, datetime, timedelta

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.project_deletion import DynamoRecords
from adapters.persistence.repository import DynamoProjectRepository
from application.documents.document_store import InMemoryDocumentRepository
from application.projects.project_deletion import (
    REDRIVE_AFTER,
    STUCK_AFTER,
    InMemoryRecords,
    ProjectEraser,
    redrive,
)
from application.projects.repository import InMemoryProjectRepository, Project
from application.projects.source_store import InMemorySourceRepository

NOW = datetime(2026, 9, 29, 12, 0, tzinfo=UTC)


def project(n: int) -> Project:
    return Project(
        id=f"project-{n:012x}", name=f"p{n}", description="", created_at=NOW, updated_at=NOW
    )


def test_a_project_marked_deleted_is_closed_to_members_its_close_did_not_remove(
    app, client, as_user
):
    made = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()
    projects = app.state.projects
    # A close stopped after its mark, before the members were removed.
    projects._closed[made["id"]] = NOW
    assert projects.role_of(made["id"], "alice") is not None

    for path in ("", "/members", "/knowledge/pages", "/conversations", "/sources"):
        got = client.get(f"/projects/{made['id']}{path}", headers=as_user("alice"))
        assert got.status_code == 404, path
    listed = client.get("/projects", headers=as_user("alice")).json()
    assert made["id"] not in [p["id"] for p in listed["projects"]]


class Broken(Exception):
    pass


def world(ages: dict[int, timedelta | None]):
    """Projects closed `age` ago (None: active), and an eraser over them."""
    projects = InMemoryProjectRepository()
    for n, age in ages.items():
        projects.create(project(n), owner_sub="alice")
        if age is not None:
            projects.close(project(n).id)
            projects._closed[project(n).id] = NOW - age
    records = InMemoryRecords(projects)
    eraser = ProjectEraser(
        sources=InMemorySourceRepository(),
        documents=InMemoryDocumentRepository(),
        records=records,
        files=[],
    )
    return projects, records, eraser


def left(projects, *ns) -> list[bool]:
    return [projects.closed(project(n).id) for n in ns]


def test_the_oldest_left_deleting_are_erased_a_few_a_sweep_and_the_recent_left_alone():
    long = REDRIVE_AFTER + timedelta(minutes=1)
    ages = {1: long * 5, 2: long * 4, 3: long * 3, 4: long * 2, 5: timedelta(minutes=5), 6: None}
    projects, _, eraser = world(ages)

    lines = redrive(eraser, mode="on", now=NOW, remaining_s=lambda: 900)

    assert [line["ok"] for line in lines] == [True, True, True]
    # The three oldest erased; the fourth next time; the recent one may still be erasing.
    assert left(projects, 1, 2, 3, 4, 5) == [False, False, False, True, True]
    assert projects.get(project(6).id) is not None  # active: not touched


def test_a_dry_run_erases_nothing_and_says_what_it_would_erase():
    projects, _, eraser = world({1: REDRIVE_AFTER * 2})

    [line] = redrive(eraser, mode="dry_run", now=NOW, remaining_s=lambda: 900)

    assert left(projects, 1) == [True]
    assert line["mode"] == "dry_run" and "ok" not in line
    assert {"project_hash", "deleting_min", "documents", "sources"} <= set(line)
    assert project(1).id not in str(line)


def test_off_does_nothing():
    projects, _, eraser = world({1: REDRIVE_AFTER * 2})

    assert redrive(eraser, mode="off", now=NOW, remaining_s=lambda: 900) == []
    assert left(projects, 1) == [True]


def test_a_sweep_with_too_little_time_left_starts_no_erasure():
    projects, _, eraser = world({1: REDRIVE_AFTER * 2, 2: REDRIVE_AFTER * 3})
    clock = iter([900])  # after the first erasure, less than its room is left

    lines = redrive(eraser, mode="on", now=NOW, remaining_s=lambda: next(clock, 100))

    assert len(lines) == 1 and left(projects, 2, 1) == [False, True]


def test_an_erasure_that_fails_is_counted_and_said_stuck_at_last(monkeypatch, caplog):
    projects, records, eraser = world({1: REDRIVE_AFTER * 2})

    def broken(project_id):
        raise Broken("the store refused")

    monkeypatch.setattr(eraser, "erase", broken)
    caplog.set_level("INFO", logger="application.projects.project_deletion")
    for sweep in range(STUCK_AFTER):
        [line] = redrive(eraser, mode="on", now=NOW, remaining_s=lambda: 900)
        assert (line["ok"], line["attempts"]) == (False, sweep)

    assert records.attempts[project(1).id] == STUCK_AFTER
    assert "Broken" in records.errors[project(1).id]
    stuck = [r for r in caplog.records if r.getMessage().startswith("project.erase_stuck")]
    assert len(stuck) == 1 and left(projects, 1) == [True]


TABLE = "knoria-test"


@pytest.fixture
def dynamo(monkeypatch):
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
        yield DynamoProjectRepository(TABLE), DynamoRecords(TABLE)


def test_a_close_marks_first_so_one_stopped_before_the_members_go_is_closed(dynamo, monkeypatch):
    projects, records = dynamo
    projects.create(project(1), owner_sub="alice")

    def stopped(project_id):
        raise Broken("stopped before the members were removed")

    monkeypatch.setattr(projects, "members", stopped)
    with pytest.raises(Broken):
        projects.close(project(1).id)

    assert projects.role_of(project(1).id, "alice") is not None  # its row is still there
    assert projects.get(project(1).id) is None and projects.list_for("alice") == []
    [found] = records.deleting()
    assert found.project_id == project(1).id and found.attempts == 0


def test_the_records_list_the_projects_left_deleting_and_count_their_tries(dynamo):
    projects, records = dynamo
    for n in (1, 2, 3):
        projects.create(project(n), owner_sub="alice")
    projects.close(project(1).id)
    projects.close(project(2).id)

    records.tried(project(2).id, "Broken: the store refused")

    found = {d.project_id: d.attempts for d in records.deleting()}
    assert found == {project(1).id: 0, project(2).id: 1}
