"""The production CLI wiring dispatches the normal publication hooks after activation."""

import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import boto3
import pytest
from moto import mock_aws

from adapters.execution import lambdas
from adapters.persistence.repository import DynamoProjectRepository
from application.knowledge.identifier_verification import BenchmarkCase, TableProbe
from application.knowledge.knowledge_store import publish_version
from application.projects.repository import Project
from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge

sys.path.insert(0, str(Path(__file__).parents[1]))
try:
    import identifier_migrate
    import knoria_ops
finally:
    sys.path.pop(0)


@pytest.mark.parametrize("languages", [("ko",), ("ko", "en")])
def test_cli_migration_promotion_dispatches_graph_loader_and_project_translation(
    monkeypatch, languages
):
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    settings = SimpleNamespace(
        table_name="migration-hooks",
        artifact_bucket="migration-artifacts",
        document_bucket="migration-documents",
        graph_loader_function_name="graph-loader",
        source_function_name="source-worker",
        membership_writes=False,
    )
    calls = []
    monkeypatch.setattr(knoria_ops, "deployed_settings", lambda: settings)
    # write_settings reads the live Lambda environment; this test drives the CLI offline.
    monkeypatch.setattr(identifier_migrate, "write_settings", lambda: settings)
    monkeypatch.setattr(lambdas, "start", lambda name, payload: calls.append((name, payload)))
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName=settings.table_name,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": key, "AttributeType": "S"} for key in ("PK", "SK")
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        boto3.client("s3").create_bucket(Bucket=settings.artifact_bucket)
        now = datetime.now(UTC)
        DynamoProjectRepository(settings.table_name).create(
            Project(
                id="p",
                name="P",
                description="",
                created_at=now,
                updated_at=now,
                knowledge_languages=languages,
            ),
            "owner",
        )
        _, service = identifier_migrate.services()
        snapshot = KnowledgeSnapshot(
            project_id="p",
            version=1,
            created_at=now,
            analysis_runs=[],
            joins=[],
            concepts=[],
            metrics=[],
            code_domains=[],
            tables=[
                TableKnowledge(
                    id="db.users",
                    source_id="s",
                    database="db",
                    name="users",
                    columns=[ColumnKnowledge(name="id", type="string")],
                )
            ],
        )
        publish_version(
            service.artifacts,
            service.knowledge,
            snapshot,
            origin="seed",
            applied="approved",
            replaces=None,
        )
        manifest, candidate = service.prepare("p", "owner")
        case = BenchmarkCase(
            id="users",
            title="Users",
            comparison="columns_and_rows",
            probe=TableProbe(
                table="db.users",
                source_id="s",
                database="db",
                name="users",
                input_bytes=1,
                inventory_digest="a" * 64,
                checked_at=now,
            ),
        )
        report = service.verify(
            "p",
            manifest.id,
            [case],
            "owner",
            lambda *_: QueryResult(["id"], [["1"]], 1),
            max_scan_bytes=100,
        )
        assert calls == []
        service.promote(
            "p",
            manifest.id,
            "owner",
            "approved",
            confirmed_manifest=manifest.id,
            confirmed_verification=report.key,
        )
        assert service.knowledge.active("p").version == candidate.version
        expected = [("graph-loader", {"project_id": "p", "version": candidate.version})]
        if len(languages) > 1:
            expected.append(
                ("source-worker", {"action": "translate", "project_id": "p", "round": 0})
            )
        assert calls == expected
