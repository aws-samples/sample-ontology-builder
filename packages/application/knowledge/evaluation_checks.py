"""Checks on the full answer, before results are reduced to a preview."""

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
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


def _said(answer: Answer) -> list[str]:
    """The answer's words: its message, its reason, and a question it asks back. That
    question is usually also its message (core.query.answer): the person sees it once,
    and so does the grader."""
    said = [answer.message, answer.reason_shown]
    if answer.clarification and answer.clarification.question.strip() not in {
        answer.message.strip(),
        answer.reason_shown.strip(),
    }:
        said.append(answer.clarification.question)
    return said


def text_parts(answer: Answer) -> Iterator[str]:
    """Deterministic inclusion checks visit every returned cell, not the screen preview."""
    yield from _said(answer)
    yield from answer.columns
    for row in answer.rows:
        yield from (str(cell) for cell in row if cell is not None)


# What one grade may read of a response: each part, and all of them. A response within
# them is sent whole; a longer one as a bounded view that says what it left out.
PART_LIMIT = 4000
TOTAL_LIMIT = 24_000
# A long text keeps its head and tail, and the numbers of the middle between them.
_HEAD, _TAIL, _MIDDLE_NUMBERS = 2400, 1200, 800
_CELL_LIMIT = 500
# No view is longer, whatever its fixed parts: a grade's cost stays bounded.
HARD_LIMIT = TOTAL_LIMIT + PART_LIMIT
_NUMBER = re.compile(r"\d[\d,.:/-]*\d|\d")
_WORD = re.compile(r"\w{3,}")


@dataclass(frozen=True)
class GraderView:
    """The response as the grader reads it; `omitted`, what of it the grader was not
    shown ("" when nothing: the response is whole)."""

    text: str
    omitted: str = ""


def _fits(parts: list[str]) -> bool:
    size = 0
    for part in parts:
        if len(part) > PART_LIMIT or size + len(part) > TOTAL_LIMIT:
            return False
        size += len(part) + 1
    return True


def _numbers(text: str) -> list[str]:
    return list(dict.fromkeys(_NUMBER.findall(text)))


def _shortened(text: str) -> tuple[str, int, list[str]]:
    """`text` within PART_LIMIT: its head and tail, the characters left out between them,
    and the numbers those held (bounded)."""
    if len(text) <= PART_LIMIT:
        return text, 0, []
    middle = text[_HEAD : len(text) - _TAIL]
    kept: list[str] = []
    size = 0
    for number in _numbers(middle):
        if size + len(number) + 2 > _MIDDLE_NUMBERS:
            break
        kept.append(number)
        size += len(number) + 2
    return f"{text[:_HEAD]} […] {text[len(text) - _TAIL :]}", len(middle), kept


def _focus(reference: str) -> set[str]:
    """What of a reference or criterion a table row may hold: its numbers (also without
    thousands separators) and its words."""
    numbers = _numbers(reference)
    return (
        set(numbers)
        | {n.replace(",", "") for n in numbers}
        | {w.casefold() for w in _WORD.findall(reference)}
    )


def grader_view(answer: Answer, focus: str = "") -> GraderView:
    """The response for the grader, bounded by PART_LIMIT and TOTAL_LIMIT. Over them it is
    a view: each long text's head and tail with the numbers between them, the table's rows
    that hold the reference's numbers and words first, then its first and last rows; and a
    note of everything left out, which the grader is given with it. Never a clipped
    response passed off as whole."""
    parts = list(text_parts(answer))
    if _fits(parts):
        return GraderView(
            json.dumps({"status": answer.status, "content": parts}, ensure_ascii=False)
        )
    left_out: list[str] = []
    content: list[str] = []
    middle_numbers: list[str] = []
    for text in _said(answer):
        short, cut, numbers = _shortened(text)
        content.append(short)
        middle_numbers.extend(numbers)
        if cut:
            left_out.append(f"{len(text):,}자 글의 가운데 {cut:,}자")
    columns: list[str] = []
    for column in answer.columns:
        if sum(len(c) + 3 for c in columns) + len(column[:200]) > PART_LIMIT:
            break
        columns.append(column[:200])
    if len(columns) < len(answer.columns):
        left_out.append(f"열 {len(answer.columns):,}개 중 {len(answer.columns) - len(columns):,}개")

    def cells(row: list[object]) -> tuple[list[str | None], int]:
        shown: list[str | None] = []
        clipped = 0
        for cell in row[: len(columns)]:
            text = None if cell is None else str(cell)
            if text is not None and len(text) > _CELL_LIMIT:
                clipped += 1
                text = text[:_CELL_LIMIT] + "[…]"
            shown.append(text)
        return shown, clipped

    view: dict[str, object] = {
        "status": answer.status,
        "content": content,
        "numbers_in_omitted_text": middle_numbers,
        "columns": columns,
        "total_rows": len(answer.rows),
    }
    budget = TOTAL_LIMIT - len(json.dumps(view, ensure_ascii=False))
    # Rows holding what the reference says first, most of it first; then the first and
    # last rows, alternately: the order a grader most needs them in, all kept in row order.
    wanted = _focus(focus)

    def matches(row: list[object]) -> int:
        cells = [str(c) for c in row if c is not None]
        held = _focus(" ".join(cells)) | {c.casefold() for c in cells}
        return len(wanted & held)

    count = len(answer.rows)
    hits = {i: n for i in range(count) if wanted and (n := matches(answer.rows[i]))}
    scored = sorted(hits, key=lambda i: -hits[i])
    ends = [i for pair in zip(range(count), range(count - 1, -1, -1), strict=True) for i in pair]
    chosen: dict[int, list[str | None]] = {}
    clipped_cells = 0
    for index in dict.fromkeys([*scored, *ends]):
        row, clipped = cells(answer.rows[index])
        size = len(json.dumps({"row": index + 1, "cells": row}, ensure_ascii=False)) + 2
        if size > budget:
            continue
        chosen[index] = row
        clipped_cells += clipped
        budget -= size
    if len(chosen) < count:
        left_out.append(f"결과 {count:,}행 중 {count - len(chosen):,}행")
    if clipped_cells:
        left_out.append(f"{_CELL_LIMIT}자를 넘는 칸 {clipped_cells:,}개의 뒷부분")
    view["rows"] = [{"row": i + 1, "cells": chosen[i]} for i in sorted(chosen)]
    omitted = "; ".join(left_out)
    if omitted:
        view["omitted"] = (
            f"응답이 판정 입력 한도보다 길어 줄였습니다. 생략: {omitted}. "
            "생략된 부분의 내용은 보이지 않습니다."
        )
    text = json.dumps(view, ensure_ascii=False)
    if len(text) > HARD_LIMIT:
        raise ValueError("답변이 판정 모델의 확인 범위를 넘었습니다. 기준을 나누어 주세요.")
    return GraderView(text, omitted)


# An ask-back passes on this grade of its asking about a named open choice.
CLARIFICATION_THRESHOLD = 0.5


def clarification_criterion(choices: list[str]) -> EvaluationCheck:
    """What the grader is asked of an ask-back, as a rubric criterion: whether it asks
    the person to choose among the open choices its case names. Judged by meaning: a
    choice may be named by another word, or shown by the options it offers."""
    return EvaluationCheck(
        kind="rubric",
        value=(
            "응답은 답 대신 사람에게 되묻는 질문이다. 그 질문이 사람에게 다음 기준 중 하나를 "
            f"고르거나 정해 달라고 묻는지 판정한다: {', '.join(choices)}. "
            "단어가 아니라 뜻으로 판정한다. 같은 기준을 다른 말로 부르거나(예: 서비스를 제품·"
            "솔루션·플랫폼·앱으로, 지역을 국가·권역·리전·데이터센터로, 기간을 날짜 범위·월·주·"
            "기준일로), 이름을 쓰지 않고 그 기준의 값들을 선택지로 보여 주어도(예: 서비스 이름들, "
            "지역 이름들, 날짜 범위들) 그 기준을 묻는 것이다. "
            "선택지끼리 서로 다른 부분이 이 기준의 값이라면"
            "(예: 'A(EU)'와 'A(US)', 'A · 서비스1'과 'A · 서비스2') "
            "선택지 이름의 나머지가 무엇이든 그 기준을 묻는 것이다. 질문과 선택지가 함께 보여 주는 "
            "고를 대상이 이 기준 중 하나라면 1점, 이 중 어느 것도 아닌 다른 것(예: 계산 방식, "
            "지표의 정의, 출력 형식)을 묻는다면 0점이다."
        ),
        threshold=CLARIFICATION_THRESHOLD,
        required=False,
    )


def _with_options(answer: Answer) -> Answer:
    """The ask-back as the person reads it: its words and the options they choose from."""
    asked = answer.clarification
    if asked is None or not asked.options:
        return answer
    listed = "\n".join(
        f"- {o.label}" + (f": {o.description}" if o.description else "") for o in asked.options
    )
    return answer.model_copy(update={"message": f"{answer.message}\n\n선택지:\n{listed}"})


def grade_clarification(
    choices: list[str], question: str, answer: Answer, judge: Judge | None
) -> CheckResult:
    """An ask-back graded by whether it asks about one of `choices`; unverified when no
    grader is connected or it gives no grade."""
    criterion = clarification_criterion(choices)
    try:
        if judge is None:
            raise ValueError("이 실행에는 되묻기를 판정할 모델이 연결되지 않았습니다.")
        score, reason = judge(criterion, question, _with_options(answer))
        if not 0 <= score <= 1:
            raise ValueError("평가 모델이 유효한 점수를 반환하지 않았습니다.")
    except Exception as error:
        return CheckResult(
            kind="rubric",
            required=True,
            verdict="unverified",
            reason=f"{type(error).__name__}: {error}"[:500],
        )
    return CheckResult(
        kind="rubric",
        required=True,
        verdict="passed" if score >= CLARIFICATION_THRESHOLD else "failed",
        reason=reason,
        score=score,
    )


def overall(
    results: list[CheckResult], status: str = "answered", clarification: CheckResult | None = None
) -> Verdict:
    """A case's verdict. An ask-back its case accepts (`clarification`, its grade) is
    judged by that grade alone; any other response by its required checks."""
    if clarification is not None and status == "needs_clarification":
        return clarification.verdict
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
