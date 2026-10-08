"""Work started in another Lambda: a question's answer (the worker, or inline locally),
its comparison through Ontop, the graph a knowledge version is loaded into.
"""

from typing import Protocol

from application.questions.question_runner import QuestionRunner
from application.questions.question_store import OntopRun, Question, update

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,


class QuestionStarter(Protocol):
    def start(self, question: Question) -> None: ...
    def compare(self, question: Question) -> None:
        """Answer the question through Ontop too, beside the answer it has."""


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
