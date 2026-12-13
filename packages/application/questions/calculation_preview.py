"""A checked calculation published while its owning worker finishes evidence.

The question remains running, owns its admission slot and keeps its lease. A preview
is not a final answer, never a reason for the agent to stop waiting, and never a
substitute for the final spend write.
"""

import logging
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from datetime import UTC, datetime
from uuid import uuid4

from application.questions.question_store import (
    AnsweredScope,
    PendingCalculation,
    Question,
    QuestionRepository,
    holds,
    update,
    with_progress,
)
from core.query.answer import Answer, unresolved_empty_answer
from core.query.firewall import DataScope

log = logging.getLogger(__name__)

_jobs: ContextVar[ThreadPoolExecutor | None] = ContextVar("calculation_preview_jobs", default=None)
_disabled: ContextVar[bool] = ContextVar("calculation_previews_disabled", default=False)


@contextmanager
def observing(*, enabled: bool = True) -> Iterator[None]:
    """Own observation jobs; synchronous descendants inherit disabled observation."""
    disabled = _disabled.get() or not enabled
    inherited = _disabled.set(disabled)
    try:
        if disabled:
            token = _jobs.set(None)
            try:
                yield
            finally:
                _jobs.reset(token)
            return
        # ThreadPoolExecutor starts no thread until a slow evidence read submits work.
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="calculation-preview") as pool:
            token = _jobs.set(pool)
            try:
                yield
            finally:
                _jobs.reset(token)
    finally:
        _disabled.reset(inherited)


def defer(callback: Callable[[], None]) -> None:
    """Enqueue only optional observation I/O; evidence and finalization keep running."""
    pool = _jobs.get()
    if pool is None:
        return

    def run() -> None:
        try:
            callback()
        except Exception:
            log.exception("question.calculation_preview_observation_failed")

    pool.submit(copy_context().run, run)


def eligible(answer: Answer) -> bool:
    """The same incomplete-result exclusions as the agent's settled data contract."""
    if (
        answer.status != "answered"
        or not answer.sql
        or answer.refusal is not None
        or answer.clarification is not None
        or any(fallthrough.kind == "doubted" for fallthrough in answer.fallthrough)
        or unresolved_empty_answer(answer).status != "answered"
    ):
        return False
    return not any(
        (note.code == "across.figures_unmet" and note.params.get("figures"))
        or (note.code == "service.assumed" and note.params.get("others"))
        for note in answer.notes
    )


def active(question: Question, now: datetime | None = None) -> PendingCalculation | None:
    """A current live owner is required even before the reader's scope is checked."""
    preview, lease = question.pending_calculation, question.lease
    now = now or datetime.now(UTC)
    if (
        preview is None
        or lease is None
        or question.status != "running"
        or question.cancel_requested
        or lease.token != preview.run_token
        or lease.until <= now
        or preview.expires_at <= now
        or not eligible(preview.answer)
    ):
        return None
    return preview


def publish(
    questions: QuestionRepository,
    question: Question,
    answer: Answer,
    scope: DataScope,
) -> bool:
    """Best-effort observation write; final execution and billing always continue."""
    lease = question.lease
    if lease is None or not eligible(answer):
        return False
    preview_id = uuid4().hex

    def kept(current: Question) -> Question | None:
        now = datetime.now(UTC)
        if (
            current.status != "running"
            or current.cancel_requested
            or not holds(current, lease)
            or current.lease is None
            or current.lease.until <= now
        ):
            return None
        # Own a separate value: appending late evidence must not mutate this preview
        # through the in-memory repository, nor may a reader mutate the final answer.
        copied = Answer.model_validate(answer.model_dump(mode="python"))
        if answer.document_definitions is not None:
            copied.document_definitions = dict(answer.document_definitions)
        preview = PendingCalculation(
            id=preview_id,
            revision=current.rev + 1,
            created_at=now,
            expires_at=current.lease.until,
            answer=copied,
            run_token=lease.token,
        )
        progressed = with_progress(
            current,
            stage=current.stage,
            step="evidence",
            tried=current.tried,
            planned=current.planned,
        )
        return progressed.model_copy(
            update={
                "pending_calculation": preview,
                "calculation_preview": None,
                "answered_within": AnsweredScope.of(scope),
            }
        )

    try:
        return update(questions, question.project_id, question.id, kept, tries=2) is not None
    except Exception:
        log.warning("question.calculation_preview_unstored question=%s", question.id)
        return False
