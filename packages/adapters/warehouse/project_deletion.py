"""A project's Athena query executions listed and its Glue databases dropped, as its
deletion erases them (application.projects.project_deletion)."""

import contextlib
from collections.abc import Callable, Iterator
from typing import Any

import boto3
from botocore.config import Config

from application.projects.project_deletion import Execution

# Projects erased at once list one workgroup's history together, and ListQueryExecutions
# throttles at a few calls a second (six deletions at once hit it): wait and ask again.
_PATIENT = Config(retries={"mode": "adaptive", "max_attempts": 12})

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "athena_executions": ("worker",),
    "glue_dropper": ("worker",),
    "glue_existence": ("worker",),
}


def athena_executions(workgroup: str, client: Any = None) -> Iterator[Execution]:
    """The queries Athena still remembers of `workgroup` (it forgets after 45 days)."""
    athena = client or boto3.client("athena", config=_PATIENT)
    pages = athena.get_paginator("list_query_executions").paginate(WorkGroup=workgroup)
    for page in pages:
        ids = page.get("QueryExecutionIds", [])
        if not ids:
            continue
        found = athena.batch_get_query_execution(QueryExecutionIds=ids)
        for e in found.get("QueryExecutions", []):
            yield Execution(e["QueryExecutionId"], e.get("Query", ""))


def glue_dropper(client: Any = None) -> Callable[[str], list[str]]:
    glue = client or boto3.client("glue")

    def drop(database: str) -> list[str]:
        dropped: list[str] = []
        with contextlib.suppress(glue.exceptions.EntityNotFoundException):
            for page in glue.get_paginator("get_tables").paginate(DatabaseName=database):
                for table in page["TableList"]:
                    glue.delete_table(DatabaseName=database, Name=table["Name"])
                    dropped.append(table["Name"])
            glue.delete_database(Name=database)
        return dropped

    return drop


def glue_existence(client: Any = None) -> Callable[[str], bool]:
    """Whether a Glue database of the name is there (glue:GetDatabase)."""
    glue = client or boto3.client("glue")

    def exists(name: str) -> bool:
        try:
            glue.get_database(Name=name)
        except glue.exceptions.EntityNotFoundException:
            return False
        return True

    return exists
