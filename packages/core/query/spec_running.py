"""Told each QuerySpec as its SQL is about to run (answer._by_spec), for work that reads
the spec alone and may run beside its query and review: the documents' evidence of it
(application.questions.evidence.EarlyEvidence). And told, just before, what it is about to
compute with the notes said of it so far (`plans`): the question runner keeps it on the
running question, for the person watching (agent narration). Hearing it never changes
the answer."""

import logging
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar

from core.query.notes import Note
from core.query.spec import QuerySpec

log = logging.getLogger(__name__)

_heard: ContextVar[Callable[[QuerySpec], None] | None] = ContextVar("spec_running", default=None)
Planned = Callable[[QuerySpec, Sequence[Note]], None]
_planned: ContextVar[Planned | None] = ContextVar("spec_planned", default=None)


@contextmanager
def hearing_specs(hook: Callable[[QuerySpec], None] | None) -> Iterator[None]:
    """`hook` hears each spec run while the answer is written; None: no one does."""
    token = _heard.set(hook)
    try:
        yield
    finally:
        _heard.reset(token)


def spec_runs(spec: QuerySpec) -> None:
    hook = _heard.get()
    if hook is None:
        return
    try:
        hook(spec)
    except Exception:  # what hears it is no part of the answer
        log.exception("spec_running hook failed")


@contextmanager
def hearing_plans(hook: Planned | None) -> Iterator[None]:
    """`hook` hears each spec about to run with the notes said of it so far (its period,
    its default filters); None: no one does."""
    token = _planned.set(hook)
    try:
        yield
    finally:
        _planned.reset(token)


def plans(spec: QuerySpec, notes: Sequence[Note]) -> None:
    hook = _planned.get()
    if hook is None:
        return
    try:
        hook(spec, notes)
    except Exception:  # what hears it is no part of the answer
        log.exception("spec_planned hook failed")
