"""Dollar display for numeric outputs whose source or applicable document specifies USD."""

import re
import unicodedata
from collections.abc import Iterable, Sequence

from sqlglot import exp, parse_one
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, build_scope

from core.documents.evidence import DocumentEvidence, of_tables
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.knowledge.sql import is_number
from core.query.exact_numbers import decimal_rounded
from core.query.kept_units import carried
from core.query.ratios import _guarded
from core.query.sentences import sentences

_USD = re.compile(r"(?:USD|US\s*dollars?|U\.S\.\s*dollars?|미국\s*달러|미화|米ドル)", re.I)
_PLACES = r"(?:to |with |using |rounded to |with exactly )?(?:two|2) decimal (?:places|digits)"
# Read affirmative display instructions. A mention in an example, expense limit,
# conversion, exception or conditional sentence does not set a reporting currency.
_RULE = re.compile(
    rf"(?:(?:please )?(?:display|show|format|report|express|present)\s+)?"
    rf"(?:(?P<subject>[\w -]{{1,90}}?)\s+(?:(?:must|should) be |(?:is|are) )?"
    rf"(?:(?:shown|displayed|reported|expressed|formatted|presented) )?(?:in|as)\s+)?"
    rf"(?:US\s*dollars?|U\.S\.\s*dollars?|USD)[, ]+{_PLACES}[.!]?",
    re.I,
)
_ASIAN_RULES = (
    re.compile(
        r"(?P<subject>금액|매출(?:액)?|[가-힣 ]{2,30})(?:은|는|을|를)\s*"
        r"(?:미국\s*달러|미화|달러\s*[(]USD[)]|USD|미화\s*달러)(?:로|로써|\s*기준(?:이며|으로)?)?"
        r"[, ]*\s*소수(?:점)?\s*(?:둘째|두|2)\s*자리까지\s*"
        r"(?:씁니다|표시합니다|표기합니다|표시|표기)[.]?",
        re.I,
    ),
    re.compile(
        r"(?P<subject>金額|売上(?:高)?)は米ドル(?:\(USD\))?で[、 ]*"
        r"小数(?:点以下)?(?:第?[二2])位まで"
        r"(?:表示|表記)(?:します|する)?[。]?"
    ),
)
_ALL_AMOUNTS = {
    "amount",
    "amounts",
    "monetary amounts",
    "monetary values",
    "currency amounts",
    "currency values",
    "currency",
    "money",
    "금액",
    "金額",
}
_AMOUNT_AGGS = {"", "sum", "avg", "min", "max"}


def _name(value: str) -> str:
    return " ".join(value.strip().casefold().replace("_", " ").split())


def _metric_names(metric: MetricKnowledge) -> set[str]:
    names = [metric.label, metric.name, *metric.synonyms]
    for form in metric.i18n.values():
        names.extend([form.label, *form.synonyms])
    return {_name(n) for n in names if n}


def _rule_target(statement: str, about: str) -> str:
    if re.search(
        r"\b(?:except|unless|instead|not|rather than|convert|EUR|GBP|CAD|KRW|JPY|AUD)\b"
        r"|제외|예외|대신|除く",
        statement,
        re.I,
    ):
        return ""
    parts = unicodedata.normalize("NFKC", statement).split(";")
    for sentence in (part[a:b] for part in parts for a, b in sentences(part)):
        found = next(
            (m for rule in (_RULE, *_ASIAN_RULES) if (m := rule.fullmatch(sentence))), None
        )
        if found:
            target = _name(found["subject"] or about).removeprefix("all ").removeprefix("the ")
            if target:
                return target
    return ""


def currency_evidence(evidence: Iterable[DocumentEvidence]) -> set[str]:
    return {
        subject
        for item in evidence
        if item.kind in {"rule", "metric", "definition"}
        for statement in (item.text, item.quote)
        if (subject := _rule_target(statement, item.about))
    }


def usd_columns(
    snapshot: KnowledgeSnapshot,
    sql: str,
    columns: Sequence[str],
    evidence: Iterable[DocumentEvidence] = (),
) -> set[int]:
    """Inspect the actual projections so counts and ratios beside money keep their own units. The
    values of a column that is kept in another unit than its figures are given in are none of
    them as they are (query/kept_units.py): 5000 cents are no $5,000."""
    amounts: dict[str, set[str]] = {}
    subjects = set()
    for rule in filter(of_tables, snapshot._document_rules):
        if target := _rule_target(rule.get("says", ""), rule.get("about", "")):
            subjects.add(target)
    subjects.update(currency_evidence(evidence))
    for d in snapshot._document_definitions:
        for statement in (d.meaning, *d.quotes):
            if target := _rule_target(statement, d.word):
                subjects.add(target)
    generic = bool(subjects & _ALL_AMOUNTS)
    by_metric: dict[tuple[str, str], set[str]] = {}
    for metric in snapshot.metrics if subjects else ():
        if (
            metric.target_column
            and not metric.divide_by
            and metric.aggregation in _AMOUNT_AGGS
            and _metric_names(metric) & subjects
        ):
            by_metric.setdefault((metric.table, metric.target_column), set()).add(
                metric.aggregation
            )
    in_another = carried(snapshot)
    for table in snapshot.tables:
        for column in table.columns:
            unit = (column.unit or "").strip()
            if (
                not is_number(column.type)
                or (table.id, column.name) in in_another
                or (not subjects and not unit)
                or column.role in {"identifier", "time", "code"}
            ):
                continue
            if unit and not _USD.fullmatch(unit) and _name(unit) not in _ALL_AMOUNTS:
                continue
            named = {
                _name(column.label),
                _name(column.name),
                *(_name(s) for s in column.synonyms),
            } - {""}
            specific = bool(named & (subjects - _ALL_AMOUNTS))
            monetary = _name(unit) in _ALL_AMOUNTS or any(
                re.search(
                    r"^(?:(?:total|unit|gross|net|average|payment|sales) )*"
                    r"(?:price|cost|fee|revenue)$|^(?:payment amount|sales amount|"
                    r"결제 금액|매출액|금액|売上|金額)$",
                    n,
                )
                for n in named
            )
            if "amount" in named and re.search(r"payment|invoice|transaction", table.name, re.I):
                monetary = True
            if _USD.fullmatch(unit) or specific or (generic and monetary):
                allowed = _AMOUNT_AGGS
            else:
                allowed = by_metric.get((table.id, column.name), set())
            if allowed:
                amounts[f"{table.database}.{table.name}.{column.name}".casefold()] = allowed
    if not amounts or not sql.strip():
        return set()
    databases: dict[str, dict[str, dict[str, str]]] = {}
    for table in snapshot.tables:
        databases.setdefault(table.database.lower(), {})[table.name.lower()] = {
            c.name.lower(): "VARCHAR" for c in table.columns
        }
    try:
        root = build_scope(
            qualify(
                parse_one(sql, dialect="trino"),
                dialect="trino",
                schema=dict(databases),
                quote_identifiers=False,
                identify=False,
            )
        )
    except SqlglotError, ValueError, KeyError:
        return set()
    if (
        root is None
        or not isinstance(root.expression, exp.Select)
        or len(root.expression.selects) != len(columns)
    ):
        return set()
    return {i for i, p in enumerate(root.expression.selects) if _is_amount(p, root, amounts)}


def _is_amount(
    node: exp.Expr, scope: Scope, sources: dict[str, set[str]], agg: str = "", depth: int = 0
) -> bool:
    """Follow only operations that preserve the monetary unit through selects and CTEs."""
    if depth > 32:
        return False

    def preserves(child: exp.Expr, aggregation: str = agg) -> bool:
        return _is_amount(child, scope, sources, aggregation, depth + 1)

    if isinstance(node, (exp.Alias, exp.Paren, exp.Round, exp.Window)):
        return preserves(node.this)
    if isinstance(node, (exp.Cast, exp.TryCast)):
        return node.to.this in exp.DataType.NUMERIC_TYPES and preserves(node.this)
    if isinstance(node, exp.Coalesce):
        return preserves(node.this) and all(
            isinstance(v, exp.Null)
            or (isinstance(v, exp.Literal) and not v.is_string and v.this == "0")
            or preserves(v)
            for v in node.expressions
        )
    if isinstance(node, exp.Case):
        inner: exp.Expr | None = _guarded(node)
        if inner is None:
            inner = decimal_rounded(node)
        return inner is not None and preserves(inner)
    if isinstance(node, (exp.Sum, exp.Avg, exp.Min, exp.Max)):
        return not agg and preserves(node.this, node.key)
    if not isinstance(node, exp.Column):
        return False
    source = scope.sources.get(node.table)
    if isinstance(source, exp.Table):
        physical = f"{source.db}.{source.name}.{node.name}".casefold()
        return physical in sources and agg in sources[physical]
    if isinstance(source, Scope) and isinstance(source.expression, exp.Select):
        projected = [
            p
            for p in source.expression.selects
            if p.alias_or_name.casefold() == node.name.casefold()
        ]
        return len(projected) == 1 and _is_amount(projected[0], source, sources, agg, depth + 1)
    return False


def with_usd(readings: Sequence[str], width: int, dollars: set[int]) -> list[str]:
    """Add a reading at its SQL projection without overriding a fractional reading."""
    prior = readings if len(readings) == width else [""] * width
    return [
        "usd" if i in dollars and r not in ("percent", "percentage_points") else r
        for i, r in enumerate(prior)
    ]
