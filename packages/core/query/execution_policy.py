"""Prompt cache experiments; no global result cache or permission bypass."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class ExecutionPolicy:
    # baseline: no checkpoint after a linked prompt's selected detail. The detail is the question's
    # own: almost every answer prompt writes it and only a retry of the same question reads it back,
    # so caching it costs more than it saves (docs/engineering/knowledge-access.md). The table
    # list before
    # it stays cached, read by every question of the project.
    cache: Literal["baseline", "detail", "stable"] = "baseline"
    ttl: Literal["5m", "1h"] = "5m"


_policy: ContextVar[ExecutionPolicy | None] = ContextVar("question_execution_policy", default=None)


def policy() -> ExecutionPolicy:
    return _policy.get() or ExecutionPolicy()


@contextmanager
def using_policy(value: ExecutionPolicy) -> Iterator[None]:
    token = _policy.set(value)
    try:
        yield
    finally:
        _policy.reset(token)
