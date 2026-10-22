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
# A failure on Ontop's side: a 5xx, a timeout, a connection or the translator failing.
_SERVICE = re.compile(r"^Ontop 5\d\d|timed out|timeout|connection|refused|errno", re.I)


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
        except Exception as error:
            said = f"{type(error).__name__}: {error}"[:500]
            _trip(said)
            return {"error": said}
        error = translated.get("error") if "sql" not in translated else None
        if error is not None and _SERVICE.search(str(error)):
            _trip(str(error))
        return translated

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
