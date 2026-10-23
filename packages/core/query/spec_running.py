"""Told each QuerySpec as its SQL is about to run (answer._by_spec), for work that reads
the spec alone and may run beside its query and review: the documents' evidence of it
(application.questions.evidence.EarlyEvidence). Hearing it never changes the answer."""

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from core.query.spec import QuerySpec

log = logging.getLogger(__name__)

_heard: ContextVar[Callable[[QuerySpec], None] | None] = ContextVar("spec_running", default=None)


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
