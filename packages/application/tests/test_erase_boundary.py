"""Erasing a project removes only what Knoria made, in its own account: never a customer's
warehouse (its Glue, S3 or tables) nor another account's resources."""

import ast
import logging
from datetime import UTC, datetime
from pathlib import Path

import pytest

from application.documents.document_store import InMemoryDocumentRepository
from application.install_names import install_names
from application.projects import project_deletion
from application.projects.csv_import import glue_database_for
from application.projects.project_deletion import (
    InMemoryRecords,
    ProjectEraser,
    databases_named,
    ours,
)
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
    assert all(ours(d) for d in dropped)


def test_an_upload_deleted_before_its_project_still_has_its_database_dropped():
    """Deleting a source drops its tables, not its (then empty) Glue database: the
    project's erasure finds it by the source's mark, never a connected source's."""
    projects, sources, eraser, dropped, _ = world()
    for source_id, kind in (
        ("source-0000000000c2", "csv_upload"),
        ("source-0000000000w2", "athena_glue"),
    ):
        config = (
            CsvConfig(glue_database=glue_database_for(source_id), tables=[])
            if kind == "csv_upload"
            else AthenaGlueConfig(
                role_arn="arn:aws:iam::123456789012:role/Customer",
                region="ap-northeast-2",
                databases=["sales_dw"],
                output_location="s3://customer-results/",
            )
        )
        sources.put(
            Source(
                id=source_id,
                project_id=P,
                kind=kind,
                name=kind,
                config=config,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        sources.delete(P, source_id)
    projects.close(P)

    eraser.erase(P)

    assert dropped == [glue_database_for("source-0000000000c2")]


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


@pytest.fixture
def install_acme(monkeypatch):
    """Settings as an install with the ID acme is deployed with (install-names.ts)."""
    monkeypatch.setenv("KNORIA_CSV_DATABASE_PREFIX", "knoriaacme_")
    monkeypatch.setenv("KNORIA_COPY_DATABASE_PREFIX", "kcopyacme_")
    install_names.cache_clear()
    yield
    install_names.cache_clear()


def test_an_install_drops_its_own_databases_and_never_the_legacy_install_s(install_acme, caplog):
    projects, _, eraser, dropped, _ = world()
    projects.close(P)
    caplog.set_level(logging.ERROR, logger="application.projects.project_deletion")

    eraser.erase(P, ["knoria_source_0000000000c9", "knoriaacme_source_0000000000c9"])

    assert glue_database_for("source-0000000000c9") == "knoriaacme_source_0000000000c9"
    assert dropped == ["knoriaacme_source_0000000000c9"]
    assert "erase.refused_database" in caplog.text


def test_a_query_names_only_this_install_s_databases(install_acme):
    query = "SELECT * FROM knoriaacme_s1.t JOIN knoria_s2.t USING (k) JOIN knoriaacmex_s3.t"
    assert databases_named(query) == {"knoriaacme_s1"}


def test_the_legacy_install_s_databases_are_named_as_they_always_were():
    install_names.cache_clear()
    assert glue_database_for("source-1") == "knoria_source_1"
    assert databases_named("FROM knoria_source_1.t, knoriaacme_s1.t") == {"knoria_source_1"}
    assert ours("knoria_source_1") and not ours("knoriaacme_source_1")


@pytest.mark.parametrize("prefix", ["knoria", "Knoria_", "knoria-x_", "1knoria_", ""])
def test_a_database_prefix_is_a_glue_name_ending_in_an_underscore(monkeypatch, prefix):
    from pydantic import ValidationError

    from application.install_names import InstallNames

    monkeypatch.setenv("KNORIA_CSV_DATABASE_PREFIX", prefix)
    with pytest.raises(ValidationError):
        InstallNames()
