"""Request-local timings. Only identifiers, hashes and quantities, never customer text.

Spans overlap: their durations must not be added to the wall time. ContextVars keep
concurrent requests apart and asyncio.to_thread carries the caller's trace. A caller
owns persistence; observing an operation never changes its result.
"""

import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar, copy_context
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import wraps
from typing import Any, ParamSpec, TypeVar
from uuid import uuid4

log = logging.getLogger(__name__)


def fingerprint(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()


@dataclass
class Trace:
    identity: dict[str, str]
    id: str = field(default_factory=lambda: uuid4().hex)
    started_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    start: float = field(default_factory=time.monotonic)
    spans: list[dict[str, Any]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def payload(self) -> dict[str, Any]:
        with self.lock:
            return {
                "schema": 1,
                "id": self.id,
                **self.identity,
                "started_at": self.started_at,
                "wall_ms": round((time.monotonic() - self.start) * 1000, 3),
                "spans": [dict(s) for s in self.spans],
            }


_current: ContextVar[Trace | None] = ContextVar("execution_trace", default=None)
_parent: ContextVar[str | None] = ContextVar("execution_span", default=None)
P = ParamSpec("P")
R = TypeVar("R")


def traced(kind: str) -> Callable[[Callable[P, R]], Callable[P, R]]:
    def decorate(function: Callable[P, R]) -> Callable[P, R]:
        @wraps(function)
        def run(*args: P.args, **kwargs: P.kwargs) -> R:
            with span(kind):
                return function(*args, **kwargs)

        return run

    return decorate


def in_context[**Args, Result](function: Callable[Args, Result]) -> Callable[Args, Result]:
    """Carry request context into plain thread pools too, without sharing a Context."""
    context = copy_context()
    owner = _current.get()

    @wraps(function)
    def run(*args: Args.args, **kwargs: Args.kwargs) -> Result:
        if owner is None or _current.get() is owner:
            return function(*args, **kwargs)
        return context.copy().run(function, *args, **kwargs)

    return run


def annotate(**attributes: Any) -> None:
    trace = _current.get()
    if trace is not None:
        with trace.lock:
            for record in reversed(trace.spans):
                if record["id"] == _parent.get():
                    record.update(attributes)
                    return


def waited_ms(ms: float) -> None:
    """Add time spent waiting for a lock or a budget reservation to the current span's
    `lock_wait_ms` (summed over its waits); nothing outside a trace."""
    trace = _current.get()
    if trace is None or ms <= 0:
        return
    with trace.lock:
        for record in reversed(trace.spans):
            if record["id"] == _parent.get():
                record["lock_wait_ms"] = round(record.get("lock_wait_ms", 0) + ms, 3)
                return


@contextmanager
def tracing(trace: Trace) -> Iterator[Trace]:
    token, parent = _current.set(trace), _parent.set(None)
    try:
        yield trace
    finally:
        _parent.reset(parent)
        _current.reset(token)


@contextmanager
def span(kind: str, **attributes: Any) -> Iterator[dict[str, Any]]:
    record, finish = start_span(kind, **attributes)
    if not observing():
        yield record
        return
    token = _parent.set(record["id"])
    try:
        yield record
    except BaseException as error:
        finish(error)
        raise
    finally:
        finish(None)
        _parent.reset(token)


def mark(kind: str, **attributes: Any) -> None:
    """An instant of the trace, a span of no length: an answer in hand, checked, chosen,
    kept (application.questions.timeline reads them)."""
    _, finish = start_span(kind, **attributes)
    finish(None)


def start_span(
    kind: str, **attributes: Any
) -> tuple[dict[str, Any], Callable[[BaseException | None], None]]:
    """An event may finish on another thread (a closed provider stream)."""
    trace = _current.get()
    record = dict(attributes)
    if trace is None:
        return record, lambda _error: None
    start = time.monotonic()
    # CPU time is the thread's own: said when the span ends on the thread it began on.
    thread, cpu = threading.get_ident(), time.thread_time()
    record.update(
        id=uuid4().hex,
        parent_id=_parent.get(),
        kind=kind,
        start_ms=round((start - trace.start) * 1000, 3),
        status="running",
    )
    with trace.lock:
        trace.spans.append(record)

    def finish(error: BaseException | None) -> None:
        with trace.lock:
            if record["status"] != "running":
                return
            record["status"] = "failed" if error is not None else "completed"
            if error is not None:
                record["error_type"] = type(error).__name__
            record["elapsed_ms"] = round((time.monotonic() - start) * 1000, 3)
            if threading.get_ident() == thread:
                record["cpu_ms"] = round((time.thread_time() - cpu) * 1000, 3)
        with suppress(Exception):  # An unavailable metrics sink cannot change execution.
            log.info("execution.span %s", json.dumps(trace.identity | record, default=str))

    return record, finish


def observing() -> bool:
    return _current.get() is not None


def model_input(request: dict[str, Any]) -> dict[str, Any]:
    """Hashes of the actual wire prefix, in provider order (tools, system, messages).
    Keep array order: ordering can carry priority. Cache markers aren't prompt text.
    """
    prefixes: list[dict[str, Any]] = []
    before: list[Any] = []
    for field_name, blocks in (
        ("tools", request.get("toolConfig", {}).get("tools", [])),
        ("system", request.get("system", [])),
        ("messages", request.get("messages", [])),
    ):
        for block in blocks:
            if "cachePoint" in block:
                prefixes.append(
                    {
                        "field": field_name,
                        "prefix_hash": fingerprint(before),
                        "ttl": block["cachePoint"].get("ttl", "5m"),
                    }
                )
            elif field_name == "messages":
                before.append({"role": block["role"]})
                for part in block.get("content", []):
                    if "cachePoint" in part:
                        prefixes.append(
                            {
                                "field": field_name,
                                "prefix_hash": fingerprint(before),
                                "ttl": part["cachePoint"].get("ttl", "5m"),
                            }
                        )
                    else:
                        before.append(part)
            else:
                before.append(block)
    return {
        "model": request.get("modelId", ""),
        "purpose": (
            request.get("outputConfig", {})
            .get("textFormat", {})
            .get("structure", {})
            .get("jsonSchema", {})
            .get("name")
            or request.get("toolConfig", {}).get("toolChoice", {}).get("tool", {}).get("name")
            or "agent"
        ),
        "request_bytes": len(json.dumps(request, ensure_ascii=False, default=str).encode()),
        "input_hash": fingerprint(before),
        "checkpoints": prefixes,
        "tool_schema_hash": fingerprint(
            [request.get("toolConfig", {}), request.get("outputConfig", {})]
        ),
        "request_hash": fingerprint(request),
        "renderer": "query-trace-1",
    }
