"""Reader-first gate for the explicit ``llm_membership`` writer.

The current deployed-app release becomes the rollback floor before the first write.
All live readers must declare v1 at that release. Checks only read configuration;
they never inspect customer questions, change a runtime endpoint, or invoke a model.
"""

from pathlib import Path
from typing import Any

import boto3
from deployed_commit import tag_commit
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


def _ready(environment: dict[str, Any], commit: str) -> bool:
    return environment.get(VERSION_KEY) == "1" and environment.get("KNORIA_COMMIT") == commit


def problems(api: dict[str, str], root: Path = ROOT) -> list[str]:
    """No override: an old reader can silently discard membership semantics."""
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
                or not _ready(config.get("Environment", {}).get("Variables", {}), commit)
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
                config.get("environmentVariables", {}), commit
            ):
                result.append(f"membership: {prefix} is not a ready v1 reader at deployed-app")
        return result
    except Exception:
        # AWS errors may contain names and endpoints; the gate needs only a verdict.
        return ["membership: cannot verify every live reader; writer activation is blocked"]
