"""A question's answer, its comparison and the file of its whole result started in the worker
Lambda, a knowledge version loaded into the graph by its loader
(application.questions.question_starters)."""

import json
from collections.abc import Callable

import boto3

from adapters.execution import lambdas
from application.questions.question_store import Question

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "LambdaQuestionStarter": ("answerer", "api", "mcp"),
}


def graph_loader(function_name: str) -> Callable[[str, int], None]:
    """Start loading a version into the graph without waiting: an answer does not need it."""

    def load(project_id: str, version: int) -> None:
        if function_name:
            lambdas.start(function_name, {"project_id": project_id, "version": version})

    return load


class LambdaQuestionStarter:
    def __init__(self, function_name: str) -> None:
        self._name = function_name
        self._lambda = boto3.client("lambda")

    def start(self, question: Question) -> None:
        self._lambda.invoke(
            FunctionName=self._name,
            InvocationType="Event",
            Payload=json.dumps(
                {"action": "ask", "project_id": question.project_id, "question_id": question.id}
            ),
        )

    def wake(self, project_id: str) -> None:
        """The worker started, and what its questions of the project read first read,
        before one is asked (QuestionRunner.wake)."""
        self._lambda.invoke(
            FunctionName=self._name,
            InvocationType="Event",
            Payload=json.dumps({"action": "wake", "project_id": project_id}),
        )

    def ahead(self, project_id: str, turn_id: str) -> bool:
        """The worker begun on what the turn asks first, before its agent asks it
        (application.questions.ahead)."""
        self._lambda.invoke(
            FunctionName=self._name,
            InvocationType="Event",
            Payload=json.dumps({"action": "ahead", "project_id": project_id, "turn_id": turn_id}),
        )
        return True

    def compare(self, question: Question) -> None:
        self._lambda.invoke(
            FunctionName=self._name,
            InvocationType="Event",
            Payload=json.dumps(
                {"action": "compare", "project_id": question.project_id, "question_id": question.id}
            ),
        )

    def full_result(self, question: Question) -> None:
        asked = question.full_result
        self._lambda.invoke(
            FunctionName=self._name,
            InvocationType="Event",
            Payload=json.dumps(
                {
                    "action": "full_result",
                    "project_id": question.project_id,
                    "question_id": question.id,
                    "run": asked.id if asked is not None else "",
                }
            ),
        )
