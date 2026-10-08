"""Work started in another Lambda: a question's answer (the worker, or inline locally),
its comparison through Ontop, the graph a knowledge version is loaded into.
"""

import json
from collections.abc import Callable
from typing import Protocol

import boto3

from application import lambdas
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import OntopRun, Question, update

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "LambdaQuestionStarter": ("answerer", "api"),
}


def graph_loader(function_name: str) -> Callable[[str, int], None]:
    """Start loading a version into the graph without waiting: an answer does not need it."""

    def load(project_id: str, version: int) -> None:
        if function_name:
            lambdas.start(function_name, {"project_id": project_id, "version": version})

    return load


class QuestionStarter(Protocol):
    def start(self, question: Question) -> None: ...
    def compare(self, question: Question) -> None:
        """Answer the question through Ontop too, beside the answer it has."""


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

    def compare(self, question: Question) -> None:
        self._lambda.invoke(
            FunctionName=self._name,
            InvocationType="Event",
            Payload=json.dumps(
                {"action": "compare", "project_id": question.project_id, "question_id": question.id}
            ),
        )


def comparing(question: Question) -> bool:
    """Whether its comparison through Ontop is under way."""
    return question.ontop is not None and question.ontop.status == "running"


class InlineQuestionStarter:
    """Answers before returning. Local development and tests."""

    def __init__(self, runner: QuestionRunner) -> None:
        self._runner = runner

    def start(self, question: Question) -> None:
        self._runner.run({"project_id": question.project_id, "question_id": question.id})

    def compare(self, question: Question) -> None:
        none = OntopRun(status="failed", message="이 환경에는 Ontop이 없습니다.")
        update(
            self._runner.questions,
            question.project_id,
            question.id,
            lambda q: q.model_copy(update={"ontop": none}),
        )
