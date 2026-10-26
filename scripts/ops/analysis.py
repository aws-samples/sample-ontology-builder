"""What a project reads, and its analysis: the sources, an analysis started and followed,
its publish run again, the engine's scope probed, a document uploaded and analyzed."""

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import boto3

from ops import Commands

if TYPE_CHECKING:
    from application.analysis.deadlines import Overdue
    from application.settings import Settings


def add(commands: Commands) -> None:
    commands.add_parser("sources").set_defaults(handler=sources)
    analyze = commands.add_parser("analyze")
    analyze.add_argument("project_id")
    analyze.add_argument("source_id")
    analyze.add_argument("--wait", action="store_true")
    analyze.add_argument(
        "--candidate", action="store_true", help="publish without making it active"
    )
    analyze.set_defaults(handler=analyze_source)
    run = commands.add_parser("run")
    run.add_argument("project_id")
    run.add_argument("run_id")
    run.set_defaults(handler=show_run)
    probe = commands.add_parser(
        "scope-probe",
        help="whether the engine holds a scope: a session held to INSIDE reads it, and OUTSIDE",
    )
    probe.add_argument("project_id")
    probe.add_argument("source_id")
    probe.add_argument("inside", help="database.table the session may read")
    probe.add_argument("outside", help="database.table it may not")
    probe.add_argument(
        "--partition",
        metavar="KEY=VALUE",
        action="append",
        default=[],
        help="read INSIDE's partition named by its values too (glue:GetPartition)",
    )
    probe.set_defaults(handler=scope_probe)
    republish = commands.add_parser("republish")
    republish.add_argument("project_id")
    republish.add_argument("run_id")
    republish.set_defaults(handler=republish_run)
    bodies = commands.add_parser(
        "analysis-run-bodies",
        help="move analysis run records kept whole on their item (a rolled-back release's) to S3",
    )
    bodies.add_argument("--apply", action="store_true", help="move them (default: count only)")
    bodies.set_defaults(handler=move_run_bodies)
    document = commands.add_parser("document")
    document.add_argument("project_id")
    document.add_argument("file")
    document.add_argument("--by", default="ops")
    document.set_defaults(handler=analyze_document)


def sources(args: argparse.Namespace) -> None:
    from boto3.dynamodb.conditions import Attr
    from knoria_ops import deployed_settings, scan_all

    from adapters.persistence.source_store import DynamoSourceRepository

    settings = deployed_settings()
    table = boto3.resource("dynamodb").Table(settings.table_name)
    repository = DynamoSourceRepository(settings.table_name)
    for item in scan_all(table, FilterExpression=Attr("SK").begins_with("SOURCE#")):
        source = repository.decode(item["source"])
        print(source.project_id, source.id, source.kind, source.status, repr(source.name))


def _runs(settings: Settings) -> Overdue:
    """The analysis runs, read as the API reads them (deadlines.Overdue): a run past its
    deadline is failed, so a wait on it ends, rather than polling a stale record forever."""
    from adapters.persistence.analysis_store import DynamoAnalysisRepository
    from adapters.persistence.artifacts import S3ArtifactStore
    from application.analysis import deadlines
    from application.analysis.deadlines import Overdue

    return Overdue(
        DynamoAnalysisRepository(settings.table_name, S3ArtifactStore(settings.artifact_bucket)),
        deadlines.run,
    )


def analyze_source(args: argparse.Namespace) -> None:
    from knoria_ops import deployed_settings

    from adapters.execution.analysis import StepFunctionsStarter
    from adapters.persistence.source_store import DynamoSourceRepository
    from application.analysis.analysis import start_run

    settings = deployed_settings()
    runs = _runs(settings)
    target = DynamoSourceRepository(settings.table_name).get(args.project_id, args.source_id)
    if target is None:
        sys.exit("source not found")
    started_run = start_run(
        runs,
        StepFunctionsStarter(settings.analysis_state_machine_arn),
        target,
        settings.analysis_budget_bytes,
        candidate=args.candidate,
    )
    print("started", started_run.id, "(candidate)" if args.candidate else "")
    if args.wait:
        _follow(runs, args, started_run.id)


def show_run(args: argparse.Namespace) -> None:
    from knoria_ops import deployed_settings

    _follow(_runs(deployed_settings()), args, args.run_id)


def _follow(runs: Overdue, args: argparse.Namespace, run_id: str) -> None:
    """The run as it is kept: waited on while it runs (analyze --wait), at once (run)."""
    while True:
        current = runs.get(args.project_id, run_id)
        if current is None:
            sys.exit(f"no run {run_id}")
        if current.status != "running" or args.command == "run":
            break
        print(f"  {current.stage} … scanned {current.scanned_bytes / 1024**2:.1f} MB", flush=True)
        time.sleep(15)
    print(json.dumps(current.model_dump(mode="json"), ensure_ascii=False, indent=1))


def scope_probe(args: argparse.Namespace) -> None:
    from knoria_ops import deployed_function, invoke

    probed = invoke(
        deployed_function("AnalysisWorker"),
        {
            "action": "scope_probe",
            "project_id": args.project_id,
            "source_id": args.source_id,
            "inside": args.inside,
            "outside": args.outside,
            "partition": dict(p.split("=", 1) for p in args.partition),
        },
    )
    print(json.dumps(probed, ensure_ascii=False, indent=1))
    outside = str(probed.get("outside", ""))
    held = (
        probed.get("inside") == "read"
        and probed.get("inside_partition", "read") == "read"
        and outside.startswith("refused")
    )
    print(
        "engine holds the scope"
        if held
        else "ENGINE DOES NOT HOLD THE SCOPE: turn KNORIA_SCOPE_ENGINE off"
    )


def move_run_bodies(args: argparse.Namespace) -> None:
    """Every analysis run record kept whole on its item moved to S3: counted (a dry run)
    unless --apply (adapters.persistence.analysis_store). Moved all on 2026-10-26; left
    for runs a release before the move writes after a rollback to it, which the readers
    refuse until moved."""
    from knoria_ops import deployed_settings

    from adapters.persistence.analysis_store import move_inline_records
    from adapters.persistence.artifacts import S3ArtifactStore

    settings = deployed_settings()
    bodies = S3ArtifactStore(settings.artifact_bucket)
    said = move_inline_records(settings.table_name, bodies, apply=args.apply)
    print(json.dumps(said, sort_keys=True))


def republish_run(args: argparse.Namespace) -> None:
    from knoria_ops import deployed_function, invoke

    ids = {"project_id": args.project_id, "run_id": args.run_id}
    worker = deployed_function("AnalysisWorker")
    published = invoke(worker, {"action": "publish", **ids})
    # A large source's publish runs in rounds, as the state machine runs it.
    while published.get("continue"):
        print("publish round", published["round"])
        published = invoke(worker, {"action": "publish", **ids, "round": published["round"]})
    print("published", published)
    graph = invoke(
        deployed_function("GraphLoader"),
        {"project_id": args.project_id, "version": published["version"]},
    )
    print("graph", graph)


def analyze_document(args: argparse.Namespace) -> None:
    """Upload and analyze a document through the deployed analysis queue, as the API does."""
    import uuid
    from pathlib import Path

    from knoria_ops import deployed_settings

    from adapters.execution.document_queue import SqsDocumentQueue
    from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.documents.document_queue import job_of, queued
    from application.documents.document_store import original_key
    from application.documents.knowledge_input import capture_basis
    from core.documents.model import Document
    from knoria_api.documents import media_type_of

    settings = deployed_settings()
    documents = DynamoDocumentRepository(settings.table_name)
    path = Path(args.file)
    now = datetime.now(UTC)
    content = path.read_bytes()
    record = Document(
        id=f"document-{now:%Y%m%d%H%M%S%f}-{uuid.uuid4().hex[:6]}",
        project_id=args.project_id,
        name=path.name,
        media_type=media_type_of(path.name),
        size=len(content),
        uploaded_by=args.by,
        uploaded_at=now,
    )
    S3DocumentFiles(settings.document_bucket).write(
        original_key(record), content, record.media_type
    )
    queue = SqsDocumentQueue(
        settings.document_queue_url,
        settings.table_name,
        settings.document_queue_dispatcher_arn,
        settings.document_lanes,
    )
    # The knowledge version its analysis reads, fixed when it is queued as the API does;
    # a job without one fails on the worker.
    knowledge = DynamoKnowledgeRepository(settings.table_name)
    record = queued(
        record, queue.tickets(1)[0], knowledge_basis=capture_basis(knowledge, args.project_id)
    )
    documents.put(record)
    queue.send([job_of(record)])
    started = time.monotonic()
    while True:
        time.sleep(5)
        uploaded = documents.get(args.project_id, record.id)
        assert uploaded is not None  # put above
        print(
            f"{time.monotonic() - started:5.0f}s {uploaded.status} {uploaded.stage}"
            f" {uploaded.extracted}/{uploaded.segments}"
        )
        if uploaded.status in {"analyzed", "failed"}:
            print(record.id, uploaded.error)
            return
