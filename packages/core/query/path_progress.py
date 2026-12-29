"""What a later path is doing while the answer loop waits for it.

Only host operations and counts travel here. Paths run beside each other, but the
observer belongs to the thread reading their answers in order. A path running ahead
never writes to the question, and its old events are not replayed as current work.
"""

import logging
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from contextvars import ContextVar
from queue import SimpleQueue
from typing import Literal

log = logging.getLogger(__name__)

Observer = Callable[[str], None]
Activity = Literal[
    "direct_write",
    "direct_explore",
    "direct_check",
    "direct_run",
    "ontop_write",
    "ontop_translate",
    "ontop_run",
]
_observer: ContextVar[Observer | None] = ContextVar("path_progress", default=None)


@contextmanager
def hearing(observer: Observer | None) -> Iterator[None]:
    """The path's observer for this run only, including a new writing on review."""
    token = _observer.set(observer)
    try:
        yield
    finally:
        _observer.reset(token)


def _show(observer: Observer, step: str) -> None:
    try:
        observer(step)
    except Exception:
        # A lost progress update must not turn an answer into a failed path.
        log.warning("path_progress.unavailable")


def doing(activity: Activity, *, read: int = 0, running: int = 0) -> None:
    """The current operation, successful intermediate reads and size of the next batch.
    QuestionProgress.step already accepts a string; no change to the saved schema."""
    if observer := _observer.get():
        step = (
            f"{activity}:{read}:{running}"
            if running
            else (f"{activity}:{read}" if read else activity)
        )
        _show(observer, step)


class Beside:
    """An observer for one concurrent path. Its worker only queues transitions."""

    def __init__(self, observer: Observer | None):
        self._observer = observer
        self._steps: SimpleQueue[str | None] = SimpleQueue()

    def record(self, step: str) -> None:
        if self._observer is not None:
            self._steps.put(step)

    def wait[T](self, run: Future[T]) -> T:
        """Read on the answer loop's thread, solely while this run is still pending."""
        if self._observer is not None and not run.done():
            run.add_done_callback(lambda _: self._steps.put(None))
            while (step := self._steps.get()) is not None:
                if self._steps.empty() and not run.done():
                    _show(self._observer, step)
        return run.result()
