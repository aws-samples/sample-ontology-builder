"""Apply an existing report's top N after a requested change to its eligibility."""

import re

from sqlglot import exp

from core.query.previous_answer import PreviousAnswer, _parsed, authored

_FILTER_REPORT = re.compile(
    r"(?:restrict|filter|narrow) (?:the|this) (?:list|report|results) to (?P<criteria>.+?),? "
    r"(?:keeping|retaining) the same (?:output|columns) and (?:sorting|order)\.?",
    re.IGNORECASE,
)
_PRIOR_SELECTION = re.compile(
    r"\b(?:those|these|previous(?:ly)?|shown|displayed|original|top|bottom|first|last|among"
    r"|within|except|instead|already|earlier|returned|visible|listed)\b"
    r"|\b(?:in|on|from) (?:this|that|the (?:current|same)) "
    r"(?:list|report|results?|selection|page|screen|table)\b"
    r"|\bon (?:the )?screen\b",
    re.IGNORECASE,
)


def _simple_select(query: exp.Select, allowed: set[str]) -> bool:
    return all(not value or key in allowed for key, value in query.args.items())


def rerank_filtered_report(sql: str, previous: PreviousAnswer, question: str) -> str:
    """Move the previous limit to the final projection when it repeats the previous order.

    The writer sometimes wraps the previous limited result in a CTE before filtering.
    Require the same output expressions, ordered keys, input relation and initial
    conditions. An explicit selection from the previously displayed rows keeps its cut.
    """
    edit = _FILTER_REPORT.fullmatch(question.strip())
    if not edit or _PRIOR_SELECTION.search(edit["criteria"]):
        return sql
    before, after = _parsed(authored(previous.sql)), _parsed(sql)
    if not isinstance(before, exp.Select) or not isinstance(after, exp.Select):
        return sql
    limit, order = before.args.get("limit"), before.args.get("order")
    if (
        not isinstance(limit, exp.Limit)
        or not isinstance(limit.expression, exp.Literal)
        or not limit.expression.is_int
        or not order
        or after.args.get("order") != order
        or before.expressions != after.expressions
    ):
        return sql
    clauses = {"expressions", "from_", "where", "order"}
    if not _simple_select(before, clauses | {"with_", "limit"}) or not _simple_select(
        after, clauses | {"with_"}
    ):
        return sql
    where, source = after.args.get("where"), after.args.get("from_")
    if (
        not where
        or where.find(exp.Select, exp.Window, exp.AggFunc)
        or any(
            item.find(exp.Window, exp.AggFunc, exp.Select, exp.Star) for item in after.expressions
        )
        or not source
        or not isinstance(source.this, exp.Table)
        or source.this.db
        or source.this.catalog
        or source.this.alias
    ):
        return sql
    cte = next((c for c in after.ctes if c.alias == source.this.name), None)
    if not cte or cte.alias_column_names or not isinstance(cte.this, exp.Select):
        return sql
    inner = cte.this
    if (
        not _simple_select(inner, clauses | {"limit"})
        or sum(t.name == cte.alias for t in after.find_all(exp.Table)) != 1
        or any(
            not isinstance(item, exp.Column) or item.table or item.is_star
            for item in inner.expressions
        )
        or any(
            inner.args.get(k) != before.args.get(k) for k in ("limit", "order", "from_", "where")
        )
    ):
        return sql
    inner.set("limit", None)
    after.set("limit", limit.copy())
    return after.sql(dialect="trino")
