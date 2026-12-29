"""Full read bounds and truthful display previews for registered evaluations."""

import hashlib
import json

from sqlglot import parse_one

from application.knowledge.evaluation_models import ReferenceResult
from core.analysis.athena import QueryResult
from core.query.answer import Answer
from core.query.column_schema import project_schema, read_schema
from core.query.evaluate import result_digest
from core.query.spec import ROWS_SHOWN
from core.sqltree import DIALECT, render

EXACT_DIGEST_PREFIX = "v1:"


def result_of(answer: Answer) -> QueryResult:
    return QueryResult(
        answer.columns,
        answer.rows,
        0,
        truncated=any(n.code.startswith("answer.truncated") for n in answer.notes),
        types=tuple(answer.column_types),
    )


def full_sql(answer: Answer) -> str | None:
    """Remove only a proven screen cap, never a user's top-N limit."""
    if not result_of(answer).truncated or not answer.sql:
        return None
    query = parse_one(answer.sql, read=DIALECT)
    limit = query.args.get("limit")
    if answer.engine == "queryspec":
        if answer.spec is None or answer.spec.top is not None:
            return None
    elif limit is None:
        return answer.sql
    elif answer.total_rows is None or answer.total_rows <= len(answer.rows):
        # A later path's SQL is stored as it ran, under its runner's cap (scoped_sql.later_sql).
        # Only rows counted past those shown prove the screen alone cut them: a limit its writer
        # wrote, or the newest rows chosen inside it, is never counted (answer._later_counter).
        return None
    if limit is None or str(limit.expression) not in {str(ROWS_SHOWN), str(ROWS_SHOWN + 1)}:
        return None
    query.set("limit", None)
    return render(query)


def preview(result: QueryResult) -> tuple[list[str], list[list[str | None]]]:
    """Bound output by characters as well as rows; a single cell can be enormous."""
    columns = [str(c)[:200] for c in result.columns[:40]]
    rows: list[list[str | None]] = []
    remaining = 12_000
    for row in result.rows[:20]:
        values = [None if v is None else str(v)[:500] for v in row[:40]]
        size = sum(len(v or "") for v in values)
        if size > remaining:
            break
        rows.append(values)
        remaining -= size
    return columns, rows


def bounded_result(result: ReferenceResult) -> ReferenceResult:
    """Limit the report once, before saving; full values already decided the checks."""
    safe = result.model_copy(deep=True)
    safe.title, safe.intended_reason = safe.title[:160], safe.intended_reason[:2000]
    safe.reviewed_by = safe.reviewed_by[:240]
    answers = [safe.before, *([safe.after] if safe.after else [])]
    for answer in answers:
        schema = read_schema(answer.columns, answer.column_schema)
        answer.columns, answer.rows = preview(QueryResult(answer.columns, answer.rows, 0))
        answer.column_schema = (
            project_schema(schema, range(len(answer.columns)))
            if answer.status == "answered"
            else None
        )
        answer.sql, answer.message = answer.sql[:8000], answer.message[:2000]
        answer.error = answer.error[:500]
        for check in answer.checks:
            check.reason = check.reason[:500]
    # Twenty results, even with both answers and escaped cell values, fit one API page.
    for _ in range(8):
        if len(safe.model_dump_json().encode()) <= 160_000:
            return safe
        for answer in answers:
            answer.rows = answer.rows[: len(answer.rows) // 2]
            answer.columns = [c[: len(c) // 2] for c in answer.columns]
            answer.sql, answer.message = (
                answer.sql[: len(answer.sql) // 2],
                answer.message[: len(answer.message) // 2],
            )
            for check in answer.checks:
                check.reason = check.reason[: len(check.reason) // 2]
    raise ValueError("평가 결과가 너무 큽니다. 기준 질문을 나누어 주세요.")


def answer_digest(answer: Answer, result: QueryResult) -> str:
    """The original normalized digest, kept for readers rolled back to an older release."""
    content = [
        answer.status,
        result.columns,
        result_digest(result.rows),
        result.truncated,
        [answer.message, answer.reason_shown] if not result.rows else [],
    ]
    if answer.coverage:
        content.append(answer.coverage.get("state"))
    return hashlib.sha256(
        json.dumps(content, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def exact_answer_digest(answer: Answer, result: QueryResult) -> str:
    """Full values and column types without rounding, trimming or parsing text as numbers.

    Rows remain a multiset: their order does not change an answer, and duplicates count.
    Required SQL order is graded by the case's checks, independently of this digest.
    """
    content = [
        answer.status,
        result.columns,
        result.types,
        sorted(json.dumps(row, ensure_ascii=False) for row in result.rows),
        result.truncated,
        [answer.message, answer.reason_shown] if not result.rows else [],
    ]
    if answer.coverage:
        content.append(answer.coverage.get("state"))
    return (
        EXACT_DIGEST_PREFIX
        + hashlib.sha256(
            json.dumps(content, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
    )
