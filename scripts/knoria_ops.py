"""Operator commands against the deployed stack, using the same code paths as the API.

    uv run python scripts/knoria_ops.py sources
    uv run python scripts/knoria_ops.py analyze <project_id> <source_id> [--wait]
    uv run python scripts/knoria_ops.py run <project_id> <run_id>
    uv run python scripts/knoria_ops.py republish <project_id> <run_id>
    uv run python scripts/knoria_ops.py ask <project_id> "<question>" ["<question>" ...]
    uv run python scripts/knoria_ops.py term <project_id> "<term>" --meaning "<meaning>"
    uv run python scripts/knoria_ops.py live-env   # env for a local API over deployed data
    uv run python scripts/knoria_ops.py evaluate <project_id> <cases.jsonl> [--out results.json]
    uv run python scripts/knoria_ops.py document <project_id> <file> [--by <sub>]

An evaluation case is one JSON line: {"id", "question", "gold_sql", "tags"}.

Settings are read from the deployed API function's environment, so the script acts
on exactly what the API sees. Runs with the operator's AWS credentials (AWS_PROFILE).
"""

import argparse
import json
import os
import sys
import time

import boto3
from botocore.config import Config


def deployed_function(prefix: str) -> str:
    resources = boto3.client("cloudformation").describe_stack_resources(StackName="Knoria-App")
    [function] = [
        r["PhysicalResourceId"]
        for r in resources["StackResources"]
        if r["ResourceType"] == "AWS::Lambda::Function"
        and r["LogicalResourceId"].startswith(prefix)
    ]
    return function


def invoke(function: str, payload: dict) -> dict:
    # A synchronous run lasts up to the worker's 15 minutes; a retry would start it again.
    config = Config(read_timeout=900, retries={"total_max_attempts": 1})
    response = boto3.client("lambda", config=config).invoke(
        FunctionName=function, Payload=json.dumps(payload).encode()
    )
    body = json.loads(response["Payload"].read())
    if "FunctionError" in response:
        sys.exit(f"{function} failed: {body}")
    return body


def load_deployed_settings() -> None:
    function = deployed_function("ApiFunction")
    env = boto3.client("lambda").get_function_configuration(FunctionName=function)["Environment"][
        "Variables"
    ]
    os.environ.update({k: v for k, v in env.items() if k.startswith("KNORIA_")})


def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("sources")
    analyze = commands.add_parser("analyze")
    analyze.add_argument("project_id")
    analyze.add_argument("source_id")
    analyze.add_argument("--wait", action="store_true")
    run = commands.add_parser("run")
    run.add_argument("project_id")
    run.add_argument("run_id")
    republish = commands.add_parser("republish")
    republish.add_argument("project_id")
    republish.add_argument("run_id")
    ask = commands.add_parser("ask")
    ask.add_argument("project_id")
    ask.add_argument("questions", nargs="+")
    term = commands.add_parser("term")
    term.add_argument("project_id")
    term.add_argument("term")
    term.add_argument("--meaning", required=True)
    document = commands.add_parser("document")
    document.add_argument("project_id")
    document.add_argument("file")
    document.add_argument("--by", default="ops")
    commands.add_parser("live-env")
    evaluate = commands.add_parser("evaluate")
    evaluate.add_argument("project_id")
    evaluate.add_argument("cases")
    evaluate.add_argument("--out")
    args = parser.parse_args()

    if args.command == "republish":
        ids = {"project_id": args.project_id, "run_id": args.run_id}
        published = invoke(deployed_function("AnalysisWorker"), {"action": "publish", **ids})
        print("published", published)
        graph = invoke(
            deployed_function("GraphLoader"),
            {"project_id": args.project_id, "version": published["version"]},
        )
        print("graph", graph)
        return

    if args.command == "live-env":
        # A local API (dev auth, localhost only) acting as the initial user on deployed data.
        function = deployed_function("ApiFunction")
        env = boto3.client("lambda").get_function_configuration(FunctionName=function)[
            "Environment"
        ]["Variables"]
        user = boto3.client("cognito-idp").admin_get_user(
            UserPoolId=env["KNORIA_COGNITO_USER_POOL_ID"],
            Username=os.environ["KNORIA_INITIAL_USERNAME"],
        )
        sub = next(a["Value"] for a in user["UserAttributes"] if a["Name"] == "sub")
        live = {k: v for k, v in env.items() if k.startswith("KNORIA_")}
        live.update(KNORIA_AUTH_MODE="dev", KNORIA_DEV_SUB=sub)
        for key, value in sorted(live.items()):
            print(f"export {key}={value}")
        return

    if args.command == "evaluate":
        with open(args.cases, encoding="utf-8") as lines:
            cases = [json.loads(line) for line in lines if line.strip()]
        report = invoke(
            deployed_function("AnalysisWorker"),
            {"action": "evaluate", "project_id": args.project_id, "cases": cases},
        )
        if args.out:
            with open(args.out, "w", encoding="utf-8") as out:
                json.dump(report, out, ensure_ascii=False, indent=1)
        for case in report["cases"]:
            mark = "O" if case["match"] else "X"
            ontop = case.get("ontop")
            other = ("O" if ontop["match"] else "X") if ontop else " "
            print(f"{mark}{other} {case['id']:<26} {case['status']:<15} {case['message'][:80]}")
        total = len(report["cases"])
        if report.get("ontop_matched") is not None:
            print(f"Ontop EX {report['ontop_matched']}/{total}")
        print(f"EX {report['matched']}/{total} = {report['matched'] / total:.1%}", end=" ")
        print(f"(knowledge v{report['knowledge_version']}, {report['key']})")
        return

    load_deployed_settings()
    from boto3.dynamodb.conditions import Attr

    from knoria_api.analysis import StepFunctionsStarter, start_run
    from knoria_api.analysis_store import DynamoAnalysisRepository
    from knoria_api.settings import get_settings
    from knoria_api.source_store import DynamoSourceRepository, Source

    settings = get_settings()
    runs = DynamoAnalysisRepository(settings.table_name)
    sources = DynamoSourceRepository(settings.table_name)

    if args.command == "ask":
        import uuid
        from datetime import UTC, datetime

        from knoria_api.question_store import DynamoQuestionRepository, Question

        questions = DynamoQuestionRepository(settings.table_name)
        worker = deployed_function("AnalysisWorker")
        for text in args.questions:
            now = datetime.now(UTC)
            question = Question(
                id=f"question-{now:%Y%m%d%H%M%S}-{uuid.uuid4().hex[:6]}",
                project_id=args.project_id,
                question=text,
                asked_by="ops",
                asked_at=now,
                status="running",
            )
            questions.put(question)
            # Synchronously, so the answer can be printed; the API invokes without waiting.
            invoke(
                worker, {"action": "ask", "project_id": args.project_id, "question_id": question.id}
            )
            answered = questions.get(args.project_id, question.id)
            print(json.dumps(answered.model_dump(mode="json"), ensure_ascii=False, indent=1))
        return

    if args.command == "term":
        # Correct a term's meaning (what it refers to stays), as a new approved version.
        from knoria_api.questions import graph_loader
        from knoria_api.workers.analysis_worker import _questions

        runner = _questions()
        runner.on_published = graph_loader(settings.graph_loader_function_name)
        snapshot = runner.snapshot(args.project_id)
        [found] = [t for t in snapshot.terms if t.term == args.term]
        corrected = found.model_copy(update={"meaning": args.meaning})
        learned = runner.learn(snapshot, corrected)
        print(f"term {args.term!r} corrected in knowledge v{learned.version}")
        return

    if args.command == "document":
        # Upload and analyze a document through the deployed state machine, as the API does.
        import uuid
        from datetime import UTC, datetime
        from pathlib import Path

        from knoria_api.document_pipeline import StepFunctionsDocumentStarter
        from knoria_api.document_store import (
            DynamoDocumentRepository,
            S3DocumentFiles,
            original_key,
        )
        from knoria_api.documents import media_type_of
        from knoria_core.documents.model import Document

        documents = DynamoDocumentRepository(settings.table_name)
        path = Path(args.file)
        now = datetime.now(UTC)
        body = path.read_bytes()
        record = Document(
            id=f"document-{now:%Y%m%d%H%M%S%f}-{uuid.uuid4().hex[:6]}",
            project_id=args.project_id,
            name=path.name,
            media_type=media_type_of(path.name),
            size=len(body),
            uploaded_by=args.by,
            uploaded_at=now,
            status="processing",
            stage="prepare",
        )
        S3DocumentFiles(settings.document_bucket).write(
            original_key(record), body, record.media_type
        )
        documents.put(record)
        StepFunctionsDocumentStarter(settings.document_state_machine_arn).start(record)
        started = time.monotonic()
        while True:
            time.sleep(5)
            current = documents.get(args.project_id, record.id)
            print(
                f"{time.monotonic() - started:5.0f}s {current.status} {current.stage}"
                f" {current.extracted}/{current.segments}"
            )
            if current.status in {"analyzed", "failed"}:
                print(record.id, current.error)
                return

    if args.command == "sources":
        table = boto3.resource("dynamodb").Table(settings.table_name)
        items = table.scan(FilterExpression=Attr("SK").begins_with("SOURCE#"))["Items"]
        for item in items:
            source = Source.model_validate_json(item["source"])
            print(source.project_id, source.id, source.kind, source.status, repr(source.name))
        return

    if args.command == "analyze":
        source = sources.get(args.project_id, args.source_id)
        if source is None:
            sys.exit("source not found")
        started = start_run(
            runs,
            StepFunctionsStarter(settings.analysis_state_machine_arn),
            source,
            settings.analysis_budget_bytes,
        )
        print("started", started.id)
        run_id = started.id
        if not args.wait:
            return
    else:
        run_id = args.run_id

    while True:
        current = runs.get(args.project_id, run_id)
        if current.status != "running" or args.command == "run":
            break
        print(f"  {current.stage} … scanned {current.scanned_bytes / 1024**2:.1f} MB", flush=True)
        time.sleep(15)
    print(json.dumps(current.model_dump(mode="json"), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
