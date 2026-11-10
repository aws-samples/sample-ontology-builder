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
from datetime import UTC, datetime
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
from application.knowledge.identifier_probes import ProbePlan
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.identifier_verification import BenchmarkCase
from application.knowledge.knowledge_store import load_snapshot
from application.knowledge.reference_reviewing import cases_for_review, validate_review
from application.settings import Settings
from core.analysis.athena import QueryResult
from core.knowledge.concepts import derive_concepts
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.reference_reviews import ReferenceReview


def deployed_capabilities(
    writer: bool, *, bounded: bool = False, reference_reviews: bool = False
) -> None:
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
    if (
        bounded
        and constant(
            "packages/application/knowledge/identifier_verification.py", "BOUNDED_TABLE_PROBES"
        )
        != 6
    ):
        raise RuntimeError("범위를 고정한 전수 검증 코드를 먼저 배포하세요.")
    if (
        reference_reviews
        and constant(
            "packages/application/knowledge/identifier_store.py", "REFERENCE_REVIEW_FORMAT"
        )
        != 1
    ):
        raise RuntimeError("참조 판단 저장 코드를 먼저 배포하세요.")
    if writer:
        writes = constant("packages/core/knowledge/model.py", "WRITE_SNAPSHOT_SCHEMA")
        if not isinstance(writes, int) or writes < 3:
            raise RuntimeError("승격 전에 새 식별자 쓰기 커밋을 운영에 배포하세요.")
        if (
            constant("packages/application/analysis/analysis_store.py", "IDENTIFIER_ANALYSIS_FENCE")
            != 1
        ):
            raise RuntimeError("분석 시작과 승격의 경합을 차단하는 쓰기 보완을 먼저 배포하세요.")


def write_settings() -> Settings:
    """The new write switch is live authority, never a local/cache value left over."""
    from deployed_commit import deployed_env
    from knoria_ops import deployed_settings
    from membership_activation import Unknown, activated, deployed_writes

    environment = deployed_env()
    enabled = deployed_writes(environment)
    if enabled and not activated(environment):
        raise Unknown("membership: operator writes require confirmed activation history")
    return deployed_settings().model_copy(update={"membership_writes": enabled})


def services() -> tuple[Settings, IdentifierMigrations]:
    from adapters.execution.question_starters import graph_loader
    from adapters.execution.translation import translation_starter
    from adapters.persistence.analysis_store import DynamoAnalysisRepository
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.change_store import DynamoChangeRepository
    from adapters.persistence.document_collections import DynamoCollectionRepository
    from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
    from adapters.persistence.evaluation_store import DynamoEvaluationRepository
    from adapters.persistence.identifier_store import DynamoIdentifierRepository
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from adapters.persistence.repository import DynamoProjectRepository
    from adapters.persistence.source_store import DynamoSourceRepository
    from adapters.persistence.verified_store import DynamoVerifiedRepository
    from application.knowledge.evidence_review import EvidenceReview
    from application.knowledge.identifier_inventory import IdentifierInventory
    from application.knowledge.translation import after_publish
    from application.projects.repository import knowledge_languages

    settings = write_settings()
    projects = DynamoProjectRepository(settings.table_name)
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    inventory = IdentifierInventory(
        artifacts,
        DynamoDocumentRepository(settings.table_name),
        S3DocumentFiles(settings.document_bucket),
        DynamoChangeRepository(settings.table_name),
        DynamoEvaluationRepository(settings.table_name, artifacts),
        DynamoVerifiedRepository(settings.table_name),
        DynamoSourceRepository(settings.table_name),
        DynamoAnalysisRepository(settings.table_name, artifacts),
    )
    migrations = IdentifierMigrations(
        artifacts,
        DynamoKnowledgeRepository(settings.table_name),
        DynamoIdentifierRepository(settings.table_name),
        inventory,
        inventory.source_names,
        membership_writes=settings.membership_writes,
        after_publish=after_publish(
            graph_loader(settings.graph_loader_function_name),
            translation_starter(settings.source_function_name),
            lambda project: knowledge_languages(projects, project),
        ),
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
        from application.questions.membership_writes import admit_spec

        admit_spec(case.spec, enabled=settings.membership_writes)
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
    parser.add_argument(
        "action",
        choices=[
            "preview",
            "prepare",
            "scan-plan",
            "verify",
            "references",
            "decide-references",
            "promote",
        ],
    )
    parser.add_argument("project")
    parser.add_argument("--by", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--scopes", type=Path)
    parser.add_argument("--manifest")
    parser.add_argument("--verification")
    parser.add_argument("--cases", type=Path)
    parser.add_argument("--max-scan-bytes", type=int)
    parser.add_argument("--reason")
    parser.add_argument("--scan-plan", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--version", type=int)
    parser.add_argument("--decisions", type=Path)
    parser.add_argument("--include-reviewed", action="store_true")
    parser.add_argument("--budget-file", type=Path)
    parser.add_argument("--initial-spent-bytes", type=int, default=0)
    args = parser.parse_args()
    if args.action != "preview":
        deployed_capabilities(
            writer=args.action == "promote",
            bounded=args.action == "scan-plan"
            or (args.action == "verify" and args.scan_plan is not None),
            reference_reviews=args.action == "decide-references",
        )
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
    elif args.action == "scan-plan":
        from identifier_probe_ops import make_probe_plan

        active = migrations.knowledge.active(args.project)
        if active is None:
            parser.error("전수 검증 계획에는 활성 지식이 필요합니다.")
        output = make_probe_plan(
            settings, migrations, load_snapshot(migrations.artifacts, active)
        ).model_dump(mode="json")
    elif args.action in {"references", "decide-references"}:
        if args.version is None:
            parser.error("참조 검토에는 --version으로 검토할 후보를 지정하세요.")
        version = migrations.knowledge.get(args.project, args.version)
        if version is None or version.status == "discarded":
            parser.error("검토할 지식 버전이 없거나 폐기됐습니다.")
        snapshot = derive_concepts(load_snapshot(migrations.artifacts, version))
        records = {
            record.review.key: record
            for record in migrations.identifiers.reference_reviews(args.project)
        }
        if args.action == "references":
            output = {
                "project_id": args.project,
                "version": args.version,
                "cases": [
                    {
                        "key": case.key,
                        "basis": case.basis,
                        "reference": case.model_dump(mode="json"),
                        "decision": records[case.key].model_dump(mode="json")
                        if case.key in records
                        else None,
                        "reviewed": bool(
                            case.key in records and case.accepts(records[case.key].review)
                        ),
                    }
                    for case in cases_for_review(snapshot)
                    if args.include_reviewed
                    or case.key not in records
                    or not case.accepts(records[case.key].review)
                ],
            }
        else:
            if not args.decisions:
                parser.error("판단 저장에는 --decisions 파일이 필요합니다.")
            active = migrations.knowledge.active(args.project)
            if active is None or (
                version.version != active.version
                and (version.status != "candidate" or version.base_version != active.version)
            ):
                parser.error("활성 기준 버전이 바뀌었습니다. 현재 참조를 다시 검토하세요.")
            if version.status == "candidate" and version.origin.startswith("identifier-migration:"):
                manifest = migrations.manifest(args.project, version.origin.split(":", 1)[1])
                inventory = migrations.inventory(
                    args.project, load_snapshot(migrations.artifacts, active)
                )
                if inventory.digest != manifest.inventory_digest:
                    parser.error("검토 이후 입력 inventory가 바뀌었습니다.")
            requests = json.loads(args.decisions.read_text())
            reviews = []
            for request in requests:
                review = ReferenceReview.model_validate(
                    {
                        **request["review"],
                        "by": args.by,
                        "at": datetime.now(UTC),
                        "revision": 0,
                    }
                )
                validate_review(snapshot, review)
                if (
                    not isinstance(request["expected_revision"], int)
                    or isinstance(request["expected_revision"], bool)
                    or request["expected_revision"] < 0
                ):
                    parser.error("expected_revision은 0 이상의 정수여야 합니다.")
                reviews.append((review, request["expected_revision"]))
            if len({review.key for review, _ in reviews}) != len(reviews):
                parser.error("한 참조의 판단을 중복 제출할 수 없습니다.")
            saved = []
            for review, expected in reviews:
                prior = records.get(review.key)
                ignored = {"at", "revision"}
                if prior and prior.review.model_dump(exclude=ignored) == review.model_dump(
                    exclude=ignored
                ):
                    record = prior  # A retry after a partial batch does not write a new decision.
                else:
                    record = migrations.identifiers.save_reference_review(
                        args.project, review, expected
                    )
                saved.append(record.model_dump(mode="json"))
            output = {"project_id": args.project, "decisions": saved, "active_changed": False}
    elif args.action == "prepare":
        if migrations.identifiers.reference_reviews(args.project):
            deployed_capabilities(writer=False, reference_reviews=True)
        manifest, candidate = migrations.prepare(args.project, args.by, approvals)
        output = {
            "manifest": manifest.model_dump(mode="json"),
            "manifest_id": manifest.id,
            "candidate": candidate.model_dump(mode="json"),
        }
    elif args.action == "verify":
        if not args.manifest or not args.max_scan_bytes or bool(args.cases) == bool(args.scan_plan):
            parser.error(
                "verify에는 --manifest, --max-scan-bytes와 "
                "--scan-plan 또는 --cases 하나가 필요합니다."
            )
        if args.scan_plan:
            from identifier_budget import verification_budget
            from identifier_probe_ops import probe_executor, refreshed_plan

            if args.budget_file is None:
                parser.error(
                    "--scan-plan 검증에는 프로젝트 간 예산을 공유할 --budget-file이 필요합니다."
                )
            manifest = migrations.manifest(args.project, args.manifest)
            snapshot = migrations._basis(manifest)
            checked = refreshed_plan(
                settings,
                migrations,
                snapshot,
                ProbePlan.model_validate_json(args.scan_plan.read_text()),
            )
            cases = checked.cases
            workers = args.workers
        else:
            cases = [
                BenchmarkCase.model_validate(value) for value in json.loads(args.cases.read_text())
            ]
            if any(case.probe is not None for case in cases):
                parser.error("테이블 probe는 크기를 다시 확인하는 --scan-plan 경로로 실행하세요.")
            execute, workers = executor(settings), 1
        if args.scan_plan:
            with verification_budget(
                args.budget_file, args.max_scan_bytes, args.initial_spent_bytes
            ) as ledger:
                execute = probe_executor(settings, migrations, args.project, accounting=ledger)
                report = migrations.verify(
                    args.project,
                    args.manifest,
                    cases,
                    args.by,
                    execute,
                    max_scan_bytes=ledger.remaining,
                    workers=workers,
                )
                ledger.settle(report)
        else:
            report = migrations.verify(
                args.project,
                args.manifest,
                cases,
                args.by,
                execute,
                max_scan_bytes=args.max_scan_bytes,
                workers=workers,
            )
        output = {
            "verification": report.key,
            "passed": report.passed,
            "report": report.model_dump(mode="json"),
            "preserved_failures": [
                {
                    "case": case.model_dump(mode="json"),
                    "result": result.model_dump(mode="json"),
                }
                for result in report.results
                if result.outcome == "preserved_failure"
                for case in report.cases
                if case.id == result.case_id
            ],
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
