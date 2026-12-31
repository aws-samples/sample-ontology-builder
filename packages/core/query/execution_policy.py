"""Prompt cache experiments; no global result cache or permission bypass."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class ExecutionPolicy:
    # baseline: no checkpoint of its own after a linked prompt's selected detail. The table list
    # before it is cached, read by every question of the project. The detail is the question's
    # own: it is cached with the question's words where a request is sent back often enough to
    # read them (cache_blocks.said_once, docs/engineering/knowledge-access.md).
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
