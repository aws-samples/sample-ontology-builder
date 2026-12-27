"""Result checks and retry decisions after a compiled spec has run."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

from core.analysis.athena import QueryResult
from core.query.literal_shapes import unlike_stored
from core.query.notes import note
from core.query.path import Fallthrough
from core.query.refusals import KO
from core.query.spec import QuerySpec
from core.query.spec_attempt import AttemptState, FinishedReading, RetryReading
from core.query.value_probe import quoted

if TYPE_CHECKING:
    from core.query.answer import Answer, Refusal


def zero(value: str | None) -> bool:
    try:
        return float(value or "") == 0
    except ValueError:
        return False


def says_nothing(rows: Sequence[Sequence[str | None]], measures: int) -> bool:
    """No rows, or a figure empty or zero in every row, including narrow rows."""
    if not rows:
        return True
    width = min(measures, min(len(row) for row in rows))
    return any(
        all(row[-width + j] is None or zero(row[-width + j]) for row in rows) for j in range(width)
    )


def all_empty(rows: list[list[str | None]], measures: int) -> bool:
    return bool(measures) and all(all(v is None for v in row[-measures:]) for row in rows)


def check_rows(
    result: Answer,
    state: AttemptState,
    spec: QuerySpec,
    rows: QueryResult,
    question: str,
    *,
    attempt: int,
    unavailable: bool,
    quoted_absent: Callable[[], str | None],
    picked_none: Callable[[], str | None],
    unlike_diagnostic: Callable[[list[str]], str],
    empty_diagnostic: str,
) -> RetryReading | FinishedReading | None:
    absent = (
        quoted_absent()
        if quoted(question) and not unavailable and says_nothing(rows.rows, len(spec.measures))
        else None
    )
    if absent is not None:
        result.spec = spec
        return FinishedReading(
            (
                result.model_copy(
                    update={"status": "not_answerable", "message": absent, "rows": []}
                ),
                Fallthrough(
                    engine="queryspec", kind="not_answerable", reason=absent, sql=result.sql
                ),
            )
        )
    unlike = (
        unlike_stored(state.snapshot, spec)
        if not unavailable and says_nothing(rows.rows, len(spec.measures))
        else []
    )
    if unlike and not attempt:
        return RetryReading(replace(state, failed=(spec, unlike_diagnostic(unlike)), why="empty"))
    if unlike:
        result.notes.append(note("answer.literal_unlike_values", columns=", ".join(unlike)))
    none = None if unavailable else picked_none()
    if none:
        return RetryReading(replace(state, failed=(spec, none), why="picked_none"))
    if not unavailable and not attempt and rows.rows and all_empty(rows.rows, len(spec.measures)):
        return RetryReading(replace(state, failed=(spec, empty_diagnostic), why="empty"))
    return None


def after_review(
    state: AttemptState,
    spec: QuerySpec,
    found: Answer,
    doubt: Fallthrough,
    *,
    attempt: int,
    reading: int,
    replayed: bool,
    relationship_refusal: Callable[[], Refusal],
    diagnostic: str,
) -> RetryReading | FinishedReading:
    """A doubted answer is read once more, told why; a doubt of the second is the later paths'.
    A selected relationship cannot fall through to another SQL engine: its reading is mended
    once, whichever it was, the relationship kept, and refused for the doubt if it cannot be, or
    a person picked it (`replayed`). `attempt`: the turns other mistakes took before this
    reading; `reading`: its number among them all."""
    if state.roles_locked:
        refusal = relationship_refusal()
        refused = found.model_copy(
            update={
                "status": "not_answerable",
                "message": KO[refusal.code],
                "refusal": refusal,
                "rows": [],
                "columns": [],
                "column_types": [],
                "column_readings": [],
                "total_rows": None,
                "read": None,
            }
        )
        if replayed or state.via_repair is not None or state.doubted is not None:
            return FinishedReading((refused, doubt))
        return RetryReading(
            replace(
                state.mend(reading, spec, diagnostic, "doubted"),
                doubted=(refused, doubt),
                readings=max(state.readings, reading + 2),
            )
        )
    if attempt:
        return FinishedReading((found, doubt))
    return RetryReading(
        replace(state, doubted=(found, doubt), failed=(spec, diagnostic), why="doubted")
    )
