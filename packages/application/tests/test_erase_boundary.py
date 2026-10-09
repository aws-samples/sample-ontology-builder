"""Erasing a project removes only what Knoria made, in its own account: never a customer's
warehouse (its Glue, S3 or tables) nor another account's resources."""

import ast
import logging
from datetime import UTC, datetime
from pathlib import Path

from application.documents.document_store import InMemoryDocumentRepository
from application.projects import project_deletion
from application.projects.csv_import import glue_database_for
from application.projects.project_deletion import OURS, InMemoryRecords, ProjectEraser
from application.projects.repository import InMemoryProjectRepository, Project
from application.projects.source_store import CsvConfig, InMemorySourceRepository, Source
from core.sources.athena_glue import AthenaGlueConfig

P = "project-0000000000e1"
NOW = datetime.now(UTC)
SOURCE = Path(project_deletion.__file__).read_text()


def test_nothing_the_eraser_is_made_of_assumes_a_customer_s_role():
    tree = ast.parse(SOURCE)
    imported = {
        (node.module or "") for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    } | {a.name for node in ast.walk(tree) if isinstance(node, ast.Import) for a in node.names}
    assert not {m for m in imported if "source_access" in m or "sources" in m}
    named = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {
        n.id for n in ast.walk(tree) if isinstance(n, ast.Name)
    }
    assert not named & {"assume", "assume_role", "session_for", "AssumeRole"}
    assert '"sts"' not in SOURCE and "'sts'" not in SOURCE


class Files:
    """Knoria's bucket, recording what is deleted under which prefix."""

    def __init__(self):
        self.deleted: list[str] = []

    def delete_prefix(self, prefix):
        self.deleted.append(prefix)

    def any(self, prefix):
        return False


def world():
    projects = InMemoryProjectRepository()
    projects.create(
        Project(id=P, name="p", description="", created_at=NOW, updated_at=NOW), owner_sub="u"
    )
    sources = InMemorySourceRepository()
    dropped: list[str] = []
    files = Files()
    eraser = ProjectEraser(
        sources=sources,
        documents=InMemoryDocumentRepository(),
        records=InMemoryRecords(projects),
        files=[(files, "projects/"), (files, "uploads/")],
        drop_database=lambda name: dropped.append(name) or [],
    )
    return projects, sources, eraser, dropped, files


def test_a_warehouse_source_s_databases_are_never_dropped_whatever_they_are_named():
    projects, sources, eraser, dropped, _ = world()
    warehouse = AthenaGlueConfig(
        role_arn="arn:aws:iam::123456789012:role/Customer",
        region="ap-northeast-2",
        databases=["sales_dw", "knoria_lookalike"],
        output_location="s3://customer-results/",
    )
    sources.put(
        Source(
            id="source-0000000000w1",
            project_id=P,
            kind="athena_glue",
            name="dw",
            config=warehouse,
            created_at=NOW,
            updated_at=NOW,
        )
    )
    csv_id = "source-0000000000c1"
    sources.put(
        Source(
            id=csv_id,
            project_id=P,
            kind="csv_upload",
            name="csv",
            config=CsvConfig(glue_database=glue_database_for(csv_id), tables=[]),
            created_at=NOW,
            updated_at=NOW,
        )
    )
    projects.close(P)

    eraser.erase(P)

    assert dropped == [glue_database_for(csv_id)]
    assert all(OURS.match(d) for d in dropped)


def test_a_database_not_of_knoria_s_making_is_refused_whatever_named_it(caplog):
    projects, _, eraser, dropped, _ = world()
    projects.close(P)
    caplog.set_level(logging.ERROR, logger="application.projects.project_deletion")

    eraser.erase(P, ["customer_db", "knoria_source_0000000000c9", "Knoria_Upper"])

    assert dropped == ["knoria_source_0000000000c9"]
    assert "erase.refused_database" in caplog.text


def test_every_file_deleted_is_under_the_project_s_own_folder_in_knoria_s_buckets():
    projects, _, eraser, _, files = world()
    projects.close(P)

    eraser.erase(P)

    assert files.deleted == [f"projects/{P}/", f"uploads/{P}/"]
