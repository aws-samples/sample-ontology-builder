"""Operator commands against the deployed stack, using the same code paths as the API.

    uv run python scripts/knoria_ops.py sources
    uv run python scripts/knoria_ops.py analyze <project_id> <source_id> [--wait]
    uv run python scripts/knoria_ops.py run <project_id> <run_id>
    uv run python scripts/knoria_ops.py republish <project_id> <run_id>

Settings are read from the deployed API function's environment, so the script acts
on exactly what the API sees. Runs with the operator's AWS credentials (AWS_PROFILE).
"""

import argparse
import json
import os
import sys
import time

import boto3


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
    response = boto3.client("lambda").invoke(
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

    load_deployed_settings()
    from boto3.dynamodb.conditions import Attr

    from knoria_api.analysis import StepFunctionsStarter, start_run
    from knoria_api.analysis_store import DynamoAnalysisRepository
    from knoria_api.settings import get_settings
    from knoria_api.source_store import DynamoSourceRepository, Source

    settings = get_settings()
    runs = DynamoAnalysisRepository(settings.table_name)
    sources = DynamoSourceRepository(settings.table_name)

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
