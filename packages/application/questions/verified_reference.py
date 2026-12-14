"""A confirmed answer kept as a reference case too: its question with the values it gave
as the expected result, read on the day it was asked. The example (VerifiedQuery) helps
questions alike be answered; the case tells, at every later evaluation and impact
review, whether the answer still holds.

The two are joined by the question they came from: the example's `question_id` is the
case's `origin_question`. No field is added to either, so a release before them reads
both as they are."""

from collections.abc import Iterable
from datetime import date
from decimal import Decimal, InvalidOperation

from application.knowledge.evaluation_models import EvaluationCheck, ReferenceCase, ReferenceInput
from application.questions.local_time import LOCAL_ZONE
from application.questions.question_store import Question
from application.questions.verified_store import VerifiedQuery
from core.query.answer import Answer
from core.query.evaluate import read_only_tables

# A figure is expected within this share of itself: the same data read by a SQL written
# differently (a DECIMAL kept as a DOUBLE, an average taken in another order) may differ
# in its last digits, never by more.
RELATIVE_TOLERANCE = Decimal("0.0001")
# EvaluationCheck: at most twelve per case, one kept for the answer's status.
_MOST_FIGURES = 11


def _cut(answer: Answer) -> bool:
    return any(
        n.code.startswith(("answer.truncated", "answer.rows_uncounted")) for n in answer.notes
    )


def _figure(value: str | None) -> Decimal | None:
    if value is None:
        return None
    try:
        found = Decimal(value.strip())
    except InvalidOperation:
        return None
    return found if found.is_finite() else None


def expected_checks(answer: Answer) -> list[EvaluationCheck]:
    """What the answer said, as checks: each figure of a one-row answer as a number within
    RELATIVE_TOLERANCE of itself; a table by its row count and by its SQL's result (its
    ORDER BY and LIMIT decide whether order counts, as sql_result does); the status
    always. A result cut short gives no figure or count: only what was seen whole."""
    checks = [EvaluationCheck(kind="status", value="answered")]
    if _cut(answer):
        return [*checks, EvaluationCheck(kind="sql_result", value=answer.sql)]
    if len(answer.rows) == 1:
        [row] = answer.rows
        alone = len(answer.columns) == 1
        for column, raw in zip(answer.columns, row, strict=False):
            value = _figure(raw)
            if value is None or len(checks) > _MOST_FIGURES:
                continue
            checks.append(
                EvaluationCheck(
                    kind="number",
                    column="" if alone else column,
                    minimum=float(value),
                    maximum=float(value),
                    tolerance=float(abs(value) * RELATIVE_TOLERANCE),
                )
            )
        if len(checks) > 1:
            return checks
    return [
        *checks,
        EvaluationCheck(
            kind="row_count", minimum=float(len(answer.rows)), maximum=float(len(answer.rows))
        ),
        EvaluationCheck(kind="sql_result", value=answer.sql),
    ]


def asked_on(question: Question) -> date:
    """The day its relative dates were read: the turn's day, else the day it was asked
    where the users are."""
    return question.reference_day or question.asked_at.astimezone(LOCAL_ZONE).date()


def reference_of(question: Question) -> ReferenceInput:
    """The case a confirmed answer is kept as. An observation confirmed by its person, not
    a business expectation written apart: reference_source existing_answer, observed
    correct."""
    answer = question.answer
    if answer is None or not answer.sql:
        raise ValueError("SQL로 답한 질문만 기준 질문으로 남깁니다.")
    request = answer.corrected_request or question.question
    return ReferenceInput(
        title=" ".join(request.split())[:160],
        question=request,
        checks=expected_checks(answer),
        tables=sorted(read_only_tables(answer.sql))[:40],
        as_of=asked_on(question),
        origin_question=question.id,
        reference_source="existing_answer",
        observed_outcome="correct",
        observed_sql=answer.sql if len(answer.sql) <= 16000 else "",
    )


def from_confirmed(case: ReferenceCase) -> bool:
    """A case made by confirming an answer (reference_of)."""
    return (
        case.reference_source == "existing_answer"
        and case.observed_outcome == "correct"
        and bool(case.origin_question)
    )


def unpaired(
    cases: Iterable[ReferenceCase], verified: Iterable[VerifiedQuery]
) -> tuple[list[str], list[str]]:
    """The cases made by confirming an answer whose example was taken away, and the
    examples with no case kept (archived counts as taken away): each half of a pair whose
    other half is gone."""
    kept = list(cases)
    examples = list(verified)
    asked = {v.question_id for v in examples}
    tested = {c.origin_question for c in kept if not c.archived}
    return (
        [
            c.id
            for c in kept
            if from_confirmed(c) and not c.archived and c.origin_question not in asked
        ],
        [v.id for v in examples if v.question_id not in tested],
    )
