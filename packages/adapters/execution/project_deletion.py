"""A project's graphs counted and dropped by the graph loader Lambda, its erasure started
in the worker (application.projects.project_deletion)."""

from collections.abc import Callable

import boto3

from adapters.execution import lambdas


def graph_counter(function_name: str) -> Callable[[str], int]:
    """How many named graphs of the project the graph loader finds (it only reads)."""

    def count(project_id: str) -> int:
        return int(lambdas.call(function_name, {"project_id": project_id, "count": True})["graphs"])

    return count


# The graph loader's own timeout (packages/infra/stacks/app-stack.ts, GraphLoader).
GRAPH_DROP_WAIT = 600
# Calls within one erasure: the worker lives 15 minutes, a call up to 10. What is left
# after them stops the erasure before its files and records, and the sweep erases again
# (project_deletion.redrive): each call drops what it can, none starts over.
GRAPH_DROP_CALLS = 2


class GraphsRemain(RuntimeError):
    """The project's graphs were not all dropped within this erasure's time."""


def graph_dropper(function_name: str) -> Callable[[str, dict[str, int]], None]:
    """The graph lives in its VPC: the graph loader drops the project's named graphs, the
    documents' to the latest version of each."""

    def drop(project_id: str, documents: dict[str, int]) -> None:
        remaining = 0
        for _ in range(GRAPH_DROP_CALLS):
            result = lambdas.call(
                function_name,
                {"project_id": project_id, "drop": documents},
                read_timeout=GRAPH_DROP_WAIT,
            )
            remaining = int(result.get("remaining", 0))
            if remaining == 0:
                return
        raise GraphsRemain(f"{remaining} graphs left to drop")

    return drop


class LambdaEraseStarter:
    def __init__(self, function_name: str) -> None:
        self._name = function_name
        self._lambda = boto3.client("lambda")

    def start(self, project_id: str) -> None:
        lambdas.start(self._name, {"action": "delete_project", "project_id": project_id})
