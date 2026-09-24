"""Check each metric against the source before it is published.

Every metric's SQL goes through the engine's EXPLAIN, which plans the query
without reading data. A filter value the profile sample never showed is looked
up in the newest partition; found, the doubt is lifted, not found, it stays.

Each table's row key (the grain the model stated, plus the temporal partition
keys) is counted on the newest partition: rows against distinct keys.
"""

import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from knoria_core.analysis.athena import QueryFailed, QueryResult
from knoria_core.analysis.link import key_sql
from knoria_core.analysis.profile import ident
from knoria_core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TableKnowledge
from knoria_core.knowledge.sql import LiteralError, condition_sql, metric_sql, partition_sql

_UNSEEN = re.compile(r"^(?P<column>\w+)에 없는 값 '(?P<value>.*)'$")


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
            where = [condition_sql(table, unseen["column"], "=", unseen["value"])]
        except LiteralError as error:
            problems.append(f"필터 값이 컬럼 타입과 맞지 않음: {error}")
            continue
        where += partition_sql(table)
        sql = (
            f"SELECT count(*) FROM {ident(table.database)}.{ident(table.name)} "
            f"WHERE {' AND '.join(where)}"
        )
        try:
            found = int(query(sql).rows[0][0] or 0)
        except QueryFailed as error:
            problems.append(f"값 확인 실패: {error}"[:300])
            continue
        if found == 0:
            problems.append(f"{unseen['column']} = '{unseen['value']}'인 행이 최신 파티션에 없음")
    try:
        query(f"EXPLAIN {metric_sql(snapshot, metric)}")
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
    where = partition_sql(table)
    sql = (
        f"SELECT count(*), count(DISTINCT {key_sql(key)}) "
        f"FROM {ident(table.database)}.{ident(table.name)}"
        + (f" WHERE {' AND '.join(where)}" if where else "")
    )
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
        where = [condition_sql(table, column, "=", value), *partition_sql(table)]
        sql = (
            f"SELECT count(*) FROM {ident(table.database)}.{ident(table.name)} "
            f"WHERE {' AND '.join(where)}"
        )
        return int(query(sql).rows[0][0] or 0)
    except QueryFailed, LiteralError:
        return None


def _count_excluded(table: TableKnowledge, query: Callable[[str], QueryResult]) -> TableKnowledge:
    if all(c.excludes_rows_when is None for c in table.columns):
        return table
    columns = [
        c
        if c.excludes_rows_when is None
        else c.model_copy(
            update={"excluded_rows": _excluded_rows(table, c.name, c.excludes_rows_when, query)}
        )
        for c in table.columns
    ]
    return table.model_copy(update={"columns": columns})


def verify_exclusions(
    snapshot: KnowledgeSnapshot, query: Callable[[str], QueryResult]
) -> KnowledgeSnapshot:
    """How many rows each exclusion rule leaves out of the newest partition: the evidence."""
    with ThreadPoolExecutor(max_workers=6) as pool:
        tables = list(pool.map(lambda t: _count_excluded(t, query), snapshot.tables))
    return snapshot.model_copy(update={"tables": tables})


def verify_keys(
    snapshot: KnowledgeSnapshot, query: Callable[[str], QueryResult]
) -> KnowledgeSnapshot:
    with ThreadPoolExecutor(max_workers=6) as pool:
        tables = list(pool.map(lambda t: _verify_key(t, query), snapshot.tables))
    return snapshot.model_copy(update={"tables": tables})


def verify_metrics(
    snapshot: KnowledgeSnapshot, query: Callable[[str], QueryResult]
) -> KnowledgeSnapshot:
    with ThreadPoolExecutor(max_workers=6) as pool:
        metrics = list(pool.map(lambda m: _verify(snapshot, m, query), snapshot.metrics))
    return snapshot.model_copy(update={"metrics": metrics})
