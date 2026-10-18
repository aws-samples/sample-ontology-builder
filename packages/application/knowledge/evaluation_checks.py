"""Checks on the full answer, before results are reduced to a preview."""

import json
from collections.abc import Callable, Iterator
from decimal import Decimal, InvalidOperation

from application.knowledge.evaluation_models import (
    POSITIVE_CHECK_KINDS,
    CheckResult,
    EvaluationCheck,
    Verdict,
)
from application.questions.result_judging import result_judge
from core.analysis.athena import QueryResult
from core.query.answer import Answer
from core.query.evaluate import read_only_tables

Judge = Callable[[EvaluationCheck, str, Answer], tuple[float, str]]


def text_parts(answer: Answer) -> Iterator[str]:
    """Deterministic inclusion checks visit every returned cell, not the screen preview."""
    yield answer.message
    yield answer.reason_shown
    # A question asked back is usually also the answer's message (core.query.answer):
    # the person sees it once, and so does the grader.
    if answer.clarification and answer.clarification.question.strip() not in {
        answer.message.strip(),
        answer.reason_shown.strip(),
    }:
        yield answer.clarification.question
    yield from answer.columns
    for row in answer.rows:
        yield from (str(cell) for cell in row if cell is not None)


def text_of(answer: Answer) -> str:
    """Bound the grader's data, refusing to silently grade a clipped response."""
    parts = []
    size = 0
    for part in text_parts(answer):
        if len(part) > 4000 or size + len(part) > 24_000:
            raise ValueError("답변이 판정 모델의 확인 범위를 넘었습니다. 기준을 나누어 주세요.")
        parts.append(part)
        size += len(part) + 1
    return json.dumps({"status": answer.status, "content": parts}, ensure_ascii=False)


def overall(results: list[CheckResult], status: str = "answered") -> Verdict:
    required = [c for c in results if c.required]
    if status != "answered" and not any(
        c.kind == "status" and c.verdict == "passed" for c in required
    ):
        return "failed" if status not in {"failed", "cancelled"} else "unverified"
    if any(c.verdict == "failed" for c in required):
        return "failed"
    if not any(c.kind in POSITIVE_CHECK_KINDS for c in required) or any(
        c.verdict == "unverified" for c in required
    ):
        return "unverified"
    return "passed"


def check_answer(
    check: EvaluationCheck,
    question: str,
    answer: Answer,
    elapsed_ms: int,
    reference: Callable[[str], QueryResult],
    judge: Judge | None = None,
    *,
    actual: QueryResult | None = None,
) -> CheckResult:
    def result(passed: bool, reason: str = "", score: float | None = None) -> CheckResult:
        return CheckResult(
            kind=check.kind,
            required=check.required,
            verdict="passed" if passed else "failed",
            reason=reason,
            score=score,
        )

    try:
        cut = (
            actual.truncated
            if actual is not None
            else any(n.code.startswith("answer.truncated") for n in answer.notes)
        )
        found_answer = (
            answer.model_copy(update={"columns": actual.columns, "rows": actual.rows})
            if actual is not None
            else answer
        )
        if answer.status == "failed" or (answer.status == "cancelled" and check.kind != "status"):
            raise ValueError("실행이 끝나지 않아 기대 행동을 확인하지 못했습니다.")
        if check.kind == "status":
            return result(answer.status == check.value, f"{answer.status} → {check.value}")
        if check.kind in {"contains", "not_contains"}:
            found = any(
                check.value.casefold() in part.casefold() for part in text_parts(found_answer)
            )
            if cut and not found:
                raise ValueError("답변 결과가 잘려 전체 내용의 포함 여부를 확인하지 못했습니다.")
            return result(found if check.kind == "contains" else not found)
        if check.kind in {"rubric", "semantic"}:
            if judge is None:
                raise ValueError("이 실행에는 설명을 판정할 모델이 연결되지 않았습니다.")
            if cut:
                raise ValueError("답변 결과가 잘려 전체 내용을 판정하지 못했습니다.")
            score, reason = judge(check, question, found_answer)
            if not 0 <= score <= 1:
                raise ValueError("평가 모델이 유효한 점수를 반환하지 않았습니다.")
            return result(score >= check.threshold, reason, score)
        if check.kind == "sql_result":
            if answer.status != "answered":
                return result(False, f"결과를 받지 못했습니다: {answer.status}")
            if cut:
                raise ValueError("답변 결과가 잘려 전체 SQL 결과를 비교하지 못했습니다.")
            # This is intentionally never supplied to the answering model.
            read_only_tables(check.value)
            expected = reference(check.value)
            if expected.truncated:
                raise ValueError("기준 SQL 결과가 잘렸습니다. 전체 결과를 비교하지 못했습니다.")
            comparison = result_judge(
                check.value, expected, reference, ordered=check.ordered, strict_ties=True
            )(
                actual
                or QueryResult(answer.columns, answer.rows, 0, types=tuple(answer.column_types))
            )
            return result(comparison.match, comparison.reason)
        if check.kind in {"number", "row_count"} and answer.status != "answered":
            return result(False, f"결과를 받지 못했습니다: {answer.status}")
        if check.kind in {"number", "row_count"} and cut:
            raise ValueError("답변 결과가 잘려 전체 행 수나 수치를 확인하지 못했습니다.")
        match check.kind:
            case "latency":
                value = Decimal(elapsed_ms)
            case "scan_bytes":
                value = Decimal(answer.billed_bytes)
            case "row_count":
                value = Decimal(len(found_answer.rows))
            case "number":
                if len(found_answer.rows) != 1:
                    raise ValueError(
                        "수치 검사는 한 행의 결과에 적용합니다. 표는 SQL 결과 비교를 사용하세요."
                    )
                if check.column:
                    index = found_answer.columns.index(check.column)
                elif len(found_answer.columns) == 1:
                    index = 0
                else:
                    raise ValueError("확인할 결과 컬럼을 지정하세요.")
                raw = found_answer.rows[0][index]
                if raw is None:
                    return result(False, "결과가 NULL입니다.")
                value = Decimal(str(raw))
            case _:
                raise ValueError("지원하지 않는 검사입니다.")
        if not value.is_finite():
            raise ValueError("유한한 수치가 아닙니다.")
        tolerance = Decimal(str(check.tolerance))
        passed = (check.minimum is None or value >= Decimal(str(check.minimum)) - tolerance) and (
            check.maximum is None or value <= Decimal(str(check.maximum)) + tolerance
        )
        return result(passed, str(value))
    except (ValueError, InvalidOperation, IndexError, KeyError) as error:
        return CheckResult(
            kind=check.kind, required=check.required, verdict="unverified", reason=str(error)[:500]
        )
    except Exception as error:
        # Provider and query failures are missing evidence, not an incorrect business answer.
        return CheckResult(
            kind=check.kind,
            required=check.required,
            verdict="unverified",
            reason=f"{type(error).__name__}: {error}"[:500],
        )
