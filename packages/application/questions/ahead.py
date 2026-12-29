"""Plan at most the first model request of a new conversation, while its agent reads it.

A rehearsal never publishes, starts a path or executes SQL. The run still has to
claim the admitted question and re-read its own scope, sources and knowledge. Only
its first identical request can consume the reply. A model response the run did
not consume is counted separately (cost_metrics, AHEAD).

If the early worker fails or never arrives, the ordinary worker takes the question.
"""

import hashlib
import json
import logging
import time
from collections.abc import Callable
from concurrent.futures import Future
from contextvars import copy_context
from copy import deepcopy
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime
from threading import Lock, Thread
from typing import Any, Protocol

from application.questions import cost_metrics
from application.questions.agent_models import AgentTurn, asked_first
from application.questions.question_intake import QuestionInput, recorded
from application.questions.question_runner import HELD, QuestionRunner
from application.questions.question_store import AnsweredScope, Question, QuestionRepository
from core.query.execution_trace import Trace, model_input, span, tracing
from core.query.path import Path, PathAnswer
from core.query.table_pick_cache import request_key
from core.stopping import Cancelled, Spent

log = logging.getLogger(__name__)

RUNS_AS = {"_Rehearsing": ("worker",), "_Rehearsed": ("worker",)}

# The use its unread replies are said under (cost_metrics).
AHEAD = "ahead"
# How long the turn's first question is waited for: an agent's first response takes 1 to 3 s.
WAITS_S = 20.0
# How often it is looked for, and the turn read for whether it will still ask it.
LOOKS_S = 0.05
TURN_LOOKS_S = 0.5
# How long the question's own worker leaves the one begun before it to take the question,
# which finds it within one look.
LEFT_S = 0.6
# What of a span is the span's own, not what it observed.
_OF_A_SPAN = {"id", "parent_id", "kind", "start_ms", "elapsed_ms", "cpu_ms", "status", "error_type"}


@dataclass
class _Sent:
    """A request a rehearsal sent: when, its reply once it comes, and what its call was
    observed as (a trace of its own: a rehearsal has none)."""

    observed: Trace
    at: float = field(default_factory=time.monotonic)
    reply: Future[Any] = field(default_factory=Future)
    read: bool = False

    @property
    def failed(self) -> bool:
        return self.reply.done() and self.reply.exception() is not None


class TurnReader(Protocol):
    def get(self, project_id: str, turn_id: str) -> AgentTurn | None: ...


class Replies:
    """One model request per rehearsal, consumed at most once by the actual run.

    A miss is final. A later request in the run cannot borrow a reply intended
    for its first step. The lock never covers a model call or a wait.
    """

    def __init__(self, identity: dict[str, str]) -> None:
        self._identity = identity
        self._sent: _Sent | None = None
        self._key: str | None = None
        self._over = False
        self._lock = Lock()

    def begin(self, request: dict[str, Any]) -> _Sent | None:
        key = _digest(request)
        with self._lock:
            if self._over or self._sent is not None or key is None:
                return None
            self._key = key
            self._sent = _Sent(Trace(dict(self._identity)))
            return self._sent

    def read(self, request: dict[str, Any]) -> _Sent | None:
        with self._lock:
            self._over = True
            sent, key = self._sent, self._key
            self._key = None
            if sent is None or not key or key != _digest(request) or sent.failed:
                return None
            sent.read = True
            return sent

    def over(self) -> bool:
        with self._lock:
            return self._over

    def end(self) -> None:
        with self._lock:
            self._over = True

    def unread(self) -> dict[str, int]:
        """Count unused work only after the early call and the run both ended."""
        sent = self._sent
        if sent is None or sent.read:
            return {}
        spent = Spent()
        error = sent.reply.exception()
        spent.add(sent.reply.result() if error is None else getattr(error, "response", None))
        return spent.tokens

    def counts(self) -> dict[str, int]:
        sent = self._sent
        return {"sent": int(sent is not None), "read": int(sent is not None and sent.read)}


def _digest(request: dict[str, Any]) -> str | None:
    """Do not equate an unsupported SDK argument with its string representation."""
    try:
        said = json.dumps(request, ensure_ascii=False, allow_nan=False)
        return hashlib.sha256(said.encode()).hexdigest()
    except TypeError, ValueError:
        return None


class _Rehearsing:
    """Hold a single reply in memory until the ordinary question claims it."""

    def __init__(self, client: Any, replies: Replies, allowed: Callable[[], bool]) -> None:
        self.client, self.replies, self.allowed = client, replies, allowed

    def __getattr__(self, name: str) -> Any:
        return getattr(self.client, name)

    def table_pick_cache_key(self, request: dict[str, Any]) -> Any:
        return request_key(self.client, request)

    def converse(self, **request: Any) -> Any:
        # Scope and ownership may have changed while preparing the catalog.
        if self.replies.over() or not self.allowed():
            raise Cancelled()
        sent = self.replies.begin(request)
        if sent is None:
            raise Cancelled()
        try:
            with tracing(sent.observed):
                reply = self.client.converse(**request)
        except BaseException as error:
            sent.reply.set_exception(error)
            raise
        sent.reply.set_result(reply)
        # Only the claimed run parses this response or populates shared caches.
        raise Cancelled()


class _Rehearsed:
    """The model client the question's own run asks: a request its rehearsal sent is
    answered by the reply that one got, waited for if it is still to come."""

    def __init__(self, client: Any, replies: Replies) -> None:
        self.client, self.replies = client, replies

    def __getattr__(self, name: str) -> Any:
        return getattr(self.client, name)

    def table_pick_cache_key(self, request: dict[str, Any]) -> Any:
        return request_key(self.client, request)

    def converse(self, **request: Any) -> Any:
        sent = self.replies.read(request)
        if sent is None:
            return self.client.converse(**request)
        ahead_ms = round((time.monotonic() - sent.at) * 1000, 3)
        try:
            # Its call as it was observed, and how long before this it was sent: what this
            # span lasted is what the question still waited for it.
            with span("model", **model_input(request), ahead_ms=ahead_ms) as record:
                reply = sent.reply.result()
                record.update(_observed(sent.observed))
        except (Cancelled, Exception) as error:
            sent.read = False
            log.warning("question.ahead_unanswered error=%s", type(error).__name__)
            return self.client.converse(**request)
        return deepcopy(reply)


def _observed(trace: Trace) -> dict[str, Any]:
    """What was observed of the provider's call, as the span it was observed in said it."""
    spans = [s for s in trace.payload()["spans"] if s["kind"] == "model"]
    return {k: v for k, v in spans[-1].items() if k not in _OF_A_SPAN} if spans else {}


class _Unsaved:
    """The stored questions as a rehearsal reads them: its own among them, as one stored
    would be; nothing written."""

    def __init__(self, stored: QuestionRepository, own: Question, over: Callable[[], bool]) -> None:
        self._stored, self._own, self._over = stored, own, over

    def get(self, project_id: str, question_id: str) -> Question | None:
        if question_id != self._own.id:
            return self._stored.get(project_id, question_id)
        return self._own.model_copy(update={"cancel_requested": self._over()})

    def in_conversation(self, project_id: str, conversation_id: str) -> list[Question]:
        found = self._stored.in_conversation(project_id, conversation_id)
        return [*(q for q in found if q.id != self._own.id), self._own]

    def list(self, project_id: str, limit: int) -> list[Question]:
        return self._stored.list(project_id, limit)

    def put(self, question: Question) -> None:
        """Nothing of a rehearsal is kept."""

    def reserve(self, question: Question) -> None:
        """Nor is it one of the questions its person has running."""


def _no_data(*_: Any, **__: Any) -> Any:
    """A rehearsal ends at its first query: the question's own run makes it."""
    raise Cancelled()


class _Rehearsal(QuestionRunner):
    """The runner over a question no one has asked yet: planned by the QuerySpec's writer,
    and ended at the first query, or where another path would be tried."""

    @classmethod
    def of(
        cls,
        runner: QuestionRunner,
        question: Question,
        replies: Replies,
        allowed: Callable[[], bool],
    ) -> _Rehearsal:
        heard = runner.through(lambda client: _Rehearsing(client, replies, allowed))
        parts = {part.name: getattr(heard, part.name) for part in fields(heard)}
        return cls(
            **parts
            | {
                "questions": _Unsaved(heard.questions, question, replies.over),
                "query_factory": _no_data,
                "scoped_query": None if heard.scoped_query is None else _no_data,
                "evidence": None,
                "request_index": None,
                "operational": False,
            }
        )

    def _newest(self, *args: Any, **kwargs: Any) -> dict[str, dict[str, Any]]:
        # Never even mark a data clock as measured on a speculative read.
        raise Cancelled()

    def later(self, *args: Any, **kwargs: Any) -> list[Path]:
        def ended(*_: Any) -> PathAnswer:
            raise Cancelled()

        return [Path(path.engine, ended) for path in super().later(*args, **kwargs)]

    def _answered(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return super()._answered(*args, **kwargs)
        except Cancelled:
            return {"status": "rehearsed"}


def rehearsed(turn: AgentTurn) -> Question:
    """The question the turn's agent asks when it asks what the person wrote, as its intake
    records it (knoria_api.agent_intake.ask)."""
    return recorded(
        turn.project_id,
        turn.conversation_id,
        turn.user,
        QuestionInput(question=turn.question, response_language=turn.response_language),
        turn.model_id,
        question_id=turn.first_question_id,
        agent_turn_id=turn.id,
        reference_day=turn.reference_day,
        # The API admitted no history. The ordinary intake independently
        # reconstructs the person's words and their stated identity.
        person_words=turn.question.strip(),
    )


def _rehearse(
    runner: QuestionRunner, turns: TurnReader, turn: AgentTurn, question: Question, replies: Replies
) -> None:
    try:
        planning = _Rehearsal.of(runner, question, replies, lambda: _current(runner, turns, turn))
        scope = planning.scopes(question.project_id, question.asked_by)
        if AnsweredScope.of(scope) != turn.scope or not runner.project_open(turn.project_id):
            return
        planning._answer(question, scope)
    except Cancelled:
        pass
    except Exception as error:
        # Its question's own run meets it too, and says it.
        log.info("question.ahead_failed turn=%s error=%s", turn.id, type(error).__name__)
    finally:
        replies.end()


def begin(runner: QuestionRunner, turns: TurnReader, event: dict[str, Any]) -> dict[str, Any]:
    """The first question of the turn `event` names rehearsed while its agent reads it, then
    run once the agent has asked it. A turn that will not ask it (it called another tool,
    answered, was stopped) is left as soon as that is seen."""
    project_id, turn_id = event["project_id"], event["turn_id"]
    turn = turns.get(project_id, turn_id)
    if (
        not turn
        or turn.id != turn_id
        or turn.project_id != project_id
        or _left(turn)
        or runner.questions.get(project_id, turn.first_question_id) is not None
    ):
        return {"status": "skipped"}
    question_id = turn.first_question_id
    replies = Replies({"project_id": project_id, "turn_id": turn_id, "ahead": question_id})
    planned = rehearsed(turn)
    # The optional provider budget and stop controls belong to the invocation.
    # Thread defaults depend on the Python build. Carry them explicitly.
    rehearsal = Thread(
        target=copy_context().run,
        args=(_rehearse, runner, turns, turn, planned, replies),
        daemon=True,
    )
    rehearsal.start()
    status = "unasked"
    try:
        if _asked(runner, turns, turn, planned):
            running = runner.through(lambda client: _Rehearsed(client, replies))
            ran = running.run({"project_id": project_id, "question_id": question_id})
            status = str(ran["status"])
    finally:
        replies.end()
        rehearsal.join()
        unread = replies.unread()
        counts = replies.counts()
        if runner.operational and counts["sent"] > counts["read"]:
            model_id = runner.pick(turn.model_id).model_id
            if any(unread.values()):
                cost_metrics.spent(unread, model_id, AHEAD)
            else:
                cost_metrics.unmeasured(model_id, AHEAD)
        said = counts | {"unread_tokens": unread}
        log.info("question.ahead turn=%s status=%s %s", turn_id, status, json.dumps(said))
    return {"status": status}


def _left(turn: AgentTurn) -> bool:
    """Only a live original claim can still ask the question being planned."""
    now = datetime.now(UTC)
    if (
        turn.status not in {"running", "waiting"}
        or turn.cancel_requested
        or not turn.lease
        or not turn.lease_until
        or turn.lease_until <= now
        or turn.deadline <= now
        or turn.reply_to
        or turn.reply
        or turn.reply_batch
        or turn.continuation_of
        or turn.source_scope
        or turn.source_revisions
        or turn.collection_revisions
        or turn.model_calls > 1
        or len(turn.calls) > 1
        or turn.knowledge_version is None
    ):
        return True
    if not turn.calls:
        return False
    call = turn.calls[0]
    return (
        call.name != "ask"
        or call.question_id != turn.first_question_id
        or call.arguments != {"question": turn.question}
        or call.status in {"failed", "completed"}
    )


def _current(
    runner: QuestionRunner, turns: TurnReader, turn: AgentTurn, *, admitted: bool = False
) -> bool:
    """Re-read the exact turn and owner before planning and before taking its question."""
    live = turns.get(turn.project_id, turn.id)
    if (
        live is None
        or _left(live)
        or (live.project_id, live.conversation_id, live.id, live.user, live.lease, live.question)
        != (turn.project_id, turn.conversation_id, turn.id, turn.user, turn.lease, turn.question)
        or (admitted and (not live.calls or live.calls[0].status not in {"running", "waiting"}))
        or turn.scope != live.scope
        or turn.knowledge_version != live.knowledge_version
        or (live.model_id, live.response_language, live.reference_day)
        != (turn.model_id, turn.response_language, turn.reference_day)
        or not runner.project_open(turn.project_id)
    ):
        return False
    active = runner.knowledge.active(turn.project_id)
    return (
        active is not None
        and active.version == turn.knowledge_version
        and AnsweredScope.of(runner.scopes(turn.project_id, turn.user)) == turn.scope
    )


def _asked(runner: QuestionRunner, turns: TurnReader, turn: AgentTurn, planned: Question) -> bool:
    """A real, authorized ask must have entered the ordinary question repository."""
    until = time.monotonic() + WAITS_S
    look = time.monotonic() + TURN_LOOKS_S
    while time.monotonic() < until:
        question = runner.questions.get(turn.project_id, turn.first_question_id)
        if question is not None:
            return (
                question.status == "running"
                and not question.cancel_requested
                and not question.parent_id
                and question.term_answer is None
                and question.id == turn.first_question_id
                and question.agent_turn_id == turn.id
                and question.project_id == turn.project_id
                and question.conversation_id == turn.conversation_id
                and question.asked_by == turn.user
                and question.model_id == turn.model_id
                and question.question == turn.question
                and question.reference_day == turn.reference_day
                and question.person_words == planned.person_words
                and question.asked_as == planned.asked_as
                and question.response_language == turn.response_language
                and _current(runner, turns, turn, admitted=True)
            )
        if (now := time.monotonic()) >= look:
            live = turns.get(turn.project_id, turn.id)
            if live is None or live.lease != turn.lease or _left(live):
                return False
            look = now + TURN_LOOKS_S
        time.sleep(LOOKS_S)
    return False


def ask(runner: QuestionRunner, event: dict[str, Any]) -> dict[str, Any]:
    """The question `event` names, run; one its turn's agent asked first is left a moment
    (LEFT_S) to the worker begun before it, which has it read already."""
    project_id, question_id = event["project_id"], event["question_id"]
    until = time.monotonic() + LEFT_S
    while (question := runner.questions.get(project_id, question_id)) is not None:
        if not asked_first(question):
            break
        if question.status != "running":
            return {"status": question.status}
        if question.lease is not None and question.lease.until > datetime.now(UTC):
            return {"status": HELD}
        # On redelivery a dead worker can have left a start time. Let the runner's
        # conditional claim decide who resumes it without another grace period.
        if question.started_at is not None or time.monotonic() >= until:
            break
        time.sleep(LOOKS_S)
    return runner.run(event)
