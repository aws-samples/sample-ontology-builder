"""Answer a question: spec, SQL, execution, and results with code names."""

import time
from collections.abc import Callable, Sequence
from datetime import date
from typing import Any

import sqlglot
from pydantic import BaseModel

from knoria_core.analysis.athena import QueryFailed, QueryResult
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.compile import CompileError, compile_spec
from knoria_core.query.intent import IntentError, to_spec
from knoria_core.query.path import Fallthrough, Path, PathAnswer
from knoria_core.query.review import read_of, review
from knoria_core.query.spec import Clarification, QuerySpec
from knoria_core.query.terms import grounded_options


class Answer(BaseModel):
    question: str
    status: str  # answered | needs_clarification | not_answerable | failed | chat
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
    # What a path wrote before its SQL when that is not the SQL (Ontop's SPARQL).
    source: str = ""
    # The paths that did not answer, and why, before the one that did.
    fallthrough: list[Fallthrough] = []


def _name_label(label: str) -> str:
    """ "국가코드" -> "국가 이름": the name beside a code names the thing, not the code."""
    return f"{label.removesuffix('코드').strip() or label} 이름"


def _by_spec(
    question: str,
    snapshot: KnowledgeSnapshot,
    *,
    client: Any,
    model_id: str,
    run_sql: Callable[[str, str], QueryResult],
    today: date,
    history: list[dict[str, str]] | None,
    answered: list[dict[str, str]] | None,
    check: bool,
) -> tuple[Answer, Fallthrough | None]:
    """The QuerySpec path, and why a later path should try when it did not answer."""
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
                message = str(error)
                return result.model_copy(update={"message": message}), _fell("intent", message)
            # An answer out of shape is sent back once, as a spec that does not compile is.
            failed = (None, error.raw)
            continue
        result.spec = spec
        result.tokens = {k: result.tokens.get(k, 0) + v for k, v in tokens.items()}
        result.elapsed_ms["intent"] = result.elapsed_ms.get("intent", 0) + int(
            (time.monotonic() - started) * 1000
        )
        if not spec.answerable and spec.chat.strip() and not spec.clarify:
            # Not a question about the data (a greeting): replied to, no path after tries.
            return result.model_copy(update={"status": "chat", "message": spec.chat.strip()}), None
        if not spec.answerable and spec.clarify:
            asked = result.model_copy(
                update={
                    "status": "needs_clarification",
                    "clarification": grounded_options(spec.clarify, snapshot),
                    "message": spec.clarify.question,
                }
            )
            return asked, None
        if not spec.answerable:
            kind = "shape" if spec.unsupported else "not_answerable"
            refused = result.model_copy(update={"status": "not_answerable", "message": spec.reason})
            return refused, _fell(kind, spec.reason, shape=spec.unsupported)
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
        if not attempt and rows.rows and _all_empty(rows.rows, len(spec.measures)):
            # Conditions that miss each other (an id guessed beside a name) leave nothing:
            # read once more before another path tries.
            failed = (spec, _EMPTY)
            continue
        if attempt:
            result.notes.append(
                f"첫 해석이 실패해 다시 해석했습니다: {failed[1] if failed else ''}"
            )
        break
    else:
        message = failed[1] if failed else ""
        kind = "run" if message.startswith("쿼리 실행 실패") else "compile"
        return result.model_copy(update={"message": message}), _fell(kind, message, sql=result.sql)
    result.scanned_bytes = rows.scanned_bytes
    if len(rows.rows) >= spec.limit:
        result.notes.append(
            f"결과가 {spec.limit}행에서 잘렸습니다. 모두 보려면 전부 보여 달라고 물어 주세요."
        )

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
    if compiled.labels:
        # A query of its own shape (a funnel's steps) names its columns itself.
        columns, layout = list(compiled.labels), []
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
    found = result.model_copy(update={"status": "answered", "columns": columns, "rows": rendered})
    if rendered and _all_empty(rendered, len(spec.measures)):
        return found, _fell("empty", "행은 있지만 수치가 모두 비어 있습니다.", sql=result.sql)
    if check:
        # Compiled and run is not yet answered: read what the SQL computes against the question.
        started = time.monotonic()
        verdict, used = review(
            question,
            read_of(spec),
            result.sql,
            result.notes,
            columns,
            rendered,
            client=client,
            model_id=model_id,
        )
        found.elapsed_ms["review"] = int((time.monotonic() - started) * 1000)
        found.tokens = {k: found.tokens.get(k, 0) + used.get(k, 0) for k in {*found.tokens, *used}}
        if not verdict.answers:
            return found, _fell("doubted", verdict.problem, sql=result.sql)
    return found, None


_EMPTY = (
    "행은 나왔지만 수치가 모두 비었습니다. 조건끼리 어긋나지 않았는지, 카탈로그에서 보지 못한 "
    "id나 값을 추측해 걸지 않았는지 확인하고 다시 답하세요."
)


def _fell(kind: str, reason: str, *, shape: str = "", sql: str = "") -> Fallthrough:
    return Fallthrough(engine="queryspec", kind=kind, reason=reason, shape=shape, sql=sql)


def _all_empty(rows: list[list[str | None]], measures: int) -> bool:
    """Every figure of every row is empty: what was kept and dropped left nothing."""
    return bool(measures) and all(all(v is None for v in row[-measures:]) for row in rows)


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
    later: Sequence[Path] = (),
    on_path: Callable[[str], None] | None = None,
    check: bool = False,
) -> Answer:
    """`run_sql(base_table, sql)` runs where the base table's source lives. `answered`:
    what the user already said about this question's words when it asked back.

    The QuerySpec answers first. When it cannot say the question, cannot compile or run
    it, or its figures come back empty, each of the `later` paths tries in turn (Ontop,
    then SQL the model writes), over the same knowledge and the same firewall; the
    answer says which path gave it and why the ones before did not. `on_path` hears each
    path as it starts. `check`: an answer the QuerySpec gave is read once more against
    the question, and one found to compute another thing goes on like the others.
    """
    if on_path:
        on_path("queryspec")
    first, fell = _by_spec(
        question,
        snapshot,
        client=client,
        model_id=model_id,
        run_sql=run_sql,
        today=today,
        history=history,
        answered=answered,
        check=check,
    )
    if fell is None or not later:
        return first.model_copy(update={"fallthrough": [fell] if fell else []})
    passed = [fell]
    tokens = dict(first.tokens)
    elapsed = dict(first.elapsed_ms)
    kept: tuple[Path, PathAnswer] | None = None

    def by(path: Path, got: PathAnswer) -> Answer:
        """The answer a later path gave, with why each before it did not answer."""
        return first.model_copy(
            update={
                "status": "answered",
                "engine": path.engine,
                "sql": got.sql,
                "sql_pretty": got.sql,
                "source": got.source,
                "columns": got.columns,
                "rows": got.rows,
                "notes": got.notes,
                "message": "",
                "clarification": None,
                "fallthrough": passed,
                "tokens": tokens,
                "elapsed_ms": elapsed,
                "scanned_bytes": got.scanned_bytes,
            }
        )

    for path in later:
        if on_path:
            on_path(path.engine)
        started = time.monotonic()
        try:
            got = path.run(question, snapshot)
        except Exception as error:  # a later path failing is reported, not raised
            got = PathAnswer(status="failed", message=f"{type(error).__name__}: {error}"[:500])
        elapsed[path.engine] = int((time.monotonic() - started) * 1000)
        tokens = {k: tokens.get(k, 0) + got.tokens.get(k, 0) for k in {*tokens, *got.tokens}}
        if got.status == "answered" and got.rows and not _all_empty(got.rows, 1):
            doubt = None
            if check:
                verdict, used = review(
                    question,
                    {"path": path.engine, **({"sparql": got.source} if got.source else {})},
                    got.sql,
                    got.notes,
                    got.columns,
                    got.rows,
                    client=client,
                    model_id=model_id,
                )
                tokens = {k: tokens.get(k, 0) + used.get(k, 0) for k in {*tokens, *used}}
                if not verdict.answers:
                    doubt = Fallthrough(
                        engine=path.engine, kind="doubted", reason=verdict.problem, sql=got.sql
                    )
            if doubt is None:
                return by(path, got)
            passed.append(doubt)
            # Kept for want of a better one: better than none when no path after answers.
            kept = kept or (path, got)
            continue
        kind = {"not_answerable": "not_answerable", "answered": "empty"}.get(got.status, "failed")
        reason = got.message or ("결과가 비어 있습니다." if got.status == "answered" else "")
        passed.append(Fallthrough(engine=path.engine, kind=kind, reason=reason, sql=got.sql))
    if first.status != "answered" and kept is not None:
        # Doubted, yet the only answer: it stands, with every reason, its own doubt too.
        return by(*kept)
    return first.model_copy(update={"fallthrough": passed, "tokens": tokens, "elapsed_ms": elapsed})
