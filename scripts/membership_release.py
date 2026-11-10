"""Reader-first gate and the last step before enabling membership writes.

Readiness checks are read-only. Only --before-deploy may record the first activation
tag after they pass; it does not update AWS resources or inspect customer questions.
"""

import argparse
import os
import sys
from pathlib import Path
from typing import Any

import boto3
from deployed_commit import tag_commit
from membership_activation import WRITE_KEY, Unknown, activated, deployed_writes, mark, read, switch
from rollback_to import membership_reader
from stack_resources import STACK

ROOT = Path(__file__).resolve().parents[1]
VERSION_KEY = "KNORIA_MEMBERSHIP_READER_VERSION"
FUNCTIONS = (
    "ApiFunction",
    "AnalysisWorker",
    "OperatorWorker",
    "EvaluationWorker",
    "JsonPrepareWorker",
    "GraphLoader",
    "McpQuestionWorker",
    "ChatQuestionWorker",
)
RUNTIMES = ("Answerer", "Evaluator", "Steward")


def _resources() -> list[dict[str, Any]]:
    client = boto3.client("cloudformation")
    return [
        resource
        for page in client.get_paginator("list_stack_resources").paginate(StackName=STACK)
        for resource in page["StackResourceSummaries"]
    ]


def _one(resources: list[dict[str, Any]], kind: str, prefix: str) -> str:
    found = [
        resource["PhysicalResourceId"]
        for resource in resources
        if resource["ResourceType"] == kind and resource["LogicalResourceId"].startswith(prefix)
    ]
    if len(found) != 1 or not isinstance(found[0], str):
        raise ValueError("reader resource is absent or ambiguous")
    return found[0]


def _ready(environment: dict[str, Any], commit: str, *, first_activation: bool) -> bool:
    writing = deployed_writes(environment)
    return (
        environment.get(VERSION_KEY) == "1"
        and environment.get("KNORIA_COMMIT") == commit
        and (not first_activation or not writing)
    )


def problems(api: dict[str, str], root: Path = ROOT, *, write_enabled: bool = True) -> list[str]:
    """No override: an old reader can silently discard membership semantics."""
    try:
        was_activated = activated(api, root)
    except Unknown as error:
        return [str(error)]
    if not write_enabled:
        if was_activated and not membership_reader(root):
            return ["membership: activated storage requires a v1-compatible candidate"]
        return []
    commit = tag_commit(root)
    if not commit or api.get("KNORIA_COMMIT") != commit:
        return ["membership: deployed-app must identify the running reader release"]
    if not membership_reader(root) or not membership_reader(root, ref=commit):
        return ["membership: the candidate and rollback release must both read membership v1"]
    try:
        resources = _resources()
        functions = boto3.client("lambda")
        runtimes = boto3.client("bedrock-agentcore-control")
        required = [*FUNCTIONS]
        if any(
            item["ResourceType"] == "AWS::Lambda::Function"
            and item["LogicalResourceId"].startswith("McpFunction")
            for item in resources
        ):
            required.append("McpFunction")  # installs without remote MCP have no such reader
        result = []
        for prefix in required:
            config = functions.get_function_configuration(
                FunctionName=_one(resources, "AWS::Lambda::Function", prefix)
            )
            if (
                config.get("State") != "Active"
                or config.get("LastUpdateStatus") != "Successful"
                or not _ready(
                    config.get("Environment", {}).get("Variables", {}),
                    commit,
                    first_activation=not was_activated,
                )
            ):
                result.append(f"membership: {prefix} is not a ready v1 reader at deployed-app")
        for prefix in RUNTIMES:
            runtime_id = _one(resources, "AWS::BedrockAgentCore::Runtime", prefix).rsplit("/", 1)[
                -1
            ]
            endpoint = runtimes.get_agent_runtime_endpoint(
                agentRuntimeId=runtime_id, endpointName="DEFAULT"
            )
            live = endpoint.get("liveVersion")
            if (
                endpoint.get("status") != "READY"
                or not live
                or endpoint.get("targetVersion", live) != live
            ):
                result.append(f"membership: {prefix} reader endpoint is not settled")
                continue
            config = runtimes.get_agent_runtime(agentRuntimeId=runtime_id, agentRuntimeVersion=live)
            if config.get("status") != "READY" or not _ready(
                config.get("environmentVariables", {}),
                commit,
                first_activation=not was_activated,
            ):
                result.append(f"membership: {prefix} is not a ready v1 reader at deployed-app")
        return result
    except Exception:
        # AWS errors may contain names and endpoints; the gate needs only a verdict.
        return ["membership: cannot verify every live reader; writer activation is blocked"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--before-deploy", action="store_true")
    mode.add_argument(
        "--all-stacks", action="store_true", help="all-stack bootstrap never enables writes"
    )
    args = parser.parse_args()
    from deployed_commit import deployed_env

    try:
        enabled = switch(os.environ.get(WRITE_KEY, "0"))
        if os.environ.get("KNORIA_SPEC_ENGINE") == "llm_membership" and not enabled:
            raise Unknown("membership: llm_membership requires writes=1")
        if args.all_stacks:
            if enabled:
                raise Unknown(
                    "membership: all-stack deployment requires writes=0; "
                    "enable writes through deploy-app after reader readiness is verified"
                )
            # A bootstrap has no deployed API to read. It cannot write membership.
            # Existing activation history still protects old persisted meanings.
            if read() and not membership_reader(ROOT):
                raise Unknown("membership: activated storage requires a v1-compatible candidate")
            print("membership: all-stack deployment keeps writes disabled")
            return 0
        failures = problems(deployed_env(), write_enabled=enabled)
        if failures:
            for failure in failures:
                print(failure, file=sys.stderr)
            return 1
        if args.before_deploy and enabled:
            mark()
        print("membership: write admission and activation history verified")
        return 0
    except Unknown as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
