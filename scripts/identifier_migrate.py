"""Review identifier migrations, then prepare and compare candidates before explicit promotion.

preview reads production inputs and writes only local review files.
prepare writes an immutable manifest, registry assignments and an inactive candidate.
verify executes only the supplied SQL/QuerySpec cases under a total scan budget.
promote requires the exact manifest and verification file the operator reviewed.
"""

import argparse
import ast
import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from application.knowledge.identifier_manifest import (
    ScopeApproval,
    empty_snapshot,
    migrated,
    plan,
    summary,
)
from application.knowledge.identifier_migration import IdentifierMigrations
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.identifier_verification import BenchmarkCase
from application.knowledge.knowledge_store import load_snapshot
from application.settings import Settings
from core.analysis.athena import QueryResult
from core.knowledge.model import KnowledgeSnapshot


def deployed_capabilities(writer: bool) -> None:
    from deployed_commit import deployed

    commit = deployed()

    def constant(path: str, name: str) -> Any:
        body = subprocess.run(
            ["git", "show", f"{commit}:{path}"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        for node in ast.parse(body).body:
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == name for target in node.targets
            ):
                return ast.literal_eval(node.value)
        return None

    schema = constant("packages/core/knowledge/model.py", "SNAPSHOT_SCHEMA")
    forms = constant("packages/core/knowledge/ontop_rows.py", "READS_MAPPING_FORMATS") or ()
    if not isinstance(schema, int) or schema < 3 or 5 not in forms:
        raise RuntimeError("호환 읽기 커밋을 운영에 먼저 배포하세요.")
    if writer:
        writes = constant("packages/core/knowledge/model.py", "WRITE_SNAPSHOT_SCHEMA")
        if not isinstance(writes, int) or writes < 3:
            raise RuntimeError("승격 전에 새 식별자 쓰기 커밋을 운영에 배포하세요.")
        if (
            constant("packages/application/analysis/analysis_store.py", "IDENTIFIER_ANALYSIS_FENCE")
            != 1
        ):
            raise RuntimeError("분석 시작과 승격의 경합을 차단하는 쓰기 보완을 먼저 배포하세요.")


def services() -> tuple[Settings, IdentifierMigrations]:
    from knoria_ops import deployed_settings

    from adapters.persistence.analysis_store import DynamoAnalysisRepository
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.change_store import DynamoChangeRepository
    from adapters.persistence.document_collections import DynamoCollectionRepository
    from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
    from adapters.persistence.evaluation_store import DynamoEvaluationRepository
    from adapters.persistence.identifier_store import DynamoIdentifierRepository
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from adapters.persistence.source_store import DynamoSourceRepository
    from adapters.persistence.verified_store import DynamoVerifiedRepository
    from application.knowledge.evidence_review import EvidenceReview
    from application.knowledge.identifier_inventory import IdentifierInventory

    settings = deployed_settings()
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    inventory = IdentifierInventory(
        artifacts,
        DynamoDocumentRepository(settings.table_name),
        S3DocumentFiles(settings.document_bucket),
        DynamoChangeRepository(settings.table_name),
        DynamoEvaluationRepository(settings.table_name, artifacts),
        DynamoVerifiedRepository(settings.table_name),
        DynamoSourceRepository(settings.table_name),
        DynamoAnalysisRepository(settings.table_name),
    )
    migrations = IdentifierMigrations(
        artifacts,
        DynamoKnowledgeRepository(settings.table_name),
        DynamoIdentifierRepository(settings.table_name),
        inventory,
        inventory.source_names,
    )
    review = EvidenceReview(
        migrations.knowledge,
        artifacts,
        inventory.changes,
        inventory.documents,
        DynamoCollectionRepository(settings.table_name),
        inventory.files,
    )
    migrations.read_evidence = review.ledger
    return settings, migrations


def executor(settings: Settings) -> Callable[[KnowledgeSnapshot, BenchmarkCase, int], QueryResult]:
    from adapters.execution.deployed_runner import deployed_runner
    from adapters.warehouse.analysis import capped_query, scoped_query
    from application.knowledge.evaluation_runner import sql_base
    from core.query.plan import compile_plan

    limit = 100 * 1024**3
    runner = deployed_runner(
        settings,
        query_factory=capped_query(limit),
        scoped_query=scoped_query(limit),
        start_part=None,
        project_open=lambda _: True,
    )

    def execute(snapshot: KnowledgeSnapshot, case: BenchmarkCase, budget: int) -> QueryResult:
        if case.spec is not None:
            compiled = compile_plan(snapshot, case.spec, today_is=case.as_of)
            sql, base = compiled.sql, compiled.base_table
        else:
            sql = case.sql
            base = sql_base(snapshot, sql, case.tables)
        return runner.sql_runner(snapshot.project_id, snapshot)(
            base,
            sql,
            max_scanned_bytes=budget,
        )

    return execute


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["preview", "prepare", "verify", "promote"])
    parser.add_argument("project")
    parser.add_argument("--by", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--scopes", type=Path)
    parser.add_argument("--manifest")
    parser.add_argument("--verification")
    parser.add_argument("--cases", type=Path)
    parser.add_argument("--max-scan-bytes", type=int)
    parser.add_argument("--reason")
    args = parser.parse_args()
    if args.action != "preview":
        deployed_capabilities(writer=args.action == "promote")
    settings, migrations = services()
    approvals = (
        [ScopeApproval.model_validate(value) for value in json.loads(args.scopes.read_text())]
        if args.scopes
        else []
    )
    if args.action == "preview":
        active = migrations.knowledge.active(args.project)
        before = (
            load_snapshot(migrations.artifacts, active) if active else empty_snapshot(args.project)
        )
        inventory = migrations.inventory(args.project, before)
        manifest = plan(
            before,
            InMemoryIdentifierRepository(),
            migrations.knowledge.source_revision(args.project),
            approvals,
            migrations.source_names(args.project),
        ).model_copy(
            update={
                "inventory_digest": inventory.digest,
                "inventory_counts": inventory.counts,
            }
        )
        after = migrated(before, manifest)
        output = {
            "preview_only": True,
            "ids_reserved": False,
            "manifest": manifest.model_dump(mode="json"),
            "summary": summary(before, after, manifest),
            "inventory": inventory.model_dump(mode="json"),
        }
    elif args.action == "prepare":
        manifest, candidate = migrations.prepare(args.project, args.by, approvals)
        output = {
            "manifest": manifest.model_dump(mode="json"),
            "manifest_id": manifest.id,
            "candidate": candidate.model_dump(mode="json"),
        }
    elif args.action == "verify":
        if not args.manifest or not args.cases or not args.max_scan_bytes:
            parser.error("verify에는 --manifest, --cases, --max-scan-bytes가 필요합니다.")
        cases = [
            BenchmarkCase.model_validate(value) for value in json.loads(args.cases.read_text())
        ]
        report = migrations.verify(
            args.project,
            args.manifest,
            cases,
            args.by,
            executor(settings),
            max_scan_bytes=args.max_scan_bytes,
        )
        output = {
            "verification": report.key,
            "passed": report.passed,
            "report": report.model_dump(mode="json"),
        }
    else:
        if not args.manifest or not args.verification or not args.reason:
            parser.error("promote에는 --manifest, --verification, --reason이 필요합니다.")
        promoted = migrations.promote(
            args.project,
            args.manifest,
            args.by,
            args.reason,
            confirmed_manifest=args.manifest,
            confirmed_verification=args.verification,
        )
        output = {"promoted": promoted.model_dump(mode="json")}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(output, ensure_ascii=False, indent=2))
    print(f"{args.action}: {args.out}")


if __name__ == "__main__":
    main()
