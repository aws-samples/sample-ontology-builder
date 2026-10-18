"""Optional host-owned budget around the actual provider request."""

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Protocol


class Budget(Protocol):
    def reserve_model(self, request: dict[str, Any]) -> Any: ...
    def finish_model(self, ticket: Any, response: Any | None) -> None: ...


_budget: ContextVar[Budget | None] = ContextVar("provider_budget", default=None)


@contextmanager
def using_budget(budget: Budget) -> Iterator[None]:
    token = _budget.set(budget)
    try:
        yield
    finally:
        _budget.reset(token)


@contextmanager
def model_call(request: dict[str, Any]) -> Iterator[list[Any]]:
    finish = begin_model_call(request)
    result: list[Any] = []
    try:
        yield result
    finally:
        finish(result[0] if result else None)


def has_budget() -> bool:
    return _budget.get() is not None


def begin_model_call(request: dict[str, Any]) -> Callable[[Any | None], None]:
    budget = _budget.get()
    if budget is None:
        return lambda _response: None
    ticket = budget.reserve_model(request)
    lock = threading.Lock()
    done = False

    def finish(response: Any | None) -> None:
        nonlocal done
        with lock:
            if done:
                return
            done = True
        budget.finish_model(ticket, response)

    return finish
