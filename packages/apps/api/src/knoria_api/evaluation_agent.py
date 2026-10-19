"""A reference evaluation's case answered by the first-screen agent, privately.

The same turn a person's question is (knoria_api.agent_run.run_turn: AgentLoop, its
prompts, the shared MCP tools), over a copy of a backend's state in which everything a
turn writes is this answer's alone: its turns, conversation, questions and taught words
are in memory, knowledge is the run's version (read only), and what a read would cache
in the artifacts is kept here. Documents, collections and the project graph are read
from the deployment's stores. Its `ask` is answered by the evaluation's private runner
(CaseRunner): the run's scan budget, cancellation, pins and case knowledge apply.
"""

import asyncio
import logging
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import copy_context
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from starlette.datastructures import State

from adapters.models.agent_chat import ClaudeAgentModel
from application.knowledge.change_store import InMemoryChangeRepository
from application.knowledge.evaluation_capture import record_child_trace
from application.knowledge.evaluation_models import EvaluationRun
from application.knowledge.evaluation_runner import AgentAnswered, CaseRunner
from application.knowledge.knowledge_store import KnowledgeRepository, KnowledgeVersion
from application.knowledge.project_graph import ProjectGraph
from application.questions.agent_models import AgentTurn, TurnInput
from application.questions.agent_service import AgentService
from application.questions.agent_store import InMemoryTurnRepository
from application.questions.question_intake import ClarificationReply
from application.questions.question_store import (
    InMemoryConversationRepository,
    OntopRun,
    Question,
    update,
)
from application.settings import Settings
from core.query.answer import Answer
from knoria_api import agent_setup
from knoria_api.agent_run import run_turn
from knoria_api.chat_capabilities import project_agent_enabled
from knoria_api.knowledge_read_cache import KnowledgeReadCache

log = logging.getLogger(__name__)

# How often the agent's host reads its data questions while they are answered here.
POLL_SECONDS = 0.05


class PinnedKnowledge:
    """The project's knowledge as the run reads it: its version is the active one for the
    answer's whole turn, whatever is published meanwhile. Nothing is written."""

    def __init__(self, source: KnowledgeRepository, version: KnowledgeVersion) -> None:
        self._source, self._version = source, version

    def active(self, project_id: str) -> KnowledgeVersion | None:
        if project_id == self._version.project_id:
            return self._version
        return self._source.active(project_id)

    def pointer(self, project_id: str) -> int | None:
        if project_id == self._version.project_id:
            return self._version.version
        return self._source.pointer(project_id)

    def __getattr__(self, name: str) -> Any:
        if name in {"claim", "release", "put_version", "activate"}:
            raise RuntimeError("평가는 지식을 저장하지 않습니다.")
        return getattr(self._source, name)


class KeptHere:
    """The deployment's artifacts, read; what a read would write (the project graph's
    immutable caches) kept in this answer alone; the case's knowledge served for its
    version's snapshot when a candidate's changes make it no stored one."""

    def __init__(self, source: Any, served: dict[str, str] | None = None) -> None:
        self._source, self._local = source, dict(served or {})

    def get_json(self, key: str) -> str:
        if key in self._local:
            return self._local[key]
        found: str = self._source.get_json(key)
        return found

    def put_json(self, key: str, body: str) -> None:
        self._local[key] = body

    def delete(self, key: str) -> None:
        raise RuntimeError("평가는 운영 산출물을 삭제하지 않습니다.")


class Answering:
    """The data questions the agent's `ask` records, each answered by `runner` on a
    thread of its own as the question worker would: the agent's host waits for them."""

    def __init__(self, runner: CaseRunner) -> None:
        self.runner = runner
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="evaluation-ask")
        self._started: list[Future[Any]] = []

    def start(self, question: Question) -> None:
        event = {"project_id": question.project_id, "question_id": question.id}
        self._started.append(self._pool.submit(copy_context().run, self.runner.run, event))

    def compare(self, question: Question) -> None:
        none = OntopRun(status="failed", message="평가에서는 Ontop 비교를 하지 않습니다.")
        update(
            self.runner.questions,
            question.project_id,
            question.id,
            lambda q: q.model_copy(update={"ontop": none}),
        )

    def close(self) -> None:
        self._pool.shutdown(wait=True)
        for started in self._started:
            error = started.exception()
            if error is not None:
                log.error("evaluation.ask_failed error=%s", type(error).__name__)


class EvaluationAgent:
    """`base`: a backend whose state serves the agent's reads (the API's own app, or the
    evaluation worker's: knoria_api.mcp_backend); `settings`: the deployment's."""

    def __init__(self, base: FastAPI, settings: Settings) -> None:
        self.base, self.settings = base, settings

    def enabled(self, project_id: str, user: str) -> bool:
        """Whether this deployment answers `user`'s questions in the project through the
        agent: an evaluation of it then answers its cases the same way."""
        return project_agent_enabled(self._private(None, None, None), project_id, user)

    def __call__(
        self, runner: CaseRunner, run: EvaluationRun, question: str, replies: list[str]
    ) -> AgentAnswered:
        version = runner.knowledge.get(run.project_id, run.base_version)
        if version is None:
            raise LookupError(f"지식 v{run.base_version}이(가) 없습니다.")
        answering = Answering(runner)
        try:
            app = self._private(runner, version, answering)
            return asyncio.run(self._answer(app, runner, run, question, replies))
        finally:
            answering.close()

    def _private(
        self,
        runner: CaseRunner | None,
        version: KnowledgeVersion | None,
        answering: Answering | None,
    ) -> FastAPI:
        app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
        app.exception_handlers.update(self.base.exception_handlers)
        base = self.base.state
        app.state = State(dict(base._state))
        state = app.state
        state.realtime = None
        state.conversations = InMemoryConversationRepository()
        state.knowledge_changes = InMemoryChangeRepository()
        state.knowledge_read_cache = KnowledgeReadCache()
        turns = InMemoryTurnRepository()
        state.agent_turns_reader = turns
        if runner is not None and version is not None and answering is not None:
            served = (
                {version.snapshot_key: runner.case_snapshot.model_dump_json()}
                if runner.case_changed
                else {}
            )
            state.artifacts = KeptHere(base.artifacts, served)
            state.knowledge = PinnedKnowledge(base.knowledge, version)
            state.questions = runner.questions
            state.question_runner = runner
            state.question_starter = answering
            graph: ProjectGraph | None = getattr(base, "project_graph", None)
            if graph is not None:
                state.project_graph = ProjectGraph(
                    repository=graph.repository,
                    source_store=graph.source,
                    visible_documents=graph.documents,
                    artifacts=state.artifacts,
                    knowledge=state.knowledge,
                    records=graph.records,
                    changes=state.knowledge_changes,
                    access=graph.access,
                    capture=graph.capture,
                    context=graph.context,
                )
        agent_setup.attach(app, self.settings, turns=turns)
        # Whether the deployment answers through the agent, as its own backend says.
        for name in ("agent_chat", "document_chat"):
            if hasattr(base, name):
                setattr(state, name, getattr(base, name))
        return app

    async def _answer(
        self,
        app: FastAPI,
        runner: CaseRunner,
        run: EvaluationRun,
        question: str,
        replies: list[str],
    ) -> AgentAnswered:
        service: AgentService = app.state.agent_service
        # Its calls are counted by the runner's client (Counted): said once, as evaluation.
        model = ClaudeAgentModel(runner.choices, client=runner.model_client(), engine=None)
        user = run.requested_by
        asked = TurnInput(request_id=_request(), question=question, model_id=runner.model_id)
        turn = await asyncio.to_thread(service.create, run.project_id, user, asked)
        ran: list[AgentTurn] = []
        while True:
            # The case's day: relative periods count from it, as the engine path's do.
            turn.calendar_day = runner.case_pins.today
            claimed = await asyncio.to_thread(service.claim, turn)
            if claimed is None:
                raise RuntimeError("평가 질문을 시작하지 못했습니다.")
            await run_turn(
                app,
                service,
                model,
                claimed,
                poll_seconds=POLL_SECONDS,
                record_trace=record_child_trace,
            )
            ended = service.turns.get(run.project_id, claimed.id)
            assert ended is not None
            ran.append(ended)
            pending = _asked_back(runner, ended)
            if pending is None or len(ran) > len(replies):
                break
            again = TurnInput(
                request_id=_request(),
                question=ended.question,
                conversation_id=ended.conversation_id,
                model_id=runner.model_id,
                reply_to=pending,
                reply=ClarificationReply(text=replies[len(ran) - 1]),
            )
            turn = await asyncio.to_thread(service.create, run.project_id, user, again)
        return _answered(runner, ran)


def _request() -> str:
    return f"evaluation-{uuid4().hex}"


def _questions(runner: CaseRunner, turn: AgentTurn) -> list[Question]:
    """The data questions `turn` asked, its split parts after each, in the order asked."""
    found: list[Question] = []
    pending = list(dict.fromkeys(turn.question_ids))
    while pending:
        question = runner.questions.get(turn.project_id, pending.pop(0))
        if question is not None and question not in found:
            found.append(question)
            pending.extend(question.parts)
    return found


def _asked_back(runner: CaseRunner, turn: AgentTurn) -> str | None:
    """What a reply to `turn` answers: the turn's own clarification, else the data question
    it asked that the engine asked back; None: it asked nothing back."""
    if turn.status != "completed":
        return None
    if turn.clarification is not None:
        return turn.id
    waiting = [q for q in _questions(runner, turn) if q.status == "needs_clarification"]
    return waiting[-1].id if waiting else None


def _answered(runner: CaseRunner, turns: list[AgentTurn]) -> AgentAnswered:
    """The last turn's composed answer, as graded: its words; the status and rows of the
    data question it answered from (the last answered one), else of the last asked."""
    last = turns[-1]
    asked = [q for turn in turns for q in _questions(runner, turn)]
    billed = sum(q.answer.billed_bytes for q in asked if q.answer is not None)
    documents = sorted({id for turn in turns for id in turn.source_revisions})
    data = [q.answer for q in asked if q.answer is not None and not q.parts]
    rows = [a for a in data if a.status == "answered"]
    version = last.knowledge_version or 0
    if last.status != "completed":
        status = "cancelled" if last.status == "cancelled" else "failed"
        answer = Answer(
            question=last.question,
            status=status,
            message=last.error or "에이전트가 답을 끝내지 못했습니다.",
            knowledge_version=version,
        )
        return AgentAnswered(answer, len(turns), billed, documents)
    pending = _asked_back(runner, last)
    if pending is not None:
        engine = next(
            (a for a in reversed(data) if a.status == "needs_clarification"),
            None,
        )
        answer = Answer(
            question=last.question,
            status="needs_clarification",
            message=last.text,
            clarification=last.clarification
            or (engine.clarification if engine is not None else None),
            knowledge_version=version,
        )
        return AgentAnswered(answer, len(turns), billed, documents)
    if rows:
        answer = rows[-1].model_copy(update={"message": last.text, "question": last.question})
    elif data and last.text:
        # Every data question it asked was refused or failed: the engine's status stands.
        answer = data[-1].model_copy(update={"message": last.text, "question": last.question})
    else:
        answer = Answer(
            question=last.question,
            status="answered" if last.text else "failed",
            engine="agent",
            message=last.text,
            knowledge_version=version,
        )
    return AgentAnswered(answer, len(turns), billed, documents)
