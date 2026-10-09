"""Shared typed SQL-result judgment for operator and registered evaluations."""

from collections.abc import Callable

from core.analysis.athena import QueryResult
from core.query.evaluate import Verdict, compare_results, fixed_days, tie_query


def result_judge(
    sql: str,
    expected: QueryResult,
    reference: Callable[[str], QueryResult | None],
    *,
    ordered: bool | None = None,
    keys: list[list[str]] | None = None,
    strict_ties: bool = False,
) -> Callable[[QueryResult], Verdict]:
    ranked = tie_query(sql)
    in_order = ranked is not None if ordered is None else ordered
    at = {name: i for i, name in enumerate(expected.columns)}
    alternatives = [[at[n] for n in group if n in at] for group in keys or []]
    alternatives = [group for group in alternatives if len(group) > 1]
    days = fixed_days(sql)
    ties: QueryResult | None = None
    if in_order and ranked:
        ties = reference(ranked)
        if strict_ties and (ties is None or ties.truncated):
            raise ValueError("동점 비교에 필요한 전체 기준 결과를 확인하지 못했습니다.")
    return lambda actual: compare_results(
        expected,
        actual,
        ordered=in_order,
        ties=ties,
        alternatives=alternatives or None,
        days=days,
    )
