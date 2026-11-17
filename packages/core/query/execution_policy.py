"""Prompt cache experiments; no global result cache or permission bypass."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class ExecutionPolicy:
    # baseline: no checkpoint after a linked prompt's selected detail. The detail is the
    # question's own: of 50 answer prompts in a 47-question evaluation (2026-11-17), 44
    # wrote it and 6 read it back (a retry of the same question), 44 x 1.25 + 6 x 0.1 =
    # 55.6 against 50 uncached (docs/KNOWLEDGE-ACCESS.md, 5.7). The table list before it
    # stays cached, read by every question of the project.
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
