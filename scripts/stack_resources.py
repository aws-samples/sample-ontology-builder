"""One resource of the deployed app stack, by its type and logical-ID prefix.

DescribeStackResources returns at most 100 resources and the app stack holds more
(about 220): a function added late (OperatorWorker) was not in that page.
ListStackResources is paged, so every page is read.
"""

import os
from typing import Any

import boto3

# The app stack of the install the operator's profile reaches: one of an install id
# (Knoria-apne2-App, deploy.sh --install-id) is named so with KNORIA_APP_STACK.
STACK = os.environ.get("KNORIA_APP_STACK", "Knoria-App")


def stack_resource(kind: str, prefix: str, client: Any = None) -> str:
    """The physical ID of the one `kind` (AWS::Lambda::Function, ...) resource whose
    logical ID starts with `prefix`; none or several is an error."""
    client = client or boto3.client("cloudformation")
    found: list[str] = [
        r["PhysicalResourceId"]
        for page in client.get_paginator("list_stack_resources").paginate(StackName=STACK)
        for r in page["StackResourceSummaries"]
        if r["ResourceType"] == kind and r["LogicalResourceId"].startswith(prefix)
    ]
    if len(found) != 1:
        raise LookupError(f"{STACK}: {len(found)} {kind} resources named {prefix}*, not one")
    return found[0]
