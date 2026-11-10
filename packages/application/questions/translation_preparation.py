"""Prepare a mapping alongside SPARQL authoring, with no unbounded background queue."""

import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from contextvars import copy_context
from dataclasses import dataclass, field
from typing import Any

from application.questions.translation import Prepare, Translate, Translation, ready_for
from core.query.execution_trace import span
from core.stopping import Stopped, check

# The adapter's default connection + read budget fits here. Time spent writing
# SPARQL is part of this interval, not an extra preparation wait afterwards.
PREPARATION_WAIT_S = 100.0
AT_ONCE = 4
_slots = threading.BoundedSemaphore(AT_ONCE)
_pool_lock = threading.Lock()
_pool: ThreadPoolExecutor | None = None
_STATUS = re.compile(r"^Ontop (\d{3}):")


@dataclass(frozen=True)
class Prepared:
    value: dict[str, Any]
    completed_at: float


def _prepare(prepare: Prepare, project: str, version: int) -> Prepared:
    with span("ontop.prepare") as timing:
        result = prepare(project, version)
        timing["ready"] = result.get("ready") is True
        return Prepared(result, time.monotonic())


@dataclass
class Preparation:
    future: Future[Prepared]
    project: str
    version: int
    deadline: float
    observe_failure: Callable[[str], None] | None = None
    _finished: bool = field(default=False, init=False)
    _failure: str | None = field(default=None, init=False)

    def failure(self, stopped: Stopped | None = None) -> str | None:
        """Wait only for this mapping, retaining the result across a SPARQL repair."""
        check(stopped)
        if self._finished:
            return self._failure
        try:
            with span("ontop.prepare_wait"):
                while not self.future.done():
                    check(stopped)
                    left = self.deadline - time.monotonic()
                    if left <= 0:
                        self._failure = "Ontop 504: mapping preparation timed out"
                        break
                    try:
                        self.future.result(timeout=min(0.25, left))
                    except FutureTimeout:
                        # A TimeoutError raised by the operation itself is read below.
                        continue
                else:
                    received = self.future.result()
                    result = received.value
                    if received.completed_at > self.deadline:
                        self._failure = "Ontop 504: mapping preparation timed out"
                    elif not ready_for(result, self.project, self.version):
                        status = _STATUS.match(str(result.get("error", "")))
                        code = status.group(1) if status else "502"
                        self._failure = f"Ontop {code}: mapping preparation was not confirmed"
        except Exception:
            # A backend's raw exception can contain mapping details. Preparation has
            # no question-specific diagnostic to give the person or another model.
            self._failure = "Ontop 503: mapping preparation failed"
        check(stopped)
        self._finished = True
        if self._failure is not None and self.observe_failure is not None:
            self.observe_failure(self._failure)
        return self._failure

    def close(self) -> None:
        """Cancel work not started; an in-flight backend request has its own deadline."""
        self.future.cancel()


def begin(
    translate: Translate, project: str, version: int, stopped: Stopped | None = None
) -> Preparation | None:
    """No preparation operation or no free slot: retain the ordinary translation path."""
    global _pool
    check(stopped)
    if not isinstance(translate, Translation) or translate.prepare is None:
        return None
    slots = _slots
    if not slots.acquire(blocking=False):
        return None
    deadline = time.monotonic() + PREPARATION_WAIT_S
    try:
        with _pool_lock:
            if _pool is None:
                _pool = ThreadPoolExecutor(max_workers=AT_ONCE, thread_name_prefix="ontop-prepare")
            future = _pool.submit(copy_context().run, _prepare, translate.prepare, project, version)
        future.add_done_callback(lambda _: slots.release())
    except BaseException:
        slots.release()
        raise
    return Preparation(future, project, version, deadline, translate.observe_failure)
