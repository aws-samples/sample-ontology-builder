"""The evaluation Lambda: the worker's evaluation entry (knoria_worker.evaluation_worker),
its cases answered through the first-screen agent where the deployment answers the
project's questions so (knoria_api.evaluation_agent). Only this function's bundle holds
the agent's MCP stack; every other worker's leaves it out."""

from functools import cache
from typing import Any

from application.knowledge.evaluation_models import EvaluationRun
from application.knowledge.evaluation_runner import AgentAnswered, CaseRunner
from application.questions.question_store import Question
from application.settings import get_settings
from knoria_api.evaluation_agent import EvaluationAgent
from knoria_worker import analysis_worker
from knoria_worker.evaluation_worker import handler as admitted


class NoWorker:
    """The backend's own starter: never used (each answer starts its questions itself)."""

    def start(self, question: Question) -> None:
        raise RuntimeError("평가의 질문은 평가 안에서 답합니다.")

    def compare(self, question: Question) -> None:
        raise RuntimeError("평가의 질문은 평가 안에서 답합니다.")

    def full_result(self, question: Question) -> None:
        raise RuntimeError("평가의 질문은 평가 안에서 답합니다.")

    def wake(self, project_id: str) -> None:
        raise RuntimeError("평가의 질문은 평가 안에서 답합니다.")


@cache
def _agent() -> EvaluationAgent:
    from knoria_api.mcp_backend import backend

    settings = get_settings()
    return EvaluationAgent(backend(settings, starter=NoWorker()), settings)


class Agent:
    """The agent, its backend built the first time a run asks for it."""

    def enabled(self, project_id: str, user: str) -> bool:
        return _agent().enabled(project_id, user)

    def __call__(
        self, runner: CaseRunner, run: EvaluationRun, question: str, replies: list[str]
    ) -> AgentAnswered:
        return _agent()(runner, run, question, replies)

    def release(self) -> None:
        """The agent's run reads let go, where a run has built it (EvaluationAgent)."""
        if _agent.cache_info().currsize:
            _agent().release()


analysis_worker.answer_with_agent(Agent())


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    return admitted(event, context)
