"""Calling our own Lambda functions: waiting for what they return, or only starting them."""

import json
import threading
from typing import Any

import boto3
from botocore.config import Config

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "call": ("api", "worker"),
    "start": ("api", "worker"),
}
# Calls made together (the evidence reads) make their clients one at a time: boto3's
# default session is not safe to make clients from in several threads at once.
_making = threading.Lock()


def call(
    function_name: str,
    payload: dict[str, Any],
    *,
    read_timeout: int = 120,
    connect_timeout: int = 60,
) -> Any:
    """Run `function_name` and return what it returned. A function that raised raises here.

    Not retried: what our functions do on a call (a query, a capture) is not repeated
    unasked."""
    config = Config(
        read_timeout=read_timeout,
        connect_timeout=connect_timeout,
        retries={"total_max_attempts": 1},
    )
    with _making:
        client = boto3.client("lambda", config=config)
    response = client.invoke(FunctionName=function_name, Payload=json.dumps(payload).encode())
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
