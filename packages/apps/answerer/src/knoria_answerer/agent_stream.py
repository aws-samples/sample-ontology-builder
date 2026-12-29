"""A durable agent task and any number of observers of its filtered display record."""

import asyncio
import logging
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from fastapi import FastAPI, HTTPException

from application.observing import polling_watch
from application.projects.access import Role, require
from application.questions.agent_loop import AgentModel
from application.questions.agent_models import (
    ENDED,
    AgentTurn,
    CalculationReady,
    ReadyPart,
    TurnView,
    passages_shown,
    view,
)
from application.questions.agent_service import AgentService
from application.questions.agent_steps import (
    PLAN_KINDS,
    narration_event,
    progress_event,
    progress_key,
    step_documents,
)
from application.questions.agent_store import LEASE_GRACE_SECONDS, TurnChanged
from application.questions.answer_scope import SAID_QUESTION, within_scope
from application.questions.execution_trace import keep as keep_trace
from application.questions.question_store import Question, as_served
from application.refusals import Refused
from knoria_answerer.stream import Services
from knoria_api.agent_run import earlier_context, run_turn, validate_sources
from knoria_api.auth import Principal
from knoria_api.questions import get_question
from knoria_api.realtime import Runtime

__all__ = ["AgentServices", "earlier_context", "launch", "stream", "validate_sources"]

_RUNNING: dict[str, asyncio.Task[None]] = {}
_OBSERVERS: dict[tuple[str, str], set[asyncio.Queue[TurnView]]] = {}
log = logging.getLogger(__name__)
# A private terminal save precedes its public projection. Wait briefly for that
# write; a missing projection is a reconnectable read failure, never an empty success.
PROJECTION_WAIT_SECONDS = 10.0
# Ended turns (project, id, revision) whose settled Question was served as stored after
# the wait: read again (the next frame of the stream, a reconnect), not waited for again.
_SERVED_AS_STORED: OrderedDict[tuple[str, str, int], None] = OrderedDict()
_SERVED_AS_STORED_MOST = 1024


async def changed(turn: AgentTurn) -> None:
    """Wake local observers without waiting for a polling interval.

    Only the public shape is queued. Each observer rechecks membership and the current
    widest scope before sending it. Bounded queues never hold up a disconnected reader's run.
    """
    shown = view(turn)
    for queue in _OBSERVERS.get((turn.project_id, turn.id), ()):
        queued = []
        while not queue.empty():
            queued.append(queue.get_nowait())
        # Drafts are cumulative. Keep the newest text in one model response instead
        # of making a slow observer replay every old fragment through its read checks.
        # Preserve transitions, narration, and completion as separate observations.
        if queued and (same_draft(queued[-1], shown) or initial_update(queued[-1], shown)):
            queued[-1] = shown
        else:
            queued.append(shown)
        for update in queued[-queue.maxsize :]:
            queue.put_nowait(update)


def same_draft(before: TurnView, after: TurnView) -> bool:
    return (
        before.status == after.status == "running"
        and bool(before.draft)
        and after.draft.startswith(before.draft)
        and before.id == after.id
        and before.conversation_id == after.conversation_id
        and before.revision <= after.revision
        and before.model_id == after.model_id
        and before.model_calls == after.model_calls
        and before.calls == after.calls
        and before.question_ids == after.question_ids
        and before.progress == after.progress
        and before.narration == after.narration
        and before.current_plans == after.current_plans
        and before.calculation_previews == after.calculation_previews
        and before.published_sections == after.published_sections
        and before.document_evidence == after.document_evidence
        and not (before.withheld or after.withheld)
        and not (before.cancel_requested or after.cancel_requested)
    )


def initial_update(before: TurnView, after: TurnView) -> bool:
    """An empty initial state can yield to its newer progress or first text only."""
    return (
        not before.draft
        and before.id == after.id
        and before.conversation_id == after.conversation_id
        and before.revision <= after.revision
        and before.model_calls <= after.model_calls
        and not (before.status == "running" and after.status == "queued")
        and after.progress[: len(before.progress)] == before.progress
        and all(
            turn.status in {"queued", "running"}
            and turn.model_calls <= 1
            and not (
                turn.calls
                or turn.question_ids
                or turn.narration
                or turn.published_sections
                or turn.document_evidence
                or turn.withheld
                or turn.cancel_requested
            )
            for turn in (before, after)
        )
    )


def take_update(
    updates: asyncio.Queue[TurnView], pending: TurnView | None, fallback: TurnView
) -> TurnView:
    # A blank state or an older cumulative draft may be held outside the queue
    # while fresh reads run. Advance to its latest text without crossing a transition.
    queued = [pending] if pending is not None else []
    while not updates.empty():
        queued.append(updates.get_nowait())
    if not queued:
        return fallback
    current = queued.pop(0)
    while queued and (initial_update(current, queued[0]) or same_draft(current, queued[0])):
        current = queued.pop(0)
    for update in queued:
        updates.put_nowait(update)
    return current


@dataclass
class AgentServices:
    base: Services
    model: AgentModel

    @property
    def agent(self) -> AgentService:
        result: AgentService = self.base.api.state.agent_service
        return result


async def read_current(
    services: AgentServices, principal: Principal, project: str, turn_id: str
) -> tuple[AgentTurn, Question]:
    """Independent guarded reads; the caller still checks current scope and pins."""
    api = services.base.api

    def projection() -> Question:
        return get_question(
            project,
            turn_id,
            principal,
            api.state.projects,
            api.state.questions,
            api.state.question_runner,
            services.agent.presented,
        )

    turn, question = await asyncio.gather(
        asyncio.to_thread(services.agent.get, project, turn_id, principal.sub),
        asyncio.to_thread(projection),
        return_exceptions=True,
    )
    if isinstance(turn, BaseException):
        raise turn
    if turn.status in ENDED:
        # get() may have settled terminal cleanup and written its projection while
        # the parallel read still saw the old (or missing) Question. Read after it.
        return turn, await asyncio.to_thread(projection)
    if isinstance(question, BaseException):
        raise question
    return turn, question


def terminal_projected(turn: AgentTurn, question: Question) -> bool:
    """A terminal private write may be visible before its Question write completes."""
    if turn.status not in ENDED:
        return True
    expected = turn.display()
    status = question.status == expected.status or (
        question.status == "clarified" and expected.status == "needs_clarification"
    )
    return (
        status
        and question.finished_at == expected.finished_at
        and question.answer == expected.answer
        and question.parts == expected.parts
        and question.error == expected.error
        and question.source_access_guard == expected.source_access_guard
        and question.answered_within == expected.answered_within
        and (question.cancel_requested or not expected.cancel_requested)
    )


class ProjectionPending(Exception):
    """A terminal turn's separate Question write has not reached the reader yet."""


@dataclass(frozen=True)
class SourceFrame:
    turn: AgentTurn
    question: Question
    readable: bool
    projection_ready: bool = True


def withheld_source(question: Question, reason: str = "source.access") -> Question:
    """A failed private source fence also removes words from the final Question."""
    hidden = {
        name: Question.model_fields[name].get_default(call_default_factory=True)
        for name in SAID_QUESTION
    }
    return as_served(
        question,
        {**hidden, "answer": None, "ontop": None, "parts": [], "withheld": reason},
    )


async def read_source_frame(
    services: AgentServices, principal: Principal, project: str, turn_id: str
) -> SourceFrame:
    """Read a source or terminal projection before its authoritative private owner.

    The turn repository uses a strongly consistent read, and the writer saves its
    private turn before its public Question. Reading in this order prevents a new
    source answer being re-scoped with an older private source_scope.
    """
    agent = services.agent
    try:
        question = await asyncio.to_thread(services.base.api.state.questions.get, project, turn_id)
    except Exception as error:
        question = error
    # Ownership/role errors keep precedence over a missing/failed Question read.
    turn = await asyncio.to_thread(agent.get, project, turn_id, principal.sub)
    if (turn.id, turn.project_id, turn.user) != (turn_id, project, principal.sub):
        raise Refused(404, "턴을 찾을 수 없습니다.")
    if turn.status in ENDED:
        # get() can finish terminal cleanup and update a previously absent projection.
        question = await asyncio.to_thread(services.base.api.state.questions.get, project, turn_id)
    if isinstance(question, Exception):
        raise question
    if question is None and turn.status in ENDED:
        raise ProjectionPending()
    if question is None or (
        question.id,
        question.project_id,
        question.conversation_id,
        question.asked_by,
    ) != (turn_id, project, turn.conversation_id, principal.sub):
        raise HTTPException(404, "질문을 찾을 수 없습니다.")

    def checked() -> SourceFrame:
        for _ in range(2):
            scope = agent.projects.scope_of(project, principal.sub)
            readable = agent.readable(turn, scope)
            shown = question
            if not readable:
                reason = (
                    "source.access"
                    if turn.source_scope is not None or turn.published_sections
                    else agent.unread(turn, scope)
                )
                shown = withheld_source(question, reason)
            elif question.source_access_guard:
                shown = (
                    question.model_copy(update={"answered_within": turn.source_scope})
                    if turn.source_scope is not None
                    else withheld_source(question)
                )
            shown = within_scope(
                shown, scope, services.base.api.state.question_runner.relations(project)
            )
            # No old grant survives a role/scope change during the evidence reads.
            current_scope = agent.projects.scope_of(project, principal.sub)
            require(agent.projects, project, principal.sub, Role.VIEWER)
            if current_scope == scope:
                return SourceFrame(turn, shown, readable, terminal_projected(turn, question))
        # Do not manufacture a partially redacted Question when authority keeps
        # changing: fail the observation and let an ordinary reconnect recheck it.
        raise Refused(409, "답변을 준비하는 동안 접근 범위가 바뀌었습니다. 다시 연결해 주세요.")

    return await asyncio.to_thread(checked)


async def source_frame(
    services: AgentServices, principal: Principal, project: str, turn_id: str
) -> SourceFrame:
    """A bounded read retry, never a model retry or an observer-written projection."""
    deadline = asyncio.get_running_loop().time() + PROJECTION_WAIT_SECONDS
    while True:
        try:
            frame = await read_source_frame(services, principal, project, turn_id)
        except ProjectionPending:
            frame = None
        late = asyncio.get_running_loop().time() >= deadline
        if frame is not None:
            if frame.projection_ready or frame.question.withheld or not frame.readable:
                return frame
            if frame.question.status != "running":
                # A settled Question that is not this release's display() of the turn: an
                # ended turn an older release wrote, or a Question changed since. Served as
                # stored after the wait; a running (or missing) one never stands for a
                # finished turn.
                served = (project, turn_id, frame.turn.revision)
                if served in _SERVED_AS_STORED:
                    return frame
                if late:
                    log.warning("agent.projection_differs turn=%s", turn_id)
                    _SERVED_AS_STORED[served] = None
                    while len(_SERVED_AS_STORED) > _SERVED_AS_STORED_MOST:
                        _SERVED_AS_STORED.popitem(last=False)
                    return frame
        if late:
            raise Refused(503, "답변 저장을 확인하지 못했습니다. 잠시 후 다시 연결해 주세요.")
        await asyncio.sleep(min(0.25, max(0.01, services.base.poll_seconds)))


def matches_frame(turn: AgentTurn, candidate: TurnView) -> bool:
    """A queued public shape cannot authorize its own newer revision or sections."""
    if (
        candidate.id != turn.id
        or candidate.conversation_id != turn.conversation_id
        or candidate.revision < 0
        or candidate.revision > turn.revision
        or candidate.model_calls > turn.model_calls
        or (candidate.status in ENDED and candidate.status != turn.status)
    ):
        return False
    current = view(turn)
    if not set(candidate.question_ids).issubset(current.question_ids):
        return False
    if (
        candidate.published_sections
        != current.published_sections[: len(candidate.published_sections)]
    ):
        return False
    return not candidate.document_evidence


def ready_event(
    api: FastAPI, principal: Principal, turn: AgentTurn, part: ReadyPart
) -> dict[str, Any] | None:
    """A settled part's `result_ready` event: the part as the public question filter shows
    it to this person now (the same read as its card's), or None when it shows nothing
    (withheld, no longer this turn's answered result)."""
    try:
        question = get_question(
            turn.project_id,
            part.part_id,
            principal,
            api.state.projects,
            api.state.questions,
            api.state.question_runner,
        )
    except HTTPException:
        return None
    if (
        question.withheld
        or question.status != "answered"
        or question.answer is None
        or question.agent_turn_id != turn.id
    ):
        return None
    return {
        "type": "result_ready",
        "turn_id": turn.id,
        "part_id": part.part_id,
        "call_id": part.call_id,
        "index": part.index,
        "of": part.of,
        "ready_at": part.ready_at.isoformat(),
        "elapsed_ms": max(0, int((part.ready_at - turn.created_at).total_seconds() * 1000)),
        "question": question.model_dump(mode="json"),
    }


def calculation_ready_event(
    api: FastAPI, principal: Principal, turn: AgentTurn, part: CalculationReady
) -> dict[str, Any] | None:
    """Revalidate the live calculation certificate and scope for every delivery."""
    try:
        question = get_question(
            turn.project_id,
            part.part_id,
            principal,
            api.state.projects,
            api.state.questions,
            api.state.question_runner,
        )
    except HTTPException:
        return None
    preview = question.calculation_preview
    if (
        question.withheld
        or question.status != "running"
        or question.cancel_requested
        or question.agent_turn_id != turn.id
        or preview is None
        or preview.id != part.preview_id
    ):
        return None
    return {
        "type": "calculation_ready",
        "turn_id": turn.id,
        "part_id": part.part_id,
        "call_id": part.call_id,
        "preview_id": preview.id,
        "ready_at": preview.created_at.isoformat(),
        "elapsed_ms": max(0, int((preview.created_at - turn.created_at).total_seconds() * 1000)),
        "question": question.model_dump(mode="json"),
    }


async def _work(services: AgentServices, turn: AgentTurn) -> None:
    ended = services.base.busy()
    try:
        await run_turn(
            services.base.api,
            services.agent,
            services.model,
            turn,
            poll_seconds=services.base.poll_seconds,
            changed=changed,
            record_trace=lambda trace: keep_trace(services.base.api.state.artifacts, trace),
            plan_ahead=getattr(services.base.api.state, "plan_ahead", False),
        )
    except Exception:
        log.exception("agent.session_failed turn=%s", turn.id)
        turn.status, turn.error = "failed", "에이전트 연결을 완료하지 못했습니다."
        turn.finished_at = datetime.now(UTC)
        # Its end is written only while it still holds the turn; then its children stop.
        with suppress(Refused):
            await asyncio.to_thread(services.agent.end, turn)
    finally:
        ended()


def launch(services: AgentServices, turn: AgentTurn) -> None:
    task = asyncio.create_task(_work(services, turn))
    _RUNNING[turn.id] = task

    def ended(done: asyncio.Task[None]) -> None:
        if _RUNNING.get(turn.id) is done:
            _RUNNING.pop(turn.id, None)
        if not done.cancelled():
            done.exception()  # retrieve errors even after the observer disconnected

    task.add_done_callback(ended)


def lapsed(lease_until: datetime) -> datetime:
    """When a runner's lease is another's to take: its end and the grace after it."""
    return lease_until + timedelta(seconds=LEASE_GRACE_SECONDS)


def wake_in(turn: AgentTurn, now: datetime, heartbeat: float) -> float:
    """Seconds until the stream reads the turn again unasked: its deadline, its lease's
    end or that lease lapsed (taken over), whichever comes first of those still ahead; a
    heartbeat when all have passed: never a wait of none, which reads the turn again at
    once, over and over (a deadline passed while its runner is still in a model call)."""
    lease = turn.lease_until
    times = (turn.deadline, lease, lapsed(lease) if lease else None)
    ahead = [t for t in times if t is not None and t > now]
    return (min(ahead) - now).total_seconds() if ahead else heartbeat


async def stream(
    services: AgentServices, user: str, project: str, turn_id: str
) -> AsyncIterator[dict[str, Any]]:
    from knoria_api.chat_capabilities import project_agent_enabled

    updates: asyncio.Queue[TurnView] | None = None
    observers = AsyncExitStack()
    try:
        turn = await asyncio.to_thread(services.agent.get, project, turn_id, user)
        if not await asyncio.to_thread(project_agent_enabled, services.base.api, project, user):
            yield {
                "type": "error",
                "code": "agent.off",
                "status": 409,
                "message": "이 프로젝트에서 사용할 수 있는 질문 경로가 없습니다.",
            }
            return
        updates = asyncio.Queue(maxsize=32)
        _OBSERVERS.setdefault((project, turn_id), set()).add(updates)
        api = services.base.api
        principal = Principal(user, user)
        realtime = cast(Runtime | None, getattr(api.state, "realtime", None))
        watch = realtime.watch(principal, project) if realtime else polling_watch
        claimed = await asyncio.to_thread(services.agent.claim, turn)
        if claimed is not None:
            # Local updates are already queued. A notification subscription can
            # take seconds to connect; it must not delay this authorized work.
            launch(services, claimed)
        # Subscribe before the initial snapshot so remote updates are covered too.
        changes = await observers.enter_async_context(
            watch("agent_turn", turn_id, services.base.poll_seconds)
        )
        if turn.status in ENDED or turn.source_scope is not None or turn.published_sections:
            initial = await source_frame(services, principal, project, turn_id)
            turn, shown = initial.turn, initial.question
        else:
            shown = await asyncio.to_thread(
                get_question,
                project,
                turn_id,
                principal,
                api.state.projects,
                api.state.questions,
                api.state.question_runner,
                services.agent.presented,
            )
        yield {
            "type": "accepted",
            "question_id": turn_id,
            "question": shown.model_dump(mode="json"),
            "model_id": turn.model_id,
            "model_fell_back": False,
        }
        seen: tuple[int, str] | None = None
        pending: TurnView | None = None
        # The additive events this connection sent (docs/engineering/agents.md).
        progressed = ""
        sent_sequence = 0
        narrated = 0
        offered: set[str] = set()
        previewed: set[str] = set()
        while True:
            frame: SourceFrame | None = None
            if turn.status in ENDED or turn.source_scope is not None or turn.published_sections:
                frame = await source_frame(services, principal, project, turn_id)
                turn, shown = frame.turn, frame.question
            else:
                # First public text keeps the existing overlapping startup reads.
                turn, shown = await read_current(services, principal, project, turn_id)
                # Source work can start/finish while this first parallel read runs.
                # Its new private context needs the same frame/terminal checks.
                if turn.status in ENDED or turn.source_scope is not None or turn.published_sections:
                    frame = await source_frame(services, principal, project, turn_id)
                    turn, shown = frame.turn, frame.question
            current = take_update(updates, pending, view(turn))
            pending = None
            # A first section or completion may arrive during the durable read.
            # Check its private pins and projection before publishing or enriching it.
            if current.revision > turn.revision and (
                frame or current.published_sections or current.status in ENDED
            ):
                frame = await source_frame(services, principal, project, turn_id)
                turn, shown = frame.turn, frame.question
                if current.revision > turn.revision:
                    current = view(turn)
            if frame and not matches_frame(turn, current):
                current = view(turn)
            if turn.status in ENDED and updates.empty():
                terminal = view(turn)
                if current != terminal:
                    # Keep the older queued transition, then deliver the checked end
                    # before answer/done. Emptying the queue is not completion.
                    updates.put_nowait(terminal)
            readable = (
                frame.readable if frame else await asyncio.to_thread(services.agent.readable, turn)
            )
            withheld = shown.withheld or ("" if readable else "access.narrowed")
            unread = turn.revision
            if withheld or turn.cancel_requested or turn.status in {"failed", "cancelled"}:
                unread = max(unread, current.revision)
                current = view(turn, withheld=withheld)
                while not updates.empty():
                    unread = max(unread, updates.get_nowait().revision)
            elif current.status == "completed":
                # Its answer's passages, of documents this reader may see now: never
                # in the queued shape, which no reader's access was checked for.
                readable_documents = await asyncio.to_thread(services.agent.passages_readable, turn)
                current = current.model_copy(
                    update={"document_evidence": passages_shown(turn, readable_documents)}
                )
            # Queued frames may replay old progress transitions. A calculation plan
            # is only the latest observed plan, never a historical narration line.
            # Use the same freshly authorized turn that fences this frame.
            current = current.model_copy(
                update={
                    "current_plans": ([] if withheld else view(turn).current_plans),
                    "calculation_previews": ([] if withheld else view(turn).calculation_previews),
                }
            )
            if seen != (current.revision, withheld) and (
                seen is None or current.revision >= seen[0] or withheld
            ):
                yield {
                    "type": "agent_turn",
                    "turn": current.model_dump(mode="json"),
                }
                seen = (current.revision, withheld)
            if not withheld:
                # Narration accumulates: each line once, in order, above the current step.
                for line in turn.narration:
                    if line.sequence > narrated and line.kind not in PLAN_KINDS:
                        yield narration_event(turn, line)
                        narrated = line.sequence
                # The documents its steps name, as this reader may see them now.
                named = step_documents(turn)
                visible = (
                    await asyncio.to_thread(services.agent.documents_readable, turn, named)
                    if named
                    else set()
                )
                step = progress_event(turn, readable_documents=visible)
                if (
                    step is not None
                    and step["sequence"] >= sent_sequence
                    and progressed != (key := progress_key(step))
                ):
                    yield step
                    progressed, sent_sequence = key, step["sequence"]
                for preview in turn.calculation_previews:
                    if preview.preview_id in previewed:
                        continue
                    latest = await asyncio.to_thread(services.agent.get, project, turn_id, user)
                    if latest.cancel_requested or latest.status in {"failed", "cancelled"}:
                        break
                    event = await asyncio.to_thread(
                        calculation_ready_event, api, principal, turn, preview
                    )
                    if event is not None:
                        previewed.add(preview.preview_id)
                        yield event
                for part in turn.ready:
                    if part.part_id in offered:
                        continue
                    # A stop that landed while the last event was being sent sends no more.
                    latest = await asyncio.to_thread(services.agent.get, project, turn_id, user)
                    if latest.cancel_requested or latest.status in {"failed", "cancelled"}:
                        break
                    offered.add(part.part_id)
                    ready = await asyncio.to_thread(ready_event, api, principal, turn, part)
                    if ready is not None:
                        yield ready
            if turn.status in ENDED and updates.empty():
                yield {
                    "type": "answer",
                    "question_id": turn_id,
                    "question": shown.model_dump(mode="json"),
                    "answer": shown.answer.model_dump(mode="json") if shown.answer else None,
                }
                yield {"type": "done", "question_id": turn_id}
                return
            if turn.lease_until and lapsed(turn.lease_until) < datetime.now(UTC):
                # Past its grace (agent_store.stalled's): a runner in one long model call
                # (thinking, then a tool call) renews nothing until it answers, and taking
                # it over then asks the same call again.
                reclaimed = await asyncio.to_thread(services.agent.claim, turn)
                if reclaimed:
                    launch(services, reclaimed)
            if not updates.empty() or unread > turn.revision:
                # An update not shown may be of a later turn than the one read, its end
                # too, and no other notice need come of it: that turn is read now.
                continue
            # Heartbeats keep the SSE alive without reading its full durable records.
            # A remote checkpoint, a local draft, or the existing lease/deadline wakes it.
            wake = wake_in(turn, datetime.now(UTC), services.base.heartbeat)
            changed_task = asyncio.create_task(changes.wait(wake))
            local_task = asyncio.create_task(updates.get())
            try:
                while True:
                    done, _ = await asyncio.wait(
                        [changed_task, local_task],
                        timeout=services.base.heartbeat,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if done:
                        if local_task in done:
                            pending = local_task.result()
                        if changed_task in done:
                            changed_task.result()
                        break
                    yield {"type": "working"}
            finally:
                for task in (changed_task, local_task):
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
    except (Refused, TurnChanged) as error:
        yield {
            "type": "error",
            "code": "agent.refused",
            "status": error.status_code if isinstance(error, Refused) else 409,
            "message": error.detail
            if isinstance(error, Refused)
            else "다른 실행이 이 턴을 처리 중입니다.",
        }
    finally:
        await observers.aclose()
        if updates is not None:
            listeners = _OBSERVERS.get((project, turn_id))
            if listeners is not None:
                listeners.discard(updates)
                if not listeners:
                    _OBSERVERS.pop((project, turn_id), None)
