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


def graph_dropper(function_name: str) -> Callable[[str, list[str]], None]:
    """The graph lives in its VPC: the graph loader drops the project's named graphs."""

    def drop(project_id: str, documents: list[str]) -> None:
        # The loader drops each version's graph in turn (versions are kept since F7): it
        # took up to six minutes on 2026-10-16, past the default wait. Wait as long as it
        # may run (10 minutes, app-stack.ts) less nothing: the erasure goes on after it.
        lambdas.call(
            function_name,
            {"project_id": project_id, "drop": documents},
            read_timeout=GRAPH_DROP_WAIT,
        )

    return drop


class LambdaEraseStarter:
    def __init__(self, function_name: str) -> None:
        self._name = function_name
        self._lambda = boto3.client("lambda")

    def start(self, project_id: str) -> None:
        lambdas.start(self._name, {"action": "delete_project", "project_id": project_id})
