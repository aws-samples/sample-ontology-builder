"""Independent experiment switches; no global result cache or permission bypass."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class ExecutionPolicy:
    flow: bool = True
    cache: Literal["baseline", "detail", "stable"] = "detail"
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
