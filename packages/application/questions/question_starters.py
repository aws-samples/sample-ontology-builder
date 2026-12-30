"""Work started in another Lambda: a question's answer (the worker, or inline locally),
its comparison through Ontop, the file of its whole result, the graph a knowledge version is
loaded into.
"""

import logging
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import copy_context
from threading import BoundedSemaphore
from typing import Any, Protocol

from application.questions.agent_store import TurnRepository
from application.questions.full_result import FullResults
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import OntopRun, Question, update

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,


class QuestionStarter(Protocol):
    def start(self, question: Question) -> None: ...
    def compare(self, question: Question) -> None:
        """Answer the question through Ontop too, beside the answer it has."""

    def full_result(self, question: Question) -> None:
        """Make the file of its answer's whole result (full_result.ask recorded it)."""

    def wake(self, project_id: str) -> None:
        """What answers the project's questions started before one is asked."""


def full_result_event(question: Question) -> dict[str, str]:
    """What the run of a whole result is told (full_result.FullResults.run): which of them."""
    asked = question.full_result
    return {
        "project_id": question.project_id,
        "question_id": question.id,
        "run": asked.id if asked is not None else "",
    }


def comparing(question: Question) -> bool:
    """Whether its comparison through Ontop is under way."""
    return question.ontop is not None and question.ontop.status == "running"


class InlineQuestionStarter:
    """Answers before returning. Local development and tests."""

    def __init__(self, runner: QuestionRunner, *, full_results: FullResults | None = None) -> None:
        self._runner = runner
        self._full_results = full_results

    def start(self, question: Question) -> None:
        # A synchronous caller cannot observe a preview before this returns.
        # Omit optional observation work rather than putting its cleanup on the
        # nonstreaming response's critical path.
        self._runner.run(
            {
                "project_id": question.project_id,
                "question_id": question.id,
                "calculation_previews": False,
            }
        )

    def compare(self, question: Question) -> None:
        none = OntopRun(status="failed", message="이 환경에는 Ontop이 없습니다.")
        update(
            self._runner.questions,
            question.project_id,
            question.id,
            lambda q: q.model_copy(update={"ontop": none}),
        )

    def full_result(self, question: Question) -> None:
        if self._full_results is None:
            raise LookupError("nowhere to keep the file of a whole result")
        self._full_results.run(full_result_event(question))

    def wake(self, project_id: str) -> None:
        """Nothing sleeps here: questions are answered in this process."""


class BackgroundQuestionStarter(InlineQuestionStarter):
    """Local development: keep a slow query run outside the MCP request timeout."""

    def __init__(
        self,
        runner: QuestionRunner,
        *,
        turns: TurnRepository | None = None,
        full_results: FullResults | None = None,
    ) -> None:
        super().__init__(runner, full_results=full_results)
        self._turns = turns
        # Never queue speculative work behind earlier turns or occupy the workers a
        # split needs for its own calculations. A busy worker means a regular ask.
        self._slot = BoundedSemaphore(1)
        self._early = ThreadPoolExecutor(max_workers=1, thread_name_prefix="local-planning")
        # Match the local runner's bounded split fan-out. A smaller pool queues
        # already-started siblings behind the first two and consumes their deadline.
        self._pool = ThreadPoolExecutor(
            max_workers=runner.parts_at_once, thread_name_prefix="local-question"
        )

    def ahead(self, project_id: str, turn_id: str) -> bool:
        from application.questions.ahead import begin

        if self._turns is None or not self._slot.acquire(blocking=False):
            return False
        try:
            job = self._early.submit(
                copy_context().run,
                begin,
                self._runner,
                self._turns,
                {"project_id": project_id, "turn_id": turn_id},
            )
        except Exception:
            self._slot.release()
            raise
        job.add_done_callback(lambda _: self._slot.release())
        job.add_done_callback(self._finished)
        return True

    def start(self, question: Question) -> None:
        event = {"project_id": question.project_id, "question_id": question.id}
        if self._turns is None:
            future = self._pool.submit(copy_context().run, self._runner.run, event)
        else:
            from application.questions.ahead import ask

            future = self._pool.submit(copy_context().run, ask, self._runner, event)
        future.add_done_callback(self._finished)

    def full_result(self, question: Question) -> None:
        # A query of the whole result outlasts the request that asked for it.
        future = self._pool.submit(copy_context().run, super().full_result, question)
        future.add_done_callback(self._finished)

    @staticmethod
    def _finished(future: Future[Any]) -> None:
        if not future.cancelled() and (error := future.exception()) is not None:
            logging.getLogger(__name__).error(
                "local.question_failed error=%s", type(error).__name__
            )

    def close(self, *, wait: bool = True) -> None:
        self._early.shutdown(wait=wait, cancel_futures=True)
        self._pool.shutdown(wait=wait, cancel_futures=True)
