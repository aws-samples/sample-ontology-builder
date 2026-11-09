"""Ontop failing fast (N-review fix 9): each translation within its time
(QuestionRunner.ontop_timeout_s, said to the translator), and a turn whose translation
failed on Ontop's side (a server error, a timeout, the translator's own failure) asks
Ontop nothing more: its other questions and parts go on to the paths after it at once.
Eval N, 2026-10-22: Ontop failed in all three runs it took (500 on /ontop/reformulate),
13 to 53 s each, with SQL the model wrote answering after it every time.

The turn is the logical task a question answers (an agent's turn, a split question and
its parts, a reply chain): known in this process, so a question answered in another
invocation asks once more. A refusal Ontop gives for the question itself (a SPARQL it
cannot read, a 4xx) says nothing of the service and trips nothing."""

import logging
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from application.questions.translation import Translation, ready_for
from core.query.path import PathAnswer

log = logging.getLogger(__name__)

# The code the skip is counted by (the fallthrough log) and said with.
SKIPPED = "ontop.skipped"
# How long a tripped turn is remembered, and how many at most.
TRIPPED_S = 3600.0
TRIPPED_KEPT = 1024

_turn: ContextVar[tuple[str, str] | None] = ContextVar("ontop_turn", default=None)
_tripped: OrderedDict[tuple[str, str], float] = OrderedDict()
_lock = threading.Lock()
# Ontop's HTTP answer as the translator says it (ontop_translator: "Ontop <status>: body").
_ANSWERED = re.compile(r"^Ontop (\d{3}):")
# Statuses of the 4xx Ontop's side gives, not the question's: it timed out, or is busy.
_BUSY = frozenset({408, 429})
# With no status: a timeout, a connection or the translator failing.
_SERVICE = re.compile(r"timed out|timeout|connection|refused|errno", re.I)


def service_failed(error: str) -> bool:
    """Whether a translation's error is Ontop's side failing, not the question's. A status
    Ontop answered with decides: a 5xx (or 408/429) is the service, any other 4xx the
    question it was asked (a SPARQL it cannot read), whatever its body says, "this query
    was refused" too (c550633f2 review, 2026-10-22: a 400 of one question skipped Ontop
    for the turn's valid ones). With none, the request never got an answer: a timeout or
    a connection failing is the service."""
    answered = _ANSWERED.match(error)
    if answered:
        status = int(answered.group(1))
        return status >= 500 or status in _BUSY
    return bool(_SERVICE.search(error))


@contextmanager
def ontop_turn(project_id: str, turn: str) -> Iterator[None]:
    """The turn the translations asked within count for."""
    token = _turn.set((project_id, turn))
    try:
        yield
    finally:
        _turn.reset(token)


def tripped() -> bool:
    key = _turn.get()
    if key is None:
        return False
    with _lock:
        at = _tripped.get(key)
        if at is not None and time.monotonic() - at > TRIPPED_S:
            del _tripped[key]
            at = None
        return at is not None


def _trip(why: str) -> None:
    key = _turn.get()
    if key is None:
        return
    with _lock:
        _tripped[key] = time.monotonic()
        _tripped.move_to_end(key)
        while len(_tripped) > TRIPPED_KEPT:
            _tripped.popitem(last=False)
    log.warning("ontop.tripped project=%s turn=%s why=%s", key[0], key[1], why[:200])


def guarded(
    translate: Callable[[str, int, str], dict[str, Any]],
) -> Callable[[str, int, str], dict[str, Any]]:
    """`translate` whose failure on Ontop's side trips the turn (an error said, as the
    translator says one, never raised)."""

    def run(project_id: str, version: int, sparql: str) -> dict[str, Any]:
        try:
            translated = translate(project_id, version, sparql)
        except Exception as failure:
            said = f"{type(failure).__name__}: {failure}"[:500]
            _trip(said)
            return {"error": said}
        error = translated.get("error") if "sql" not in translated else None
        if error is not None and service_failed(str(error)):
            _trip(str(error))
        return translated

    if isinstance(translate, Translation) and translate.prepare is not None:
        prepare = translate.prepare

        def preparing(project_id: str, version: int) -> dict[str, Any]:
            try:
                result = prepare(project_id, version)
            except Exception:
                said = "Ontop 503: mapping preparation failed"
                _trip(said)
                return {"error": said}
            error = result.get("error")
            if error is None and not ready_for(result, project_id, version):
                error = "Ontop 502: mapping preparation was not confirmed"
                result = {"error": error}
            if error is not None and service_failed(str(error)):
                _trip(str(error))
            return result

        def observed(error: str) -> None:
            if service_failed(error) and not tripped():
                _trip(error)

        return Translation(run, preparing, observed)
    return run


def skipping(
    path: Callable[..., PathAnswer],
) -> Callable[..., PathAnswer]:
    """The Ontop path, passed over at once in a turn tripped before."""

    def run(*args: Any, **kwargs: Any) -> PathAnswer:
        if tripped():
            return PathAnswer(
                status="failed",
                message=f"[{SKIPPED}] 이 대화 차례에서 Ontop이 이미 실패해 건너뜁니다.",
                failure_code=SKIPPED,
            )
        return path(*args, **kwargs)

    return run
