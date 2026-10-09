"""Shared typed SQL-result judgment for operator and registered evaluations."""

from collections.abc import Callable

from core.analysis.athena import QueryResult
from core.query.evaluate import Verdict, compare_results, fixed_days, tie_query


def result_judge(
    sql: str,
    expected: QueryResult,
    reference: Callable[[str], QueryResult],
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
        try:
            ties = reference(ranked)
            if ties.truncated:
                raise ValueError("동점 비교에 필요한 기준 결과가 잘렸습니다.")
        except Exception:
            if strict_ties:
                raise
            ties = None
    return lambda actual: compare_results(
        expected,
        actual,
        ordered=in_order,
        ties=ties,
        alternatives=alternatives or None,
        days=days,
    )
