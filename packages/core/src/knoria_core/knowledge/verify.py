"""Check each metric against the source before it is published.

Every metric's SQL goes through the engine's EXPLAIN, which plans the query
without reading data. A filter value the profile sample never showed is looked
up in the newest partition; found, the doubt is lifted, not found, it stays.
"""

import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from knoria_core.analysis.athena import QueryFailed, QueryResult
from knoria_core.analysis.profile import ident
from knoria_core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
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


def verify_metrics(
    snapshot: KnowledgeSnapshot, query: Callable[[str], QueryResult]
) -> KnowledgeSnapshot:
    with ThreadPoolExecutor(max_workers=6) as pool:
        metrics = list(pool.map(lambda m: _verify(snapshot, m, query), snapshot.metrics))
    return snapshot.model_copy(update={"metrics": metrics})
