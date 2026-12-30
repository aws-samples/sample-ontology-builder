"""A stored answer's whole result, for an evaluation and for the person who asked
(questions/full_result), and the truthful previews a registered evaluation keeps."""

import hashlib
import json
from collections.abc import Callable
from datetime import date

from sqlglot import parse_one

from application.knowledge.evaluation_models import ReferenceResult
from core.analysis.athena import QueryResult
from core.knowledge.identifiers import on_source, physical_ids
from core.knowledge.impact import planned
from core.knowledge.model import KnowledgeSnapshot
from core.query import withheld_defaults
from core.query.answer import Answer
from core.query.column_schema import ColumnRole, ColumnSchema, project_schema, read_schema
from core.query.display_outputs import requested
from core.query.evaluate import read_only_tables, result_digest
from core.query.firewall import Refused
from core.query.plan.periods import today
from core.query.result_window import canonical_sql_hash
from core.query.row_policy import certified_sql, has_row_policies
from core.query.spec import ROWS_SHOWN, QuerySpec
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


def whole_rows(answer: Answer, run: Callable[[str], QueryResult]) -> QueryResult | None:
    """Every row of a stored answer the screen cut: its SQL without the screen's cap, read by
    `run` (runs_again; an evaluation's own copy of the data). As the engine returns them, by the
    SQL's own names: what the screen shows of them is core.query.whole_result's. None: not cut,
    or nothing proves that the screen alone cut it (full_sql)."""
    sql = full_sql(answer)
    return run(sql) if sql else None


# What an answer says of rows left out by what its person may not read: a rule of the knowledge,
# a default filter of the project's. The SQL shown to them, and kept with the answer, is not all
# of the one that ran.
_UNSEEN = frozenset({"rows.hidden_rule", withheld_defaults.APPLIED})


def runs_again(
    answer: Answer,
    snapshot: KnowledgeSnapshot,
    run_sql: Callable[..., QueryResult],
    day: date | None = None,
) -> Callable[[str], QueryResult]:
    """A stored answer's SQL run once more where its tables lie, by `run_sql` (QuestionRunner.
    sql_runner over `snapshot`), which holds it to what its person may read now and to the rows
    the knowledge leaves out of every count. `day`: the one it was asked on.

    A spec's SQL leaves those rows out as the plan writes it, and ran on the compiler's word for
    it (row_policy.certified_sql). Its stored text is no such word. The spec compiled again on
    this knowledge, to the very SQL stored, is one, and with it runs what the person was not
    shown. An answer that says there was such a thing does not run without it."""

    def run(sql: str) -> QueryResult:
        try:
            tables = [t.id for t in answer.read.tables] if answer.read else []
            table = sql_base(snapshot, sql, tables)
        except ValueError as error:
            # A table it reads is not in the knowledge its person sees now.
            raise Refused(str(error)) from error
        unseen = any(n.code in _UNSEEN for n in answer.notes)
        made = _compiled_again(answer, snapshot, day or today(), unseen)
        if made is not None:
            runs, shown = made
            checked = [shown] if shown else []
            return run_sql(table, certified_sql(snapshot, runs, table), *checked)
        if unseen:
            raise Refused("이 답이 뺀 행을 그대로 빼고 다시 조회할 수 있다고 확인하지 못했습니다.")
        return run_sql(table, sql)

    return run


def _compiled_again(
    answer: Answer, snapshot: KnowledgeSnapshot, day: date, unseen: bool
) -> tuple[str, str] | None:
    """The SQL that runs, without the screen's cap, and the one shown for it where they differ;
    None where the compiler's word is not needed, or it writes another SQL now."""
    spec = answer.spec
    if answer.engine != "queryspec" or spec is None or not (unseen or has_row_policies(snapshot)):
        return None
    made = planned(snapshot, spec, answer.question, day)
    if isinstance(made, str) or bool(made.checked_sql) is not unseen:
        return None
    runs, shown = made.sql, made.checked_sql or made.sql
    stored = canonical_sql_hash(answer.sql)
    if canonical_sql_hash(shown) != stored:
        runs, shown = (_as_listed(answer, spec, sql) for sql in (runs, shown))
        if canonical_sql_hash(shown) != stored:
            return None
    every, seen = (full_sql(answer.model_copy(update={"sql": sql})) for sql in (runs, shown))
    return (every, seen if unseen else "") if every and seen else None


def _as_listed(answer: Answer, spec: QuerySpec, sql: str) -> str:
    """The plan's SQL with its columns put as the question lists them, as its answer's were once
    it was made (display_outputs.requested); as it is where that puts them no other way."""
    roles = [ColumnRole(role="dimension") for _ in spec.dimensions]
    roles += [ColumnRole(role="measure") for _ in spec.measures]
    made = {
        "sql": sql,
        "columns": [x.label for x in (*spec.dimensions, *spec.measures)],
        "column_schema": ColumnSchema(columns=tuple(roles)),
        # Of the SQL alone: no row of the answer is laid out here.
        "rows": [],
        "column_types": [],
        "column_readings": [],
        "read": None,
    }
    return requested(answer.model_copy(update=made)).sql


def sql_base(snapshot: KnowledgeSnapshot, sql: str, hints: list[str]) -> str:
    """Bind SQL to its declared source, preserving canonical hints over old SQL names."""
    ids = {table.id for table in snapshot.tables}
    chosen = ids.intersection(hints)
    if not chosen:
        chosen = {snapshot.table_aliases[name] for name in hints if name in snapshot.table_aliases}
    sources = {snapshot.table(table).source_id for table in chosen}
    if len(sources) == 1:
        snapshot = on_source(snapshot, next(iter(sources)))
    names = physical_ids(snapshot)
    tables = sorted(read_only_tables(sql))
    if not tables or any(table.lower() not in names for table in tables):
        raise ValueError("기준 SQL의 소스를 하나로 식별할 수 없습니다.")
    return names[tables[0].lower()]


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
