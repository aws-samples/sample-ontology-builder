"""A question its asker stopped while it was answered.

The asker's stop is recorded on the question (the question store); the answer loop asks
for it between its paths and between its queries, and a query running when it comes is
stopped in Athena (adapters.warehouse.athena.run_query). What is raised then is Cancelled.

A path running beside the one whose answer was given is stopped the same way, alone
(`unless_unwanted`): nobody reads it, and the answer is not kept waiting for it. What it
spent is its question's still, billed once it ended (`setting_aside`).
"""

import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future, wait
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from typing import Any

from core.bedrock import tokens_of

# Whether the question's asker has stopped it, asked of where the stop is recorded.
Stopped = Callable[[], bool]

RUNS_AS = {"StoppedClient": ("api", "worker", "answerer")}


class Cancelled(BaseException):
    """The question was stopped: raised through the answer to the runner, which ends the
    question cancelled. A BaseException, as asyncio's CancelledError is: every path's own
    failure is caught and passed on (`except Exception`), and a stop is no failure of a
    path, to be read again or tried by the next one. `scanned_bytes`: what a query it
    stopped had scanned once it ended, billed though it answered nothing (0: none)."""

    def __init__(self, scanned_bytes: int = 0, *, billing_known: bool = False) -> None:
        super().__init__("question.cancelled")
        self.scanned_bytes = scanned_bytes
        self.billing_known = billing_known


# Whether what runs in this context is wanted no longer, though its question goes on.
_unwanted: ContextVar[threading.Event | None] = ContextVar("path_unwanted", default=None)


@contextmanager
def unless_unwanted(told: threading.Event) -> Iterator[None]:
    """What runs within ends, as a stopped question does, once `told` is set."""
    token = _unwanted.set(told)
    try:
        yield
    finally:
        _unwanted.reset(token)


def unwanted() -> bool:
    told = _unwanted.get()
    return told is not None and told.is_set()


# Whether a path read after this one holds an answer already (answer._Begun, lean).
_answered_after: ContextVar[threading.Event | None] = ContextVar(
    "path_answered_after", default=None
)


@contextmanager
def heeding(answered: threading.Event) -> Iterator[None]:
    """What runs within is told, once `answered` is set, that a path read after it holds an
    answer. It is still read first, and a call or a query it has begun is waited for; what
    it wrote is not written over again (`answered_after`): the answer in hand stands."""
    token = _answered_after.set(answered)
    try:
        yield
    finally:
        _answered_after.reset(token)


def answered_after() -> bool:
    told = _answered_after.get()
    return told is not None and told.is_set()


def check(stopped: Stopped | None) -> None:
    """Raise Cancelled when the question is stopped, or this path of it wanted no longer."""
    if unwanted() or (stopped is not None and stopped()):
        raise Cancelled()


class SetAside:
    """The runs a question's answer did not wait for, each ending after it is given. They
    began nothing after they were told (unless_unwanted), and what each spent until it
    ended is the question's: whoever takes them (`setting_aside`) bills it then."""

    def __init__(self) -> None:
        self._runs: list[Future[Any]] = []

    def add(self, run: Future[Any]) -> None:
        self._runs.append(run)

    def ended(self, timeout: float) -> bool:
        """Whether each has ended, waited for `timeout` s at most."""
        return not wait(self._runs, timeout).not_done


_aside: ContextVar[SetAside | None] = ContextVar("runs_set_aside", default=None)


@contextmanager
def setting_aside(aside: SetAside) -> Iterator[None]:
    """Runs left going when an answer is given within go to `aside`, its caller's to wait
    for and bill. With no caller taking them, the answer waits for them itself."""
    token = _aside.set(aside)
    try:
        yield
    finally:
        _aside.reset(token)


def set_aside() -> SetAside | None:
    return _aside.get()


class Spent:
    """The tokens a question's model calls spent, added as each call returns (tokens_of),
    from every thread its paths run on: what it is billed when it ends without an answer
    of its own to count them (stopped, or failed). And its calls still being answered
    (`calling`), which `idle` waits for: one ending after its question is billed is billed
    to it then (QuestionRunner._billed_late)."""

    def __init__(self) -> None:
        self._tokens: dict[str, int] = {}
        self._lock = threading.Condition()
        self._calls = 0

    def add(self, response: Any) -> None:
        usage = response.get("usage") if isinstance(response, dict) else None
        if not isinstance(usage, dict):
            return
        with self._lock:
            for key, value in tokens_of(usage).items():
                self._tokens[key] = self._tokens.get(key, 0) + int(value or 0)

    @contextmanager
    def calling(self) -> Iterator[None]:
        """One call being answered, while this lasts (its tokens added within it)."""
        with self._lock:
            self._calls += 1
        try:
            yield
        finally:
            with self._lock:
                self._calls -= 1
                self._lock.notify_all()

    def idle(self, timeout: float) -> bool:
        """Whether none of its calls is being answered, waited for `timeout` s at most."""
        with self._lock:
            return self._lock.wait_for(lambda: self._calls == 0, timeout)

    @property
    def tokens(self) -> dict[str, int]:
        with self._lock:
            return dict(self._tokens)


class StoppedClient:
    """No new model work after cancellation, including an internal correction call.
    `spent`: where every response's tokens are added as it is received, whatever is done
    with it after (read, refused for its form, retried, or set aside by a stop), and an
    error's own response when it carries usage."""

    def __init__(self, client: Any, stopped: Stopped, spent: Spent | None = None) -> None:
        self.client, self.stopped, self.spent = client, stopped, spent

    def __getattr__(self, name: str) -> Any:
        return getattr(self.client, name)

    def table_pick_cache_key(self, request: dict[str, Any]) -> Any:
        from core.query.table_pick_cache import request_key

        check(self.stopped)
        return request_key(self.client, request)

    def converse(self, **request: Any) -> Any:
        check(self.stopped)
        with self.spent.calling() if self.spent is not None else nullcontext():
            try:
                response = self.client.converse(**request)
            except Exception as error:
                if self.spent is not None:
                    self.spent.add(getattr(error, "response", None))
                raise
            if self.spent is not None:
                self.spent.add(response)
            return response
