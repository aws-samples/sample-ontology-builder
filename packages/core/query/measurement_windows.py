"""A duration in a person's words can be part of a measured column's name.

Only mask the digits in an exact, unambiguous catalog label of a physical numeric
field the authored calculation reads. Its own metadata must independently say that
this quantity is measured over that window. Other occurrences remain requirements.
"""

import re
from collections import defaultdict
from typing import Any

from core.knowledge.concept_inference import numeric_columns
from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import Condition, ConditionTree, InnerQuery, QuerySpec, condition_columns

_UNITS = {
    "h": r"(?:hours?|hrs?|h)",
    "d": r"(?:days?|d)",
    "min": r"(?:minutes?|mins?)",
    "wk": r"(?:weeks?|wks?)",
}
_DURATION = re.compile(
    r"(?<![\w.])(?P<n>[1-9]\d{0,5})(?:\s*[-\u2010\u2011\u2013]\s*|\s*)"
    + "(?:"
    + "|".join(f"(?P<{u}>{pattern})" for u, pattern in _UNITS.items())
    + r")(?!\w)",
    re.I,
)
_OPERATOR = re.compile(
    r"(?:[<>=]|\b(?:last|past|previous|preceding|within|during|over|under|at least|at most|"
    r"more than|less than|greater than|older than|newer than))\s*$",
    re.I,
)


def _key(match: re.Match[str]) -> tuple[str, str]:
    return match["n"], next(u for u in _UNITS if match[u])


def _duration_pattern(n: str, unit: str) -> str:
    return rf"(?<![\w.]){n}(?:\s*[-\u2010\u2011\u2013]\s*|\s*){_UNITS[unit]}(?!\w)"


def _spelling(words: str) -> str:
    return r"\s+".join(re.escape(w) for w in words.split())


_BOUND_WORDS = {
    "<": ("<", "below", "under", "less than"),
    "<=": ("<=", "at most", "no more than"),
    ">": (">", "above", "over", "greater than", "more than"),
    ">=": (">=", "at least", "no less than"),
}
_SIGNS = {word: sign for sign, words in _BOUND_WORDS.items() for word in words}
_BOUND_AFTER = re.compile(
    r"\s+(?:is\s+)?("
    + "|".join(re.escape(word) for word in sorted(_SIGNS, key=len, reverse=True))
    + r")\s*([+-]?\d+(?:\.\d+)?)(?![\w%/]|[.,]\d)",
    re.I,
)


def _positive_bounds(filters: list[Condition | ConditionTree]) -> set[tuple[str, str, str, str]]:
    bounds: set[tuple[str, str, str, str]] = set()
    for item in filters:
        if isinstance(item, Condition):
            if item.op in _BOUND_WORDS and isinstance(item.value, str):
                bounds.add((item.table, item.column, item.op, item.value))
        else:
            # A column under none_of applies the opposite comparison.
            bounds.update(_positive_bounds(item.all_of or item.any_of))
    return bounds


def _confirmed(n: str, unit: str, tail: str, description: str) -> bool:
    """An affirmative description of the named measure and its window, with no contrary window."""
    windows = list(_DURATION.finditer(description))
    if not windows or any(_key(m) != (n, unit) for m in windows):
        return False
    if re.search(
        r"\b(?:not|never|unless|if|when|example|threshold|rather than|instead)\b", description, re.I
    ):
        return False
    name = _spelling(tail)
    duration = _duration_pattern(n, unit)
    names = [name]
    parts = tail.split()
    if len(parts) == 2:
        # "24-hour variation in temperature" and "24-hour temperature variation".
        names.append(re.escape(parts[1]) + r"\s+(?:in|of)\s+" + re.escape(parts[0]))
    titled = "|".join(names)
    return bool(
        re.search(
            rf"(?<!\w)(?:{name}\s+(?:over|during)\s+(?:a\s+)?{duration}"
            rf"|{duration}\s+(?:{titled}))(?!\w)",
            description,
            re.I,
        )
    )


def held_windows(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, words: str
) -> tuple[str, set[float]]:
    """Text left for numeric validation and the numbers that occurred with a duration."""
    uses = list(_DURATION.finditer(words))
    if not uses or re.search(
        r"\b(?:not|never|exclude|excluding|ignore|instead|rather than|without|don't)\b",
        words,
        re.I,
    ):
        return words, set()
    sizes = {_key(m) for m in uses}
    read: set[tuple[str, str]] = set()
    metrics = {metric.id: metric for metric in snapshot.metrics}
    queries: list[QuerySpec | InnerQuery] = [spec]
    if spec.over is not None:
        queries.append(spec.over)
    for query in queries:
        for condition in query.filters:
            read.update(condition_columns(condition))
        for dim in query.dimensions:
            if dim.column and not dim.rows_in and not dim.labels:
                read.add((dim.table, dim.column))
        for measure in query.measures:
            if measure.metric:
                metric = metrics.get(measure.metric)
                if (
                    metric is not None
                    and metric.status == "valid"
                    and not metric.unverified
                    and metric.aggregation in {"sum", "avg", "min", "max"}
                    and metric.target_column
                    and not metric.filters
                    and not metric.divide_by
                    and not measure.model_dump(
                        exclude_defaults=True, exclude={"metric", "label", "decimals", "given_in"}
                    )
                ):
                    read.add((metric.table, metric.target_column))
                continue
            if measure.derive or measure.labels or not measure.aggregation:
                continue
            if measure.expression:
                read.update(measure.expression.columns())
            elif measure.table and measure.column and not measure.between and not measure.gap:
                read.add((measure.table, measure.column))
            for condition in measure.filters:
                read.update(condition_columns(condition))
    numbers = numeric_columns(snapshot)
    candidates: dict[tuple[str, str, str], set[tuple[str, str]]] = defaultdict(set)
    measured = set()
    for table in snapshot.tables:
        for col in table.columns:
            for label in {col.label, *col.synonyms}:
                text = label.strip().casefold()
                m = _DURATION.match(text)
                if not m or _key(m) not in sizes:
                    continue
                tail = text[m.end() :].strip()
                if not tail or not all(w.isalpha() for w in tail.split()):
                    continue
                n, u = _key(m)
                key = n, u, tail
                physical = (table.id, col.name)
                candidates[key].add(physical)
                if physical not in read or physical not in numbers or "." in col.name:
                    continue
                # A file or document description is authoritative about its window only
                # when it describes the same named quantity and duration together.
                if _confirmed(n, u, tail, col.source_description or col.description):
                    measured.add((key, physical))
    bounds = _positive_bounds(spec.filters) if measured else set()
    result = []
    masked = set()
    last = 0
    for m in uses:
        n, u = _key(m)
        matches = set()
        before, after = words[: m.start()], words[m.end() :]
        for key, physical in measured:
            if key[:2] != (n, u) or candidates[key] != {physical}:
                continue
            name = _spelling(key[2])
            if re.match(r"\s+" + name + r"(?!\w)", after, re.I) and not _OPERATOR.search(before):
                matches.add(physical)
            # “Variation over 24 hours is above 3” describes the stored observation
            # only if that same field is actually compared to 3. A rolling row
            # period (“last 24 hours”) or a limit/threshold on another field cannot pay it.
            elif re.search(r"(?<!\w)" + name + r"\s+over\s+$", before, re.I):
                bound = _BOUND_AFTER.match(after)
                if bound and (*physical, _SIGNS[bound[1].casefold()], bound[2]) in bounds:
                    matches.add(physical)
        result.append(words[last : m.start("n")])
        # Unmatched "24h" must still expose the number, as "24 hours" does.
        if len(matches) == 1:
            result.append(" ")
            masked.add(float(n))
        else:
            result.append(n + " ")
        last = m.end("n")
    if not masked:
        return words, set()
    result.append(words[last:])
    return "".join(result), masked


def numerical_operand(obj: Any, number: float, words: str, spec: QuerySpec) -> bool:
    """Require a separate executable literal when the person's number occurs again."""
    n = rf"{number:g}(?!\w|\.\d)"
    operators = {
        op
        for op, terms in _BOUND_WORDS.items()
        if any(re.search(rf"(?<![\w<>=]){re.escape(term)}\s*{n}", words, re.I) for term in terms)
    }
    # A distinct rolling row period cannot borrow the length of a measured column,
    # a row limit, or a coefficient. The signed data model expresses day/week periods.
    for m in _DURATION.finditer(words):
        amount, unit = _key(m)
        if float(amount) != number or not re.search(
            r"\b(?:past|last|preceding|previous)\s*$", words[: m.start()], re.I
        ):
            continue
        days = number * {"d": 1, "wk": 7}.get(unit, 0)
        period = spec.period_relative
        if not days or not period or period.relative != "last_n_days" or period.n != days:
            return False

    predicates = set()
    found = False

    def walk(v: Any, key: str = "") -> None:
        nonlocal found
        if isinstance(v, dict):
            value = v.get("value")
            if (
                isinstance(value, (str, int, float))
                and re.fullmatch(r"[+-]?\d+(?:\.\d+)?", str(value))
                and float(value) == number
                and ("column" in v or "expression" in v)
            ):
                predicates.add(v.get("op"))
            for k, x in v.items():
                if k not in {
                    "label",
                    "reason",
                    "said",
                    "assumed_terms",
                    "stated",
                    "restricting",
                    "scopes",
                    "outputs",
                    "rules_unheld",
                    "used_terms",
                    "excluded_terms",
                    "asked_as",
                    "clarify",
                    "definition",
                    "held",
                    "narrowed",
                    "refers",
                    "lacks",
                    "parts",
                    "defaulted",
                    "counted_once",
                    "basis",
                    "quote",
                    "length",
                }:
                    walk(x, k)
        elif isinstance(v, list):
            for x in v:
                walk(x, key)
        elif type(v) in (int, float) or (
            key in {"value", "values", "number", "numbers"}
            and isinstance(v, str)
            and re.fullmatch(r"[+-]?\d+(?:\.\d+)?", v)
        ):
            found |= abs(float(v)) == number

    walk(obj)
    return found and operators <= predicates
