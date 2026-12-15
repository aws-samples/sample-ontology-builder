"""Collections of files already in our copies bucket made a project's file source, as a
person's uploads would be (docs/engineering/sources-and-documents.md), by the operator
(file-import):

    attach   each collection of a plan composed into one upload by the worker (file_attach),
             then prepared on the JSON worker by the preview's path (begin_preparation),
             one at a time or --parallel, each watched to its end; a local state file
             keeps what is done, so a run resumed skips it
    source   the prepared uploads' tables, as previewed, made one file source of the
             project (application.projects.file_sources, the API's path), its import and
             first analysis started; --check says the counts and sizes alone

The plan is a local JSON file (it names the customer's files): {"collections": {name:
{"sources": [key, ...]}}, "bucket": ...}. The worker reaches no other bucket. The JSON
worker and the import's state machine are started with the operator's profile: the
worker's role is granted neither, and needs neither for its own work."""

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3

from ops import Commands


def add(commands: Commands) -> None:
    files = commands.add_parser("file-import", help="collections of copied files, a file source")
    files.add_argument("step", choices=["attach", "source"])
    files.add_argument("project_id")
    files.add_argument("--state", required=True, help="a local JSON file of the uploads made")
    files.add_argument("--plan", help="attach: the collections, a local JSON file")
    files.add_argument("--only", action="append", default=[], help="attach: these collections")
    files.add_argument("--parallel", type=int, default=1, help="attach: preparations at once")
    files.add_argument("--retry", action="store_true", help="attach: prepare a failed one again")
    files.add_argument("--name", help="source: the source's name")
    files.add_argument("--check", action="store_true", help="source: counts and sizes alone")
    files.add_argument("--by", default="operator", help="source: who it says created it")
    files.set_defaults(handler=file_import)


def file_import(args: argparse.Namespace) -> None:
    from knoria_ops import deployed_settings

    settings = deployed_settings()
    sys.exit(attach(args, settings) if args.step == "attach" else source(args, settings))


def _owner(settings: Any, project_id: str) -> str:
    from adapters.persistence.repository import DynamoProjectRepository
    from application.projects.access import Role

    members = DynamoProjectRepository(settings.table_name).members(project_id)
    owners = [m.sub for m in members if m.role == Role.OWNER]
    if not owners:
        sys.exit(f"{project_id}: no owner")
    return owners[0]


def _load(path: str) -> dict[str, Any]:
    kept: dict[str, Any] = json.loads(Path(path).read_text()) if Path(path).exists() else {}
    return kept


def _save(path: str, state: dict[str, Any]) -> None:
    Path(path).write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n")


# How long a preparation is watched: its deadline (json_import.PREPARE_DEADLINE) and more.
WATCH_SECONDS = 25 * 60


def attach(args: argparse.Namespace, settings: Any) -> int:
    """Each collection composed, prepared and watched; what each did said and kept."""
    import threading

    from knoria_ops import deployed_function, invoke_async

    from adapters.execution.json_import import LambdaJsonPreparer
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.csv_import import DynamoUploadRepository
    from application.projects.json_import import begin_preparation, manifest_of

    plan = json.loads(Path(args.plan).read_text())
    names = args.only or list(plan["collections"])
    unknown = [n for n in names if n not in plan["collections"]]
    if unknown:
        sys.exit(f"not in the plan: {unknown}")
    state, lock = _load(args.state), threading.Lock()
    worker = deployed_function("OperatorWorker")
    uploads = DynamoUploadRepository(settings.table_name)
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    preparer = LambdaJsonPreparer(settings.json_function_name)
    owner = _owner(settings, args.project_id)
    sizes = {k["Key"]: k["Size"] for k in _listed(plan["bucket"], plan["collections"], names)}

    def one(name: str) -> bool:
        kept = state.get(name, {})
        if kept.get("status") == "ready":
            return True
        if not kept.get("upload_id"):
            began = time.monotonic()
            pieces = [
                {"bucket": plan["bucket"], "key": key, "size": sizes[key]}
                for key in plan["collections"][name]["sources"]
            ]
            payload = {
                "action": "file_attach",
                "project_id": args.project_id,
                "created_by": owner,
                "name": f"{name}.jsonl",
                "pieces": pieces,
            }
            done = invoke_async(worker, payload)
            if "failed" in done:
                print(f"{name}: not composed: {done['failed']}", flush=True)
                with lock:
                    state[name] = {"status": "failed", "error": done["failed"]}
                    _save(args.state, state)
                return False
            kept = {
                "upload_id": done["upload_id"],
                "size": done["size"],
                "compose_seconds": round(time.monotonic() - began, 1),
            }
            with lock:
                state[name] = kept
                _save(args.state, state)
        upload = uploads.get(args.project_id, kept["upload_id"])
        assert upload is not None  # the worker recorded it
        if upload.json_status in ("", "failed") and (not upload.json_status or args.retry):
            started = datetime.now(UTC)
            begin_preparation(uploads, preparer, upload, upload.size)
            kept["prepare_started"] = started.isoformat()
            with lock:
                state[name] = kept
                _save(args.state, state)
        waited = 0
        while waited < WATCH_SECONDS:
            upload = uploads.get(args.project_id, kept["upload_id"])
            assert upload is not None
            if upload.json_status in ("ready", "failed"):
                break
            time.sleep(15)
            waited += 15
        assert upload is not None
        kept["status"] = upload.json_status or "unstarted"
        if "prepare_started" in kept:
            kept["prepare_seconds"] = round(
                (
                    datetime.now(UTC) - datetime.fromisoformat(kept["prepare_started"])
                ).total_seconds()
            )
        if "prepare_started" in kept:
            kept |= _report(settings.json_function_name, kept["prepare_started"])
        if upload.json_status == "ready":
            manifest = manifest_of(artifacts, upload)
            kept |= {"records": manifest.records, "bytes_read": manifest.bytes_read,
                     "bytes_written": manifest.bytes_written,
                     "tables": {t.spec.table_name: t.rows for t in manifest.tables}}  # fmt: skip
        else:
            kept["error"] = upload.json_error
        with lock:
            state[name] = kept
            _save(args.state, state)
        said = {k: v for k, v in kept.items() if k != "tables"}
        print(f"{name}: {json.dumps(said, ensure_ascii=False)}", flush=True)
        return upload.json_status == "ready"

    with ThreadPoolExecutor(max_workers=max(1, min(args.parallel, 2))) as pool:
        results = list(pool.map(one, names))
    print(f"ready {sum(results)}/{len(results)}")
    return 0 if all(results) else 1


def _report(function: str, since: str) -> dict[str, Any]:
    """The JSON worker's Lambda REPORT line logged since `since` (its last): duration and
    peak memory, the measures a preparation's size is judged by. One at a time, it is that
    preparation's; found none, nothing."""
    import re

    time.sleep(10)  # the line lands after the invocation ends
    logging = boto3.client("lambda").get_function_configuration(FunctionName=function)
    events = boto3.client("logs").filter_log_events(
        logGroupName=logging["LoggingConfig"]["LogGroup"],
        startTime=int(datetime.fromisoformat(since).timestamp() * 1000) - 5000,
        filterPattern='"REPORT RequestId"',
    )["events"]
    if not events:
        return {}
    line = events[-1]["message"]
    found = {
        "lambda_ms": re.search(r"\tDuration: ([\d.]+) ms", line),
        "max_memory_mb": re.search(r"Max Memory Used: (\d+) MB", line),
    }
    return {k: float(m.group(1)) for k, m in found.items() if m}


def _listed(bucket: str, collections: dict[str, Any], names: list[str]) -> list[dict[str, Any]]:
    """Each source object's size as S3 has it now (the composer checks it again)."""
    s3 = boto3.client("s3")
    found = []
    for name in names:
        for key in collections[name]["sources"]:
            head = s3.head_object(Bucket=bucket, Key=key)
            found.append({"Key": key, "Size": head["ContentLength"]})
    return found


def source(args: argparse.Namespace, settings: Any) -> int:
    """One file source of every prepared upload's tables; its import watched to its end."""
    import uuid

    from adapters.execution.csv_import import StepFunctionsCsvImportStarter
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.csv_import import DynamoUploadRepository
    from adapters.persistence.source_store import DynamoSourceRepository
    from application.projects.file_sources import (
        MAX_FILE_INPUTS,
        MAX_FILE_TABLES,
        MAX_SOURCE_BYTES,
        as_previewed,
        create_file_source,
        file_tables,
    )
    from application.projects.json_import import manifest_of
    from application.refusals import Refused

    state = _load(args.state)
    uploads = DynamoUploadRepository(settings.table_name)
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    ready = [v["upload_id"] for v in state.values() if v.get("status") == "ready"]
    choices = []
    for upload_id in ready:
        upload = uploads.get(args.project_id, upload_id)
        assert upload is not None
        choices += as_previewed(upload, manifest_of(artifacts, upload))
    tables, _ = file_tables(uploads, artifacts, args.project_id, choices, set())
    stored = len(
        json.dumps([t.model_dump(mode="json") for t in tables], separators=(",", ":")).encode()
    )
    print(f"files {len(ready)}/{MAX_FILE_INPUTS}, tables {len(tables)}/{MAX_FILE_TABLES}, "
          f"stored tables ~{stored}/{MAX_SOURCE_BYTES} bytes")  # fmt: skip
    if args.check:
        return 0
    if not args.name:
        sys.exit("--name is needed")
    sources = DynamoSourceRepository(
        settings.table_name,
        artifact_bucket=settings.artifact_bucket,
        manifest_writes=settings.source_manifest_writes,
    )
    starter = StepFunctionsCsvImportStarter(
        settings.csv_import_state_machine_arn, settings.file_import_state_machine_arn
    )
    try:
        made = create_file_source(
            sources,
            starter,
            uploads,
            artifacts,
            project_id=args.project_id,
            source_id=f"source-{uuid.uuid4().hex[:12]}",
            name=args.name,
            choices=choices,
            created_by=args.by,
        )
    except Refused as refused:
        print(f"refused ({refused.status_code}): {refused.detail}")
        return 1
    print(f"source {made.id}: {made.status}", flush=True)
    while True:
        time.sleep(30)
        now = sources.get(args.project_id, made.id)
        assert now is not None
        if now.status != "importing":
            break
    config = now.config
    statuses: dict[str, int] = {}
    for table in getattr(config, "tables", []):
        statuses[table.status] = statuses.get(table.status, 0) + 1
    print(f"source {now.id}: {now.status} {statuses} {now.last_error}")
    return 0 if now.status == "ready" else 1
