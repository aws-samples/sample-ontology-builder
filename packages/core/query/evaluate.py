"""Execution accuracy: does the answer's result equal the gold query's result?

Results are compared as multisets of rows. Column order and names do not matter,
and the answer may carry extra columns (code names beside codes): each gold column
must map to a distinct answer column so that the rows match. Numbers compare to six
significant digits; dates compare as dates whatever their text form.
"""

import hashlib
import json
import math
import re
from collections import Counter
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from itertools import product

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from core.analysis.athena import QueryResult
from core.query.exact_numbers import at_double_digits, double_digits
from core.sqltree import UNREAD

# Hyphenated only: an 8-digit number is more often an amount than a date.
_DAY = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:[ T]00:00:00(?:\.0+)?)?")
_MONTH = re.compile(r"(\d{4})-(\d{2})")
# A number's range as the compiler labels it (compiler/single.bins, plan/single.bin_labels):
# '< 10', '10~20', '≥ 100'.
_BELOW = re.compile(r"<\s*(\S+)")
_SPAN = re.compile(r"(\S+?)\s*~\s*(\S+)")
_FROM = re.compile(r"(?:≥|>=)\s*(\S+)")


def normalize(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    if match := _DAY.fullmatch(text):
        return "-".join(match.groups())
    if match := _MONTH.fullmatch(text):
        return f"{match[1]}-{match[2]}-01"
    try:
        number = float(text)
    except ValueError:
        return text
    return f"{number:.6g}"


def same_result(gold: QueryResult, answer: QueryResult) -> bool:
    gold_rows = [[normalize(v) for v in row] for row in gold.rows]
    answer_rows = [[normalize(v) for v in row] for row in answer.rows]
    if len(gold_rows) != len(answer_rows):
        return False
    if not gold_rows:
        return True
    width = len(gold_rows[0])
    gold_columns = [sorted(map(str, col)) for col in zip(*gold_rows, strict=True)]
    answer_columns = [sorted(map(str, col)) for col in zip(*answer_rows, strict=True)]
    options = [
        [j for j, other in enumerate(answer_columns) if other == column] for column in gold_columns
    ]
    expected = Counter(tuple(row) for row in gold_rows)
    for mapping in product(*options):
        if len(set(mapping)) != width:
            continue
        if Counter(tuple(row[j] for j in mapping) for row in answer_rows) == expected:
            return True
    return False


def result_digest(rows: list[list[str | None]]) -> str:
    """A result's rows as a multiset of normalized values, hashed: two results of one
    query with one digest hold the same rows (what same_result compares, with the
    columns as they are)."""
    canonical = sorted(json.dumps([normalize(v) for v in row], ensure_ascii=False) for row in rows)
    return hashlib.sha256("\n".join(canonical).encode()).hexdigest()[:16]


class NotReadOnly(ValueError):
    pass


def read_only_tables(sql: str) -> set[str]:
    """Tables a gold query reads (database.table); refuses anything but one SELECT."""
    try:
        statements = sqlglot.parse(sql, dialect="trino")
    except UNREAD as error:
        raise NotReadOnly(f"unparsable: {error}") from error
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise NotReadOnly("a gold query must be exactly one SELECT")
    [statement] = statements
    # A CTE reference is unqualified. A qualified d.daily remains physical even
    # when a CTE in this or another scope is also called daily.
    return {f"{t.db}.{t.name}" for t in statement.find_all(exp.Table) if t.db}


# ---------------------------------------------------------------------------------------
# The comparison by type (finding 5): what same_result becomes once each call site moves.
# same_result and result_digest stay as they are: stored pins and reports are digests of
# them, and a digest that changed its meaning would read every pin as another result.

# A DOUBLE's tolerance: only the order of a floating sum differs between engines.
FLOAT_RELATIVE = 1e-9
FLOAT_ABSOLUTE = 1e-9
_INT = ("tinyint", "smallint", "integer", "int", "bigint")
_FLOAT = ("double", "real", "float")
_DECIMAL = re.compile(r"decimal\((\d+),\s*(\d+)\)")
_TIMESTAMP = re.compile(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(?:\.(\d+))?")


@dataclass(frozen=True)
class Kind:
    """How a column's values compare: int exactly, decimal at its scale, float within the
    tolerance, date as a day, timestamp as an instant, text exactly; day_or_month (a DATE
    against text) as the day, a month read as its first day; day_or_instant (a DATE against
    a TIMESTAMP) as the day when the time is midnight, else as the instant; range (a
    number's bucket against the label of its range, cut at `edges`) as the range. `inferred`:
    from the values, the engine did not say."""

    name: str
    scale: int | None = None
    inferred: bool = False
    edges: tuple[Decimal, ...] = ()


def kind_of(engine_type: str) -> Kind | None:
    """The engine's type as a kind; None: not told."""
    text = engine_type.strip().lower()
    if not text:
        return None
    if text.startswith(_INT):
        return Kind("int")
    if match := _DECIMAL.fullmatch(text):
        return Kind("decimal", int(match[2]))
    if text.startswith(_FLOAT) or text == "decimal":
        return Kind("float")
    if text == "date":
        return Kind("date")
    if text.startswith("timestamp"):
        return Kind("timestamp")
    if text.startswith("boolean"):
        return Kind("text")
    return Kind("text")


def infer_kind(values: list[str | None]) -> Kind:
    """A column's kind from its values alone: every one an integer, a number, an ISO day,
    or else text."""
    present = [v.strip() for v in values if v is not None]
    if not present:
        return Kind("text", inferred=True)
    if all(re.fullmatch(r"-?\d+", v) for v in present):
        return Kind("int", inferred=True)
    if all(_number(v) is not None for v in present):
        return Kind("float", inferred=True)
    if all(_DAY.fullmatch(v) for v in present):
        return Kind("date", inferred=True)
    return Kind("text", inferred=True)


def _number(text: str) -> Decimal | None:
    try:
        found = Decimal(text)
    except InvalidOperation:
        return None
    return found if found.is_finite() else None


def range_edges(values: list[str | None]) -> tuple[Decimal, ...] | None:
    """The edges a column of range labels ('< 10', '10~20', '≥ 100') is cut at, in order;
    None when a value is not such a label, or the labels are not the ranges of one set of
    edges (a span over an edge, '< a' above the lowest, '≥ b' below the highest)."""
    present = [v.strip() for v in values if v is not None]
    if not present:
        return None
    below, above, spans = set(), set(), []
    for text in present:
        if match := _BELOW.fullmatch(text):
            below.add(_number(match[1]))
        elif match := _FROM.fullmatch(text):
            above.add(_number(match[1]))
        elif match := _SPAN.fullmatch(text):
            spans.append((_number(match[1]), _number(match[2])))
        else:
            return None
    found = {*below, *above, *(e for span in spans for e in span)}
    if None in found:
        return None
    edges = tuple(sorted(e for e in found if e is not None))
    at = {e: i for i, e in enumerate(edges)}
    if any(at[b] != at[a] + 1 for a, b in spans if a is not None and b is not None):
        return None
    if below - {edges[0]} or above - {edges[-1]}:
        return None
    return edges


def _range_key(edges: tuple[Decimal, ...], text: str) -> object:
    """Which of the ranges cut at `edges` a value is: a label by its range, a number by the
    range it starts (a bucket's start, as FLOOR(x / w) * w writes it), or below the lowest
    edge. A number inside a range, not its start, is no range."""
    at = {e: i for i, e in enumerate(edges)}
    if match := _BELOW.fullmatch(text):
        return ("range", 0) if _number(match[1]) == edges[0] else ("text", text)
    if match := _FROM.fullmatch(text):
        return ("range", len(edges)) if _number(match[1]) == edges[-1] else ("text", text)
    if match := _SPAN.fullmatch(text):
        start = _number(match[1])
        return ("range", at[start] + 1) if start in at else ("text", text)
    number = _number(text)
    if number is None:
        return ("text", text)
    if number < edges[0]:
        return ("range", 0)
    return ("range", at[number] + 1) if number in at else ("text", text)


def _key(kind: Kind, value: str | None) -> object:
    """A value as it compares exactly (floats compare by `_close`, not by key)."""
    if value is None:
        return None
    text = value.strip()
    if kind.name == "range":
        return _range_key(kind.edges, text)
    if kind.name in ("int", "decimal"):
        number = _number(text)
        if number is None:
            return ("text", text)
        if kind.name == "decimal" and kind.scale is not None:
            return number.quantize(Decimal(1).scaleb(-kind.scale))
        return number.normalize()
    if kind.name == "date":
        match = _DAY.fullmatch(text)
        return "-".join(match.groups()) if match else ("text", text)
    if kind.name == "day_or_month":
        if match := _DAY.fullmatch(text):
            return "-".join(match.groups())
        if match := _MONTH.fullmatch(text):
            return f"{match[1]}-{match[2]}-01"
        # A time after midnight is the instant, which no day or month written as text is.
        return _key(Kind("timestamp"), text) if _TIMESTAMP.fullmatch(text) else ("text", text)
    if kind.name == "day_or_instant":
        if match := _DAY.fullmatch(text):
            return "-".join(match.groups())
        kind = Kind("timestamp")
    if kind.name == "timestamp":
        match = _TIMESTAMP.fullmatch(text)
        if not match:
            return ("text", text)
        fraction = (match[3] or "").rstrip("0")
        return f"{match[1]} {match[2]}{'.' + fraction if fraction else ''}"
    return text


def _close(a: str | None, b: str | None) -> bool:
    if a is None or b is None:
        return a is b
    x, y = _number(a.strip()), _number(b.strip())
    if x is None or y is None:
        return a.strip() == b.strip()
    return math.isclose(float(x), float(y), rel_tol=FLOAT_RELATIVE, abs_tol=FLOAT_ABSOLUTE)


def _same(kind: Kind, a: str | None, b: str | None) -> bool:
    if kind.name == "float":
        return _close(a, b)
    return _key(kind, a) == _key(kind, b)


def _ranged(
    gold: Kind, gold_values: list[str | None], answer: Kind, answer_values: list[str | None]
) -> Kind | None:
    """A column of numbers against one of range labels, either way round: a gold that
    buckets a number by its start (FLOOR(level / 10) * 10) and an answer that labels the
    same buckets ('10~20'), compared by range. None: not so."""
    numbers = {"int", "decimal", "float"}
    for number, label, labels in ((gold, answer, answer_values), (answer, gold, gold_values)):
        if number.name in numbers and label.name == "text" and (edges := range_edges(labels)):
            return Kind("range", inferred=gold.inferred or answer.inferred, edges=edges)
    return None


def _compatible(gold: Kind, answer: Kind) -> Kind | None:
    """The kind a gold column and an answer column compare by: the gold's, with a
    float's tolerance as the floor when either is a float (a DOUBLE against a DECIMAL);
    None when they cannot hold the same values (a number and a day)."""
    numbers = {"int", "decimal", "float"}
    if gold.name in numbers and answer.name in numbers:
        if "float" in (gold.name, answer.name):
            return Kind("float", inferred=gold.inferred or answer.inferred)
        return gold
    if {gold.name, answer.name} == {"date", "timestamp"}:
        # A DATE beside a TIMESTAMP: a day is that day at midnight (a month keyed by
        # DATE_TRUNC over a timestamp against the same over a date).
        return Kind("day_or_instant", inferred=gold.inferred or answer.inferred)
    if {gold.name, answer.name} in ({"date", "text"}, {"timestamp", "text"}):
        # A DATE or a TIMESTAMP beside text: a day written as text is that day (a
        # timestamp at its midnight), a month (2026-07) the first day of it, which a
        # monthly bucket is keyed by.
        return Kind("day_or_month", inferred=gold.inferred or answer.inferred)
    if {gold.name, answer.name} <= {"date", "timestamp", "text"}:
        return gold if gold.name == answer.name else Kind("text", inferred=True)
    return None


@dataclass(frozen=True)
class Verdict:
    """Whether an answer's rows are the gold's, and how that was decided: the answer
    column each gold column was read as, whether order was compared, which kinds were
    inferred or mixed, and the first thing that differed."""

    match: bool
    reason: str = ""
    mapping: tuple[int, ...] = ()
    ordered: bool = False
    inferred: tuple[int, ...] = ()
    mixed: tuple[str, ...] = ()


def _kinds(result: QueryResult) -> list[Kind]:
    width = len(result.columns) or (len(result.rows[0]) if result.rows else 0)
    told = [kind_of(t) for t in result.types] if len(result.types) == width else [None] * width
    return [
        k if k is not None else infer_kind([row[i] for row in result.rows])
        for i, k in enumerate(told)
    ]


def _rows_match(gold: list[tuple], answer: list[tuple], kinds: list[Kind]) -> bool:
    """Multisets of rows equal under each column's kind: rows bucketed by their exact
    columns, floats matched within their bucket."""
    exact = [i for i, k in enumerate(kinds) if k.name != "float"]

    def bucket(row: tuple) -> tuple:
        return tuple(_key(kinds[i], row[i]) for i in exact)

    buckets: dict[tuple, list[tuple]] = {}
    for row in answer:
        buckets.setdefault(bucket(row), []).append(row)
    for row in gold:
        found = buckets.get(bucket(row), [])
        at = next(
            (
                j
                for j, other in enumerate(found)
                if all(_same(kinds[i], row[i], other[i]) for i in range(len(row)))
            ),
            None,
        )
        if at is None:
            return False
        found.pop(at)
    return True


def _contains(pool: list[tuple], rows: list[tuple], kinds: list[Kind]) -> bool:
    """Every row of `rows` one of `pool`'s, each used once."""
    left = list(pool)
    for row in rows:
        at = next(
            (
                j
                for j, other in enumerate(left)
                if all(_same(kinds[i], row[i], other[i]) for i in range(len(row)))
            ),
            None,
        )
        if at is None:
            return False
        left.pop(at)
    return True


def _one_to_one(rows: list[list[str | None]], code: int, name: int) -> bool:
    """Whether a name column names one code and a code one name, in these rows."""
    pairs = {(row[code], row[name]) for row in rows}
    return len(pairs) == len({c for c, _ in pairs}) == len({n for _, n in pairs})


def _project(result: QueryResult, keep: list[int], width: int) -> QueryResult:
    """`result`'s columns `keep`, and every column past the gold's `width` (a tie query's
    rank and places before)."""
    columns = [*keep, *range(width, len(result.rows[0]) if result.rows else width)]
    return QueryResult(
        [result.columns[i] for i in keep if i < len(result.columns)],
        [[row[i] for i in columns] for row in result.rows],
        result.scanned_bytes,
        types=tuple(result.types[i] for i in keep) if len(result.types) == width else (),
    )


def fixed_days(gold_sql: str) -> frozenset[str]:
    """The days the gold's own conditions fix a column to, one day each (`= '2026-07-28'`,
    `= DATE '2026-07-28'`, a BETWEEN of one day): a one-day question's day, as the gold
    reads it. Empty for a range, or for a gold that does not parse."""
    try:
        tree = sqlglot.parse_one(gold_sql, dialect="trino")
    except SqlglotError:
        return frozenset()

    def day(node: exp.Expression) -> str | None:
        if isinstance(node, exp.Cast):
            node = node.this
        if isinstance(node, exp.Literal) and node.is_string:
            found = _DAY.fullmatch(node.name)
            return "-".join(found.groups()) if found else None
        return None

    days: set[str] = set()
    for condition in tree.find_all(exp.EQ, exp.Between):
        if isinstance(condition, exp.Between):
            low, high = day(condition.args["low"]), day(condition.args["high"])
            if low is not None and low == high:
                days.add(low)
            continue
        one, two = condition.this, condition.expression
        for column, value in ((one, two), (two, one)):
            if isinstance(column, exp.Column) and (found := day(value)) is not None:
                days.add(found)
    return frozenset(days)


def _one_day(values: list[str | None]) -> str | None:
    """The one day every value is (none NULL), else None."""
    found = set()
    for value in values:
        day = _DAY.fullmatch(value) if value is not None else None
        if day is None:
            return None
        found.add("-".join(day.groups()))
    return found.pop() if len(found) == 1 else None


def compare_results(
    gold: QueryResult,
    answer: QueryResult,
    *,
    ordered: bool = False,
    ties: QueryResult | None = None,
    alternatives: list[list[int]] | None = None,
    days: frozenset[str] = frozenset(),
) -> Verdict:
    """`alternatives`: groups of the gold's columns that key one entity, its code first
    and then its names. The answer holds one of each group: the code, or a name that is
    one to one with the code in the gold's rows (a name two codes share would merge
    them). Without them every gold column is wanted.

    `days`: the days the gold's conditions fix (fixed_days). A gold column that is one of
    them on every row is the question's own day: the answer may leave it out, unless it
    states another day in a column of one day of its own."""
    verdict = _keyed(gold, answer, ordered=ordered, ties=ties, alternatives=alternatives)
    if verdict.match or not days or not gold.rows:
        return verdict
    width = len(gold.rows[0])
    fixed = {g: d for g in range(width) if (d := _one_day([r[g] for r in gold.rows])) in days}
    if not fixed or len(fixed) == width:
        return verdict
    stated = {
        d
        for a in range(len(answer.rows[0]) if answer.rows else 0)
        if (d := _one_day([r[a] for r in answer.rows])) is not None
    }
    if stated - set(fixed.values()):
        return verdict
    keep = [g for g in range(width) if g not in fixed]
    at = {g: i for i, g in enumerate(keep)}
    kept = [[at[g] for g in group if g in at] for group in alternatives or []]
    without = _keyed(
        _project(gold, keep, width),
        answer,
        ordered=ordered,
        ties=_project(ties, keep, width) if ties is not None else None,
        alternatives=[group for group in kept if len(group) > 1] or None,
    )
    if not without.match:
        return verdict
    said = ", ".join(sorted(set(fixed.values())))
    return replace(without, reason=f"without the gold's column of the question's day {said}")


def _keyed(
    gold: QueryResult,
    answer: QueryResult,
    *,
    ordered: bool,
    ties: QueryResult | None,
    alternatives: list[list[int]] | None,
) -> Verdict:
    if alternatives:
        width = len(gold.rows[0]) if gold.rows else len(gold.types)
        grouped = {i for group in alternatives for i in group}
        choices = [
            [group[0], *(n for n in group[1:] if _one_to_one(gold.rows, group[0], n))]
            for group in alternatives
        ]
        verdict = Verdict(False, "no key of the gold's is held")
        for picked in product(*choices):
            keep = sorted({*(i for i in range(width) if i not in grouped), *picked})
            verdict = _compare(
                _project(gold, keep, width),
                answer,
                ordered=ordered,
                ties=_project(ties, keep, width) if ties is not None else None,
            )
            if verdict.match:
                return verdict
        return verdict
    return _compare(gold, answer, ordered=ordered, ties=ties)


def _compare(
    gold: QueryResult,
    answer: QueryResult,
    *,
    ordered: bool = False,
    ties: QueryResult | None = None,
) -> Verdict:
    """The answer against the gold, each column by its kind (the engine's type, else its
    values'). Rows are a multiset unless `ordered` (a gold ending in ORDER BY and LIMIT):
    then they are a list, and with `ties` (the gold's rows ranked, its last column the
    rank, from tie_query) a top N whose last places tie passes with any of the tied rows,
    in ranked order. The answer may hold extra columns; each gold column is read as a
    distinct answer column of a kind that can hold its values."""
    if len(gold.rows) != len(answer.rows):
        return Verdict(False, f"rows: gold {len(gold.rows)}, answer {len(answer.rows)}")
    gold_kinds, answer_kinds = _kinds(gold), _kinds(answer)
    width = len(gold_kinds)
    if not gold.rows:
        return Verdict(True, ordered=ordered)
    # A top N with ties is read against every row tied with it: which of the tied rows
    # the answer holds is its own; each of its columns holds some of theirs.
    within = ordered and ties is not None
    source = [row[:width] for row in ties.rows] if within and ties is not None else gold.rows
    options: list[list[tuple[int, Kind]]] = []
    for g, gk in enumerate(gold_kinds):
        column = [row[g] for row in source]
        found = []
        for a, ak in enumerate(answer_kinds):
            other = [row[a] for row in answer.rows]
            kind = _compatible(gk, ak) or _ranged(gk, column, ak, other)
            if kind is None:
                continue
            held = (
                _contains([(v,) for v in column], [(v,) for v in other], [kind])
                if within
                else _rows_match([(v,) for v in column], [(v,) for v in other], [kind])
            )
            if held:
                found.append((a, kind))
        if not found:
            said = gold.columns[g] if g < len(gold.columns) else "?"
            return Verdict(
                False, f"gold column {g + 1} ({said}): no answer column holds its values"
            )
        options.append(found)
    for choice in product(*options):
        mapping = tuple(a for a, _ in choice)
        if len(set(mapping)) != width:
            continue
        kinds = [k for _, k in choice]
        picked = [tuple(row[a] for a in mapping) for row in answer.rows]
        wanted = [tuple(row) for row in gold.rows]
        inferred = tuple(g for g, k in enumerate(kinds) if k.inferred)
        mixed = tuple(
            f"{gold_kinds[g].name}~{'range' if kinds[g].name == 'range' else answer_kinds[a].name}"
            for g, a in enumerate(mapping)
            if gold_kinds[g].name != answer_kinds[a].name
        )
        if not ordered:
            if _rows_match(wanted, picked, kinds):
                return Verdict(True, mapping=mapping, inferred=inferred, mixed=mixed)
            continue
        if ties is not None and _in_rank_order(picked, ties, kinds, len(wanted)):
            return Verdict(True, mapping=mapping, ordered=True, inferred=inferred, mixed=mixed)
        if ties is None and all(
            all(_same(kinds[i], w[i], p[i]) for i in range(width))
            for w, p in zip(wanted, picked, strict=True)
        ):
            return Verdict(True, mapping=mapping, ordered=True, inferred=inferred, mixed=mixed)
    return Verdict(
        False, "no reading of the answer's columns holds the gold's rows", ordered=ordered
    )


def _in_rank_order(picked: list[tuple], ties: QueryResult, kinds: list[Kind], top: int) -> bool:
    """The answer's `top` places against the gold's rows ranked (tie_query: each row, its
    rank, the places before the window): each answer row one of the ranked rows, in rank
    order, and every rank whose rows all fall inside the window there whole. A rank tied
    across the window's first or last place may be any of its rows."""
    width = len(kinds)
    ranked = [
        (tuple(row[:width]), int(row[width]), int(row[width + 1]))
        for row in ties.rows
        if row[width] is not None
    ]
    before = ranked[0][2] if ranked else 0
    ranks: list[int] = []
    pool = [(row, rank) for row, rank, _ in ranked]
    for row in picked:
        at = next(
            (
                j
                for j, (other, _) in enumerate(pool)
                if all(_same(kinds[i], row[i], other[i]) for i in range(width))
            ),
            None,
        )
        if at is None:
            return False
        ranks.append(pool.pop(at)[1])
    counts = Counter(rank for _, rank, _ in ranked)
    # A rank's rows hold places rank .. rank + count - 1 (1-based); the window holds
    # places before + 1 .. before + top.
    whole = [
        rank for rank, count in counts.items() if rank > before and rank + count - 1 <= before + top
    ]
    taken = Counter(ranks)
    return (
        len(picked) == top
        and ranks == sorted(ranks)
        and all(taken[rank] == counts[rank] for rank in whole)
    )


RANK = "knoria_rank"
PLACE = "knoria_place"
BEFORE = "knoria_before"


def tie_query(gold_sql: str) -> str | None:
    """The gold's rows ranked by its ORDER BY, the ranks its window of places holds (its
    OFFSET's places on to its LIMIT's, every row tied at the first or the last place with
    them), each with its rank and the places before the window: what a top N, or places
    after an offset, with ties is compared to. None when the gold is not one, or its order
    cannot be read over its own columns."""
    tree = sqlglot.parse_one(gold_sql, dialect="trino")
    if not isinstance(tree, exp.Select):
        return None
    order, limit, offset = tree.args.get("order"), tree.args.get("limit"), tree.args.get("offset")
    if order is None or limit is None:
        return None
    try:
        top = int(limit.expression.name)
        before = int(offset.expression.name) if offset is not None else 0
    except AttributeError, ValueError:
        return None
    inner = tree.copy()
    for part in ("order", "limit", "offset"):
        inner.set(part, None)
    names = []
    for i, projection in enumerate(inner.expressions):
        names.append((projection.alias_or_name, projection.unalias()))
        inner.expressions[i] = exp.alias_(projection.unalias(), f"c{i}", quoted=True)
    keys = []
    for ordered in order.expressions:
        key = at_double_digits(ordered.this) or ordered.this
        at = None
        if isinstance(key, exp.Literal) and key.is_int:
            at = int(key.name) - 1
        else:
            for i, (alias, expression) in enumerate(names):
                if (
                    isinstance(key, exp.Column) and not key.table and key.name == alias
                ) or key == expression:
                    at = i
                    break
        if at is None or not 0 <= at < len(names):
            return None
        by: exp.Expr = exp.column(f"c{at}", quoted=True)
        by = by if key is ordered.this else double_digits(by)
        keys.append(exp.Ordered(this=by, desc=ordered.args.get("desc")))
    columns = [exp.column(f"c{i}", quoted=True) for i in range(len(names))]

    def window(name: str) -> exp.Expression:
        return exp.Window(this=exp.Anonymous(this=name), order=exp.Order(expressions=keys))

    ranked = exp.select(
        *columns,
        exp.alias_(window("rank"), RANK, quoted=True),
        exp.alias_(window("row_number"), PLACE, quoted=True),
    ).from_(inner.subquery("g"))
    rank, place = exp.column(RANK, quoted=True), exp.column(PLACE, quoted=True)

    def bound(func: str, condition: exp.Expression) -> exp.Expression:
        return exp.select(exp.func(func, rank)).from_("r").where(condition).subquery()

    first = bound("min", exp.GT(this=place, expression=exp.Literal.number(before)))
    last = bound("max", exp.LTE(this=place, expression=exp.Literal.number(before + top)))
    outer = (
        exp.select(
            *columns,
            rank,
            exp.alias_(exp.Literal.number(before), BEFORE, quoted=True),
        )
        .from_("r")
        .where(exp.and_(exp.GTE(this=rank, expression=first), exp.LTE(this=rank, expression=last)))
        .with_("r", as_=ranked)
    )
    return outer.sql(dialect="trino")
