"""Answer a question: spec, SQL, execution, and results with code names."""

import time
from collections.abc import Callable
from datetime import date
from typing import Any

import sqlglot
from pydantic import BaseModel

from knoria_core.analysis.athena import QueryFailed, QueryResult
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.compile import CompileError, compile_spec
from knoria_core.query.intent import IntentError, to_spec
from knoria_core.query.spec import Clarification, QuerySpec
from knoria_core.query.terms import grounded_options


class Answer(BaseModel):
    question: str
    status: str  # answered | needs_clarification | not_answerable | failed
    spec: QuerySpec | None = None
    # The path that wrote the SQL: the model's QuerySpec, compiled to SQL (an AST) here.
    engine: str = "queryspec"
    sql: str = ""
    # The same SQL laid out for reading.
    sql_pretty: str = ""
    columns: list[str] = []
    rows: list[list[str | None]] = []
    notes: list[str] = []
    message: str = ""
    knowledge_version: int
    # Asked back: a word the knowledge does not know, with candidates to choose from.
    clarification: Clarification | None = None
    elapsed_ms: dict[str, int] = {}
    tokens: dict[str, int] = {}
    scanned_bytes: int = 0


def _name_label(label: str) -> str:
    """ "국가코드" -> "국가 이름": the name beside a code names the thing, not the code."""
    return f"{label.removesuffix('코드').strip() or label} 이름"


def answer(
    question: str,
    snapshot: KnowledgeSnapshot,
    *,
    client: Any,
    model_id: str,
    run_sql: Callable[[str, str], QueryResult],
    today: date,
    history: list[dict[str, str]] | None = None,
    answered: list[dict[str, str]] | None = None,
) -> Answer:
    """`run_sql(base_table, sql)` runs where the base table's source lives. `answered`:
    what the user already said about this question's words when it asked back."""
    result = Answer(question=question, status="failed", knowledge_version=snapshot.version)
    failed: tuple[QuerySpec | None, str] | None = None
    # A spec that does not compile or run is sent back once with the reason: the
    # model names a metric that does not exist more often than it misreads a question.
    for attempt in range(2):
        started = time.monotonic()
        try:
            spec, tokens = to_spec(
                question,
                snapshot,
                client,
                model_id,
                today,
                history=history,
                failed=failed,
                answered=answered,
            )
        except IntentError as error:
            if attempt or not error.raw:
                return result.model_copy(update={"message": str(error)})
            # An answer out of shape is sent back once, as a spec that does not compile is.
            failed = (None, error.raw)
            continue
        result.spec = spec
        result.tokens = {k: result.tokens.get(k, 0) + v for k, v in tokens.items()}
        result.elapsed_ms["intent"] = result.elapsed_ms.get("intent", 0) + int(
            (time.monotonic() - started) * 1000
        )
        if not spec.answerable and spec.clarify:
            return result.model_copy(
                update={
                    "status": "needs_clarification",
                    "clarification": grounded_options(spec.clarify, snapshot),
                    "message": spec.clarify.question,
                }
            )
        if not spec.answerable:
            return result.model_copy(update={"status": "not_answerable", "message": spec.reason})
        try:
            compiled = compile_spec(snapshot, spec)
        except CompileError as error:
            failed = (spec, str(error))
            continue
        result.sql = compiled.sql
        result.sql_pretty = sqlglot.parse_one(compiled.sql, dialect="trino").sql(
            dialect="trino", pretty=True
        )
        result.notes = [*([spec.reason] if spec.reason else []), *compiled.notes]
        started = time.monotonic()
        try:
            rows = run_sql(compiled.base_table, compiled.sql)
        except QueryFailed as error:
            failed = (spec, f"쿼리 실행 실패: {error}")
            continue
        result.elapsed_ms["query"] = int((time.monotonic() - started) * 1000)
        if attempt:
            result.notes.append(
                f"첫 해석이 실패해 다시 해석했습니다: {failed[1] if failed else ''}"
            )
        break
    else:
        return result.model_copy(update={"message": failed[1] if failed else ""})
    result.scanned_bytes = rows.scanned_bytes

    domains = {d.id: d.values for d in snapshot.code_domains}
    # The SQL returns each dimension, then its name column when one was joined,
    # then the measures. Code names from code lists are added here.
    columns: list[str] = []
    layout: list[tuple[str, str | None]] = []  # (kind, code domain)
    for index, dimension in enumerate(spec.dimensions):
        columns.append(dimension.label)
        layout.append(("value", None))
        if f"d{index}" in compiled.name_columns:
            columns.append(_name_label(dimension.label))
            layout.append(("value", None))
        if f"d{index}" in compiled.code_columns:
            columns.append(_name_label(dimension.label))
            layout.append(("code", compiled.code_columns[f"d{index}"]))
    columns += [m.label for m in spec.measures]
    rendered = []
    for row in rows.rows:
        out: list[str | None] = []
        values = iter(row)
        for kind, domain in layout:
            if kind == "code":
                out.append(domains.get(domain or "", {}).get(out[-1] or "", None))
            else:
                out.append(next(values))
        out += list(values)
        rendered.append(out)
    return result.model_copy(update={"status": "answered", "columns": columns, "rows": rendered})
