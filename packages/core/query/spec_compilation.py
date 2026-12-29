"""The compiler's result decides whether this reading runs, retries, stops, or answers."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from core.query.default_filter import DEFAULT_UNAPPLIED, default_filter_notes
from core.query.path import Fallthrough
from core.query.plan.resolve_tables import DATA_UNMET
from core.query.spec import QuerySpec
from core.query.spec_attempt import (
    ROLES_KEPT,
    AttemptState,
    Control,
    FinishedReading,
    Outcome,
    RetryReading,
    StoppedReading,
)
from core.query.via_repair import prepare as prepare_via_repair

if TYPE_CHECKING:
    from core.query.answer import Answer, Refusal, _Compile


def after_compile(
    result: Answer,
    state: AttemptState,
    spec: QuerySpec,
    made: _Compile,
    *,
    attempt: int,
    reading: int,
    replayed: bool,
    refused_by_default: bool,
    ambiguous: Callable[[Refusal, str], Outcome],
    breakdown: Callable[[], bool],
    unlinked_diagnostic: str,
) -> Control:
    """Keep the compiler's decision order; None means its ready query may run. `attempt`: the
    turns other mistakes took before this reading; `reading`: its number among them all."""
    unmet = made.refusal is not None and made.refusal.code in DATA_UNMET
    if made.refusal is not None and made.refusal.code in {"path.ambiguous", "path.invalid"}:
        refused = ambiguous(made.refusal, made.said)
        # Existing relationship choices take precedence. Only one malformed
        # model-authored reference with one structural path may be sent back.
        if (
            made.refusal.code != "path.invalid"
            or attempt
            or replayed
            or refused[0].status == "needs_clarification"
            or state.written is None
        ):
            return FinishedReading(refused)
        state = replace(
            state,
            via_repair=prepare_via_repair(state.snapshot, state.written, made.refusal.params),
        )
        if state.via_repair is None:
            return FinishedReading(refused)
        state = replace(
            state,
            via_refused=refused,
            mended=reading,
            failed=(state.via_repair.written, state.via_repair.diagnostic),
            why="compile",
            last_refusal=made.refusal,
            last_said=made.said,
        )
        return RetryReading(state)
    if unmet and not attempt and breakdown():
        # Another reading may choose the figure's table instead of an unlinked
        # namesake; measured absence itself is never retried after that.
        return RetryReading(replace(state, failed=(spec, unlinked_diagnostic), why="unlinked"))
    if unmet:
        if state.doubted:
            return FinishedReading(state.doubted)
        assert made.refusal is not None
        result.spec = spec
        return FinishedReading(
            (
                result.model_copy(
                    update={
                        "status": "not_answerable",
                        "message": made.said,
                        "refusal": made.refusal,
                    }
                ),
                Fallthrough(
                    engine="queryspec", kind="data", reason=made.said, code=made.refusal.code
                ),
            )
        )
    if refused_by_default:
        # A reading that fails with the person's default never runs without it.
        if state.doubted:
            return FinishedReading(state.doubted)
        assert made.refusal is not None
        result.spec = spec
        unreached = default_filter_notes(state.snapshot, spec, "scope.default_filter_unreached")
        # One the person may not read is refused in its own words (query/withheld_defaults).
        unreached = [n for n in unreached if n.text != made.said]
        reason = " ".join([made.said, *(n.text for n in unreached)])
        refused_answer = result.model_copy(
            update={"message": reason, "refusal": made.refusal, "notes": unreached}
        )
        return FinishedReading(
            (
                refused_answer,
                Fallthrough(
                    engine="queryspec",
                    kind=DEFAULT_UNAPPLIED,
                    reason=reason,
                    code=made.refusal.code,
                ),
            )
        )
    if made.crash and result.plan_crash is None:
        result.plan_crash = made.crash  # one record per question, its first crash
    compiled = made.ready
    if compiled is None:
        state = replace(
            state,
            failed=(spec, made.told),
            why="compile",
            last_refusal=made.refusal,
            last_said=made.said,
        )
        if made.ended:
            return StoppedReading(state)
        if state.roles_locked:
            # A relationship chosen in it is no reason to leave the rest as it is: it is
            # written again like any other, the relationship kept, or a later path is asked.
            state = state.mend(reading, spec, made.told + ROLES_KEPT, "compile")
        return RetryReading(state)
    if state.previous_sql == compiled.sql and state.why == "run" and state.semantic_run:
        if state.doubted:
            return FinishedReading(
                (
                    state.doubted[0].model_copy(
                        update={"tokens": result.tokens, "elapsed_ms": result.elapsed_ms}
                    ),
                    state.doubted[1],
                )
            )
        return StoppedReading(state)
    return None
