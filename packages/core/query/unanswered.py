"""Why a question went unanswered when the path asked last did not finish.

The first path's words are about its own form: "this calculation cannot be expressed yet".
Over a later path that was cut off, ran out of time, gave no query or had its query fail,
they told the reader the question cannot be answered, though nobody had found that: the
person had no reason to split the question or ask it again. What ended the path that
writes the SQL itself is kept as its code (call_ended, direct, context); each is said here
in the reader's words (asked_words), apart from what cannot be expressed and from data
that is not there, which the paths say themselves."""

from core.query.asked_words import asked
from core.query.call_ended import CONTEXT_FULL, CUT_OFF, MALFORMED, NO_CALL, REFUSED
from core.query.context import ContextTooLarge, ModelBusy, ModelTimeout
from core.query.direct import LOOKS_SPENT, NOT_ALLOWED, PREMISE_UNMET, RUN_FAILED, SCAN_STOPPED
from core.query.path import Fallthrough

_ENDED = {
    f"direct.{CUT_OFF}": "unwritten_length",
    f"direct.{CONTEXT_FULL}": "unwritten_length",
    ContextTooLarge.code: "unwritten_length",
    ModelTimeout.code: "unwritten_time",
    ModelBusy.code: "unwritten_busy",
    f"direct.{NO_CALL}": "unwritten",
    f"direct.{MALFORMED}": "unwritten",
    f"direct.{REFUSED}": "unwritten",
    LOOKS_SPENT: "unwritten",
    RUN_FAILED: "sql_failed",
    NOT_ALLOWED: "sql_failed",
    SCAN_STOPPED: "scan_stopped",
    PREMISE_UNMET: "premise_unmet",
}


def ended_words(last: Fallthrough) -> str:
    """What to say of the path asked last: how it ended, when it writes the SQL itself and
    did not finish; nothing when it refused the question or ended another way."""
    # A model that was not asked or did not answer is a kind of its own, its code.
    ended = last.engine == "direct" and last.kind in ("failed", last.code)
    said = _ENDED.get(last.code) if ended else None
    return asked(said, options="") if said else ""
