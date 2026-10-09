"""Full read bounds and truthful display previews for registered evaluations."""

import hashlib
import json

from sqlglot import parse_one

from core.analysis.athena import QueryResult
from core.query.answer import Answer
from core.query.evaluate import result_digest
from core.query.spec import ROWS_SHOWN
from core.sqltree import DIALECT, render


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
    if answer.engine != "queryspec":
        # The later runner adds its cap after storing this original SQL.
        return answer.sql
    if answer.spec is None or answer.spec.top is not None:
        return None
    query = parse_one(answer.sql, read=DIALECT)
    limit = query.args.get("limit")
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


def answer_digest(answer: Answer, result: QueryResult) -> str:
    """Compare complete values, independently from the display preview and latency."""
    content = [
        answer.status,
        result.columns,
        result_digest(result.rows),
        result.truncated,
        [answer.message, answer.reason_shown] if not result.rows else [],
    ]
    return hashlib.sha256(
        json.dumps(content, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
