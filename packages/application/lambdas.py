"""Calling our own Lambda functions: waiting for what they return, or only starting them."""

import json
from typing import Any

import boto3
from botocore.config import Config

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "call": ("answerer", "api", "worker"),
    "start": ("api", "worker"),
}


def call(function_name: str, payload: dict[str, Any], *, read_timeout: int = 120) -> Any:
    """Run `function_name` and return what it returned. A function that raised raises here.

    Not retried: what our functions do on a call (a query, a capture) is not repeated
    unasked."""
    config = Config(read_timeout=read_timeout, retries={"total_max_attempts": 1})
    response = boto3.client("lambda", config=config).invoke(
        FunctionName=function_name, Payload=json.dumps(payload).encode()
    )
    body = json.loads(response["Payload"].read())
    if response.get("FunctionError"):
        message = body.get("errorMessage", body) if isinstance(body, dict) else body
        raise RuntimeError(f"{function_name}: {message}"[:1000])
    return body


def start(function_name: str, payload: dict[str, Any]) -> None:
    """Start `function_name` without waiting for it."""
    boto3.client("lambda").invoke(
        FunctionName=function_name, InvocationType="Event", Payload=json.dumps(payload).encode()
    )
