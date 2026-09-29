"""Check each metric against the source before it is published.

Every metric's SQL goes through the engine's EXPLAIN, which plans the query
without reading data. A filter value the profile sample never showed is looked
up in the newest partition; found, the doubt is lifted, not found, it stays.

Each table's row key (the grain the model stated, plus the temporal partition
keys) is counted on the newest partition: rows against distinct keys. So are the
columns said to identify a concept, when they are not the key: counted unique, the
table's rows are that concept's instances.
"""

import re
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor

from sqlglot import exp

from knoria_core.analysis.athena import QueryFailed, QueryResult
from knoria_core.analysis.link import key_sql
from knoria_core.knowledge.concepts import uniqueness_candidates
from knoria_core.knowledge.edit import EditError, check_denominator, check_metric
from knoria_core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TableKnowledge
from knoria_core.knowledge.sql import (
    JoinDayMismatch,
    LiteralError,
    condition,
    metric_sql,
    newest_partition,
)
from knoria_core.sqltree import all_of, render
from knoria_core.sqltree import table as table_ref

_UNSEEN = re.compile(r"^(?P<column>\w+)에 없는 값 '(?P<value>.*)'$")


def plans_once(query: Callable[[str], QueryResult]) -> Callable[[str], QueryResult]:
    """`query`, each plan (EXPLAIN) asked of the source once however many ask for it:
    two metrics computing alike, or one checked again after its words were edited, plan
    one SQL. The answer, or the failure, is each asker's: a plan that failed (after the
    publish's retries of a transient failure, athena.retrying) marks every metric of that SQL
    invalid by the same reason, as each one's own plan would have. Other queries pass
    through."""
    lock = threading.Lock()
    asked: dict[str, Future[QueryResult]] = {}

    def ask(sql: str) -> QueryResult:
        if not sql.startswith("EXPLAIN "):
            return query(sql)
        with lock:
            planned = asked.get(sql)
            mine = planned is None
            if planned is None:
                planned = asked[sql] = Future()
        if mine:
            try:
                planned.set_result(query(sql))
            except BaseException as error:
                planned.set_exception(error)
        return planned.result()

    return ask


def _count(table: TableKnowledge, where: list[exp.Expression]) -> str:
    query = exp.select("count(*)").from_(table_ref(table.database, table.name))
    return render(query.where(all_of(where)))


def _verify(
    snapshot: KnowledgeSnapshot, metric: MetricKnowledge, query: Callable[[str], QueryResult]
) -> MetricKnowledge:
    problems: list[str] = []
    for problem in metric.problems:
        unseen = _UNSEEN.match(problem)
        if not unseen:
            problems.append(problem)
            continue
        table = snapshot.table(metric.table)
        try:
            where = [condition(table, unseen["column"], "=", unseen["value"])]
        except LiteralError as error:
            problems.append(f"필터 값이 컬럼 타입과 맞지 않음: {error}")
            continue
        sql = _count(table, [*where, *newest_partition(table)])
        try:
            found = int(query(sql).rows[0][0] or 0)
        except QueryFailed as error:
            problems.append(f"값 확인 실패: {error}"[:300])
            continue
        if found == 0:
            problems.append(f"{unseen['column']} = '{unseen['value']}'인 행이 최신 파티션에 없음")
    try:
        query(f"EXPLAIN {metric_sql(snapshot, metric)}")
    except JoinDayMismatch as error:
        problems.append(f"[{error.code}] {error}")
    except LiteralError as error:
        problems.append(f"필터 값이 컬럼 타입과 맞지 않음: {error}")
    except QueryFailed as error:
        problems.append(f"SQL 계획 실패: {error}"[:300])
    return metric.model_copy(
        update={"problems": problems, "status": "invalid" if problems else "valid"}
    )


def row_key(table: TableKnowledge) -> list[str]:
    names = {c.name for c in table.columns}
    grain = [c for c in table.grain_columns if c in names]
    return [
        *table.temporal_partition_keys,
        *(c for c in grain if c not in table.temporal_partition_keys),
    ]


MAX_KEY_TRIES = 5


def _unique(table: TableKnowledge, key: list[str], query: Callable[[str], QueryResult]) -> bool:
    where = all_of(newest_partition(table))
    counting = exp.select("count(*)", f"count(DISTINCT {key_sql(key)})").from_(
        table_ref(table.database, table.name)
    )
    sql = render(counting.where(where) if where is not None else counting)
    try:
        rows, distinct = (int(v or 0) for v in query(sql).rows[0])
    except QueryFailed:
        return False
    return rows == distinct > 0


def _verify_key(table: TableKnowledge, query: Callable[[str], QueryResult]) -> TableKnowledge:
    """The stated grain, or the grain plus one more identifier when the grain repeats
    (a payment line id is unique only within its payment)."""
    key = row_key(table)
    if not key or key == table.temporal_partition_keys:
        return table.model_copy(update={"key_columns": key, "key_verified": False})
    extra = [c.name for c in table.columns if c.role == "identifier" and c.name not in key]
    for candidate in [key, *([*key, c] for c in extra[: MAX_KEY_TRIES - 1])]:
        if _unique(table, candidate, query):
            return table.model_copy(update={"key_columns": candidate, "key_verified": True})
    return table.model_copy(update={"key_columns": key, "key_verified": False})


def _excluded_rows(table: TableKnowledge, column: str, value: str, query) -> int | None:
    try:
        sql = _count(table, [condition(table, column, "=", value), *newest_partition(table)])
        return int(query(sql).rows[0][0] or 0)
    except QueryFailed, LiteralError:
        return None


# An exclusion flag marks exceptions (test or excluded users). One that would leave out
# more than this share of the newest partition is a way of dividing rows, not a flag.
MAX_EXCLUDED_SHARE = 0.05


def _count_excluded(table: TableKnowledge, query: Callable[[str], QueryResult]) -> TableKnowledge:
    if all(c.excludes_rows_when is None for c in table.columns):
        return table
    reference = table.role in {"dimension", "dictionary"}
    columns = []
    for column in table.columns:
        value = column.excludes_rows_when
        if value is None:
            columns.append(column)
            continue
        # A reference table names things; its rows are not figures to leave out.
        rows = None if reference else _excluded_rows(table, column.name, value, query)
        share = rows / table.rows if rows is not None and table.rows else None
        if reference or rows is None or (share is not None and share > MAX_EXCLUDED_SHARE):
            column = column.model_copy(
                update={
                    "excludes_rows_when": None,
                    "excluded_rows": rows,
                    "proposed_exclusion": value,
                }
            )
        else:
            column = column.model_copy(update={"excluded_rows": rows})
        columns.append(column)
    return table.model_copy(update={"columns": columns})


def verify_exclusions(
    snapshot: KnowledgeSnapshot, query: Callable[[str], QueryResult]
) -> KnowledgeSnapshot:
    """Count what each proposed exclusion leaves out of the newest partition, and apply
    only those that look like flags for exceptions; the rest become proposals."""
    with ThreadPoolExecutor(max_workers=6) as pool:
        tables = list(pool.map(lambda t: _count_excluded(t, query), snapshot.tables))
    return snapshot.model_copy(update={"tables": tables})


def verify_keys(
    snapshot: KnowledgeSnapshot, query: Callable[[str], QueryResult]
) -> KnowledgeSnapshot:
    with ThreadPoolExecutor(max_workers=6) as pool:
        tables = list(pool.map(lambda t: _verify_key(t, query), snapshot.tables))
    return snapshot.model_copy(update={"tables": tables})


def _computes_alike(
    snapshot: KnowledgeSnapshot,
    metric: MetricKnowledge,
    fresh: KnowledgeSnapshot,
    verified: MetricKnowledge,
) -> bool:
    """Whether `metric` reads as the SQL the analysis verified `verified` as, so that its
    verdict is `verified`'s. Everything the verdict reads is in that SQL: the metric's
    filters, its denominator, the table's row rules (excluded and inherited) and its
    newest partition (metric_query), so a rule edited or a partition moved writes other
    SQL and is planned again. What the verdict reads besides the plan, the rows holding
    a filter value the profile did not see, asks of those same filter values over the
    same newest partition, from the same run's profiles: unchanged when only the words
    (label, synonyms, description) are. A person's scope is no input: it is applied to
    questions, not to the knowledge verified."""
    try:
        return metric_sql(snapshot, metric) == metric_sql(fresh, verified)
    except Exception:  # one it cannot write is verified again, to say why
        return False


def verify_changed(
    snapshot: KnowledgeSnapshot, fresh: KnowledgeSnapshot, query: Callable[[str], QueryResult]
) -> KnowledgeSnapshot:
    """Check again, after the merge and the replayed edits, each metric of the analysed
    tables that is not the one the analysis verified: a published metric kept over a
    new analysis, or one a person's edit redefined. Against the tables as they are now
    (a column gone is known without asking), then planned like any metric."""
    found = {m.id: m for m in fresh.metrics}
    analysed = {t.id for t in fresh.tables}

    def check(metric: MetricKnowledge) -> MetricKnowledge:
        if metric.table not in analysed or found.get(metric.id) == metric:
            return metric
        try:
            check_metric(metric, snapshot.table(metric.table))
            check_denominator(snapshot, metric)
        except EditError as error:
            return metric.model_copy(update={"status": "invalid", "problems": [str(error)]})
        verified = found.get(metric.id)
        if verified is not None and _computes_alike(snapshot, metric, fresh, verified):
            # Its words changed (a label, synonyms, a description), not what it computes:
            # the analysis planned this SQL already, and its verdict stands.
            return metric.model_copy(
                update={"status": verified.status, "problems": verified.problems}
            )
        return _verify(snapshot, metric, query)

    with ThreadPoolExecutor(max_workers=6) as pool:
        metrics = list(pool.map(check, snapshot.metrics))
    return snapshot.model_copy(update={"metrics": metrics})


def verify_metrics(
    snapshot: KnowledgeSnapshot, query: Callable[[str], QueryResult]
) -> KnowledgeSnapshot:
    with ThreadPoolExecutor(max_workers=6) as pool:
        metrics = list(pool.map(lambda m: _verify(snapshot, m, query), snapshot.metrics))
    return snapshot.model_copy(update={"metrics": metrics})


def verify_identities(
    snapshot: KnowledgeSnapshot, query: Callable[[str], QueryResult]
) -> KnowledgeSnapshot:
    """Count each concept claim that is not a table's key, within the newest partition."""
    tables = {t.id: t for t in snapshot.tables}
    candidates = uniqueness_candidates(snapshot)

    def unique(candidate: tuple[str, list[str]]) -> bool:
        table = tables[candidate[0]]
        return _unique(table, [*table.temporal_partition_keys, *candidate[1]], query)

    with ThreadPoolExecutor(max_workers=6) as pool:
        found = list(pool.map(unique, candidates))
    unique_sets: dict[str, list[list[str]]] = {}
    for (table_id, columns), is_unique in zip(candidates, found, strict=True):
        if is_unique:
            unique_sets.setdefault(table_id, []).append(columns)
    return snapshot.model_copy(
        update={
            "tables": [
                t.model_copy(update={"unique_sets": unique_sets.get(t.id, [])})
                for t in snapshot.tables
            ]
        }
    )
