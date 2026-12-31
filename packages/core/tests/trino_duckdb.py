"""Our Trino SQL run on DuckDB as Trino runs it: the tests' and the oracle's executor.

sqlglot transpiles the dialect; it does not make the engines agree. Where they differ on
SQL our compilers write, the difference is closed here, by the DuckDB form that computes
what Trino does (each pinned by a recorded Athena answer: conformance/trino.json, held by
test_trino_conformance.py):

- MIN_BY/MAX_BY keep a NULL value at the smallest (largest) key: DuckDB's arg_min skips
  it, arg_min_null does not.
- DATE_DIFF in years, months, days, hours, minutes, seconds or milliseconds counts complete
  units (a day of timestamps too): DuckDB's date_diff counts the boundaries crossed, datesub
  complete units. Of two dates both have a month over on the day it began, or on the last day of
  a month that has no such day (every pair of the days of 2019-01-01 to 2021-03-05 was asked of
  Trino 478 on 2026-12-28: months and years as the definition counts them).
- An integer cast of a computed number rounds half away from zero: DuckDB's cast rounds
  half to even, its ROUND away from zero.
- SEQUENCE holds at most 10,000 entries on Trino (INVALID_FUNCTION_ARGUMENT past it);
  DuckDB's GENERATE_SERIES has no such bound: past it, the query fails here too.
- APPROX_PERCENTILE on the few values a test holds is the value at rank floor(p * n) of
  the sorted values (what Athena answers on them); DuckDB's approx_quantile interpolates.
- ST_Distance of two to_spherical_geography(ST_Point(lng, lat)) is the great-circle distance in
  metres on Trino's sphere (6,371.01 km), by its formula (SphericalGeoFunctions.ST_Distance:
  GeoFunctions.greatCircleDistance * 1000): DuckDB has no spherical geography (its spatial
  extension, not loaded here, answers ST_Distance_Sphere on another radius). A point is a
  struct of its two numbers; a NULL one makes the distance NULL. Not yet pinned by a recorded
  Athena answer (conformance/trino.json).
- JSON_EXTRACT_SCALAR of text that is no JSON, or of a field holding an object or a list,
  is NULL on Trino: DuckDB's ->> fails on the first and answers the JSON of the second.
  A key Trino brackets in a path ($["a b"]) DuckDB quotes ($."a b"). JSON_ARRAY_LENGTH of
  JSON that is no list is NULL on Trino, 0 on DuckDB. Not yet pinned by a recorded Athena
  answer. (Trino's JSONPath reads a key of digits of a list, and a position of an object,
  as the other; DuckDB's does not: json_text.json_read guards both, so either reads alike.)
- JSON_ARRAY_CONTAINS, which DuckDB has not, is whether a value is one of a JSON list's own: a
  text of its texts, a whole number of those written with no point, a double of those with one,
  a boolean of its booleans; NULL of no value, and of what is no list. As Trino 478 answers 23
  texts asked of 15 values (test_trino_duckdb.py); not yet pinned by a recorded Athena answer.
  (Of text broken after the value it looks for Trino has said yes already; here it is NULL.)
- format is Java's printf on Trino (format('%.14e', x), query/exact_numbers.py): DuckDB's
  format is another syntax, its printf the same.
- MAP_AGG is a map of the pairs whose key is not NULL: DuckDB makes one of a list of pairs, and
  fails on a key met twice. Not yet pinned by a recorded Athena answer.
- A CASE, an IF or a COALESCE gives values of one type on Trino, and a text is no other:
  `CASE WHEN x < 0 THEN '0' ELSE x END` of a number is refused before it runs (TYPE_MISMATCH).
  DuckDB reads the text as the number, so it fails here too, where what is written says which
  each is (_kind), a column an inner query makes among them (COALESCE(r.total, '0') of a sum).
  A table's column has a type not known here: one beside a text runs.
- A text in exponents cast to a DECIMAL rounds as the number it writes on Trino: DuckDB 1.5
  rounds one below a tenth of the last place by its first digit ('6.5e-05' to two places is
  0.01). It is read at the most places the digits before the point leave room for, which
  holds every digit such a text writes, then rounded.

- REGEXP_REPLACE names what a group matched $1 or ${name} in the text it puts in, and a
  backslash there keeps the next character as it is: DuckDB names a group \\1, and a $1 is two
  characters of the text to it. As many digits name a group as there is a group of (two in
  $10, where one group is: $1 and a 0). A text that names no group of the pattern fails on
  the first row that matches (INVALID_FUNCTION_ARGUMENT). A name is given a group as (?<name>
  there, (?P<name> on DuckDB. As Trino 478 answers each (test_trino_duckdb.py); not yet pinned
  by a recorded Athena answer.

- A logarithm of 0 is -Infinity on Trino and one of a number below 0 is NaN: DuckDB fails on
  both. LOG10 is exact of a power of ten there; to any other base it is one natural logarithm
  divided by another. (sqlglot reads LOG10(x) as LOG(10, x), which Trino divides too: 1000 has
  2.9999999999999996. Which of the two was written is not known here: it is read as LOG10.)
- 1 to a power that is no number, and 1 or -1 to one that is infinite, is NaN on Trino (Java's
  Math.pow) and 1 on DuckDB (C's). As Trino 478 answers each of these (test_trino_duckdb.py);
  not yet pinned by a recorded Athena answer. IS_FINITE is ISFINITE on DuckDB.

Differences our SQL does not reach (integer division: every division has a DOUBLE
operand; a month SEQUENCE from a month's end: calendars start on a bucket's first day;
a sum, average or percentile of a date, a boolean or text, which Trino has none of and
DuckDB answers some of: the compiler refuses it, measure.not_number) are recorded in
the conformance set too, so that reaching one fails a test, not an answer.
"""

import re
from collections.abc import Callable

import sqlglot
from sqlglot import exp

from core.query.exact_numbers import NumberKinds

SEQUENCE_MOST = 10_000  # Trino's (lower_calendar.SEQUENCE_MOST)
EARTH_RADIUS_M = 6_371_010.0  # Trino's (GeoFunctions.EARTH_RADIUS_KM * 1000)
_COMPLETE_UNITS = {"YEAR", "MONTH", "DAY", "HOUR", "MINUTE", "SECOND", "MILLISECOND"}
_COMPUTED = (exp.AggFunc, exp.Binary, exp.Case, exp.If, exp.Paren, exp.Neg)


_NUMBERS = {"BIGINT", "INT", "SMALLINT", "TINYINT", "DOUBLE", "FLOAT", "DECIMAL"}
_TEXTS = {"VARCHAR", "CHAR", "TEXT"}
_NUMBER_OF = (exp.Add, exp.Sub, exp.Mul, exp.Div, exp.Neg, exp.Sum, exp.Avg, exp.Count, exp.Round)
_TEXT_OF = (exp.Concat, exp.DPipe, exp.Lower, exp.Upper, exp.JSONExtractScalar)


class TypeMismatch(ValueError):
    """What Trino refuses before it runs for the types of what is written."""


def _branches(node: exp.Expression) -> list[exp.Expression]:
    if isinstance(node, exp.Case):
        return [i.args["true"] for i in node.args["ifs"]] + [d for d in [node.args["default"]] if d]
    if isinstance(node, exp.If):
        return [b for b in (node.args["true"], node.args.get("false")) if b is not None]
    return [node.this, *node.expressions]


def _made(tree: exp.Expression) -> Callable[[exp.Column], exp.Expression | None]:
    """What an inner query computes for a column read of it; None for a table's column."""
    kinds = NumberKinds(tree, {})

    def of(column: exp.Column) -> exp.Expression | None:
        read = kinds.read(column)
        return None if read is None or read[0] is None else kinds.projection(read[0], read[1])

    return of


def _kind(
    node: exp.Expression, made: Callable[[exp.Column], exp.Expression | None] | None = None
) -> str:
    """Whether what is written is a "number" or a "text", "" where it does not say (`made`: what
    a column reads, _made)."""
    node = node.unnest()
    if isinstance(node, exp.Column) and made is not None:
        read = made(node)
        return "" if read is None else _kind(read, made)
    if isinstance(node, exp.Literal):
        return "text" if node.is_string else "number"
    if isinstance(node, (exp.Cast, exp.TryCast)):
        name = node.to.this.name
        return "number" if name in _NUMBERS else "text" if name in _TEXTS else ""
    if isinstance(node, (exp.Case, exp.If, exp.Coalesce)):
        return next((kind for b in _branches(node) if (kind := _kind(b, made))), "")
    return (
        "number" if isinstance(node, _NUMBER_OF) else "text" if isinstance(node, _TEXT_OF) else ""
    )


def _of_one_type(tree: exp.Expression) -> None:
    made = None
    for node in tree.find_all(exp.Case, exp.If, exp.Coalesce):
        if isinstance(node.parent, exp.Case) and isinstance(node, exp.If):
            continue  # a WHEN of its CASE
        branches = _branches(node)
        kinds = {_kind(b) for b in branches}
        if "text" in kinds and "number" not in kinds and any(b.find(exp.Column) for b in branches):
            made = made or _made(tree)
            kinds = {_kind(b, made) for b in branches}
        if {"number", "text"} <= kinds:
            raise TypeMismatch(f"TYPE_MISMATCH: values of one type: {node.sql('trino')[:200]}")


def _asks_of_an_item(node: exp.Array) -> bool:
    """Whether an array's first item is no query and holds one (CASE WHEN EXISTS (...))."""
    first = next(iter(node.expressions), None)
    return first is not None and not isinstance(first, exp.Query) and bool(first.find(exp.Query))


# What a text REGEXP_REPLACE puts in says beside its own characters: \\x (x itself), ${name},
# $1; a $ or a \\ of none of these says nothing.
_SAID = re.compile(r"\\(.)|\$\{(\w+)\}|\$(\d+)|[$\\]", re.DOTALL)


def _groups(pattern: str) -> tuple[list[str], str]:
    """The groups of a pattern that keep what they match, in order, each by its name ("" where
    it has none), and the pattern with those names as DuckDB writes them: (?P<name>...)."""
    found, written, at, listed = [], "", 0, 0
    while at < len(pattern):
        here, begun = pattern[at], at
        at += 2 if here == "\\" else 1
        if listed:
            listed = 0 if here == "]" and begun > listed else listed
        elif here == "[":
            # A ] first in a list of characters is one of them.
            listed = at + pattern.startswith("^", at)
        elif here == "(":
            named = re.match(r"\(\?<(\w+)>", pattern[begun:])
            if named:
                here, at = f"(?P<{named.group(1)}>", begun + named.end()
            if named or not pattern.startswith("?", at):
                found.append(named.group(1) if named else "")
        written += here if here[:2] == "(?" else pattern[begun:at]
    return found, written


def _put_in(text: str, groups: list[str]) -> str | None:
    """The text a REGEXP_REPLACE puts in as DuckDB says it; None where it names no group."""
    out, at = "", 0
    for said in _SAID.finditer(text):
        kept, name, digits = said.groups()
        out += text[at : said.start()]
        at = said.end()
        if kept is not None:
            out += "\\\\" if kept == "\\" else kept
            continue
        if name is not None:
            group, rest = groups.index(name) + 1 if name in groups else None, ""
        else:
            ends = [n for n in range(1, len(digits or "") + 1) if int(digits[:n]) <= len(groups)]
            group = int(digits[: ends[-1]]) if ends else None
            rest = digits[ends[-1] :] if ends else ""
        if group is None:
            return None
        if group > 9:
            raise NotImplementedError(f"DuckDB names no group past the ninth: {text}")
        out += f"\\{group}{rest}"
    return out + text[at:]


def _logarithm(node: exp.Ln | exp.Log) -> exp.Expression:
    """A logarithm as Trino's: -Infinity of 0, NaN of a number below it."""
    base = None if isinstance(node, exp.Ln) else node.this
    of = node.this if base is None else node.expression
    if of is None:
        return node  # LOG(x), which Trino has none of
    x = of.sql("duckdb")
    if base is None:
        made = f"LN({x})"
    elif isinstance(base, exp.Literal) and base.name == "10":
        made = f"LOG10({x})"
    else:
        made = f"(LN({x}) / LN({base.sql('duckdb')}))"
    return sqlglot.parse_one(
        f"CASE WHEN {x} > 0 THEN {made} WHEN {x} = 0 THEN CAST('-inf' AS DOUBLE) "
        f"WHEN {x} < 0 THEN CAST('nan' AS DOUBLE) END",
        read="duckdb",
    )


def _power(node: exp.Pow) -> exp.Expression:
    """A power as Trino's: NaN of 1 to no number, and of 1 or -1 to an infinite one."""
    if not node.expression.find(exp.Column):
        return node  # a number written
    x, by = node.this.sql("duckdb"), f"CAST({node.expression.sql('duckdb')} AS DOUBLE)"
    return sqlglot.parse_one(
        f"CASE WHEN ISNAN({by}) OR (ABS({x}) = 1 AND ISINF({by})) THEN CAST('nan' AS DOUBLE) "
        f"ELSE POWER({x}, {by}) END",
        read="duckdb",
    )


def _rewrite(node: exp.Expression) -> exp.Expression:
    if (
        isinstance(node, exp.Struct)
        and node.expressions
        and all(not isinstance(field, (exp.PropertyEQ, exp.Alias)) for field in node.expressions)
    ):
        return exp.Anonymous(this="ROW", expressions=list(node.expressions))
    if type(node) is exp.Cast and node.to.is_type("JSON"):
        # Trino serializes a SQL value, including a VARCHAR containing JSON-looking text.
        # DuckDB's CAST parses that text. TO_JSON preserves the source value's type.
        return exp.Anonymous(this="TO_JSON", expressions=[node.this])
    if isinstance(node, exp.RegexpReplace):
        pattern, text = node.expression, node.args.get("replacement")
        if isinstance(pattern, exp.Literal) and isinstance(text, exp.Literal):
            groups, written = _groups(pattern.name)
            put, pattern = _put_in(text.name, groups), exp.Literal.string(written)
            if put is None:
                value, like = node.this.sql("duckdb"), pattern.sql("duckdb")
                return sqlglot.parse_one(
                    f"CASE WHEN regexp_matches({value}, {like}) THEN error('Illegal "
                    f"replacement sequence') ELSE {value} END",
                    read="duckdb",
                )
            node.set("expression", pattern)
            node.set("replacement", exp.Literal.string(put))
        return node
    if isinstance(node, exp.ArgMin | exp.ArgMax):
        name = "ARG_MIN_NULL" if isinstance(node, exp.ArgMin) else "ARG_MAX_NULL"
        return exp.Anonymous(this=name, expressions=[node.this, node.expression])
    if isinstance(node, exp.DateDiff):
        unit = (node.text("unit") or "DAY").upper()
        if unit in _COMPLETE_UNITS:
            # DateDiff(this=end, expression=start): datesub(part, start, end).
            return exp.Anonymous(
                this="DATESUB",
                expressions=[exp.Literal.string(unit.lower()), node.expression, node.this],
            )
    integer = (exp.DataType.Type.BIGINT, exp.DataType.Type.INT)
    if (
        isinstance(node, exp.Cast)
        and node.to.this in integer
        and isinstance(node.this, _COMPUTED)
        and not isinstance(node.this, exp.Count)
        and _kind(node.this) != "text"
    ):
        return exp.Cast(this=exp.Round(this=node.this), to=node.to)
    if isinstance(node, exp.GenerateSeries):
        series = node.sql("duckdb")
        return sqlglot.parse_one(
            f"CASE WHEN len({series}) > {SEQUENCE_MOST} THEN error('result of sequence "
            f"function must not have more than {SEQUENCE_MOST} entries') ELSE {series} END",
            read="duckdb",
        )
    if (
        isinstance(node, exp.Anonymous)
        and node.name.upper() == "TO_SPHERICAL_GEOGRAPHY"
        and isinstance(node.expressions[0], exp.StPoint)
    ):
        point = node.expressions[0]
        lng, lat = point.this.sql("duckdb"), point.expression.sql("duckdb")
        return sqlglot.parse_one(f"struct_pack(lng := {lng}, lat := {lat})", read="duckdb")
    if isinstance(node, exp.StDistance):
        return sqlglot.parse_one(_great_circle(node.this, node.expression), read="duckdb")
    if isinstance(node, exp.Array) and _asks_of_an_item(node):
        # sqlglot takes an array whose first item holds a query for ARRAY(<query>).
        return exp.Anonymous(this="LIST_VALUE", expressions=list(node.expressions))
    if isinstance(node, exp.Ln | exp.Log):
        return _logarithm(node)
    if isinstance(node, exp.Pow):
        return _power(node)
    if isinstance(node, exp.Anonymous) and node.name.upper() == "IS_FINITE":
        return exp.Anonymous(this="ISFINITE", expressions=node.expressions)
    if isinstance(node, exp.Format):
        return exp.Anonymous(this="PRINTF", expressions=[node.this, *node.expressions])
    if (
        isinstance(node, exp.Cast)
        and node.to.is_type("DECIMAL")
        and isinstance(node.this, exp.Anonymous)
        and node.this.name.upper() == "PRINTF"
    ):
        # Where at most 15 - places digits stand before the point (all exact_numbers.
        # decimal_round casts); a text of 15 digits with more before it has fewer after it than
        # the places, and is cast to them as it is.
        places = int(node.to.expressions[1].name)
        finer = exp.DataType.build(f"DECIMAL(38, {38 - (15 - places)})", dialect="duckdb")
        if type(node) is exp.Cast:
            return exp.Cast(this=exp.Cast(this=node.this, to=finer), to=node.to)
        fine = exp.Cast(this=exp.TryCast(this=node.this.copy(), to=finer), to=node.to)
        # DuckDB reads a text with an exponent past the digits a DECIMAL holds (1e26 as a
        # DECIMAL(38, 12)). Written out in digits it is no such number, as in Trino.
        read = exp.TryCast(this=node.this.copy(), to=node.to)
        digits = exp.Cast(this=read, to=exp.DataType.build("VARCHAR", dialect="duckdb"))
        return exp.Coalesce(this=fine, expressions=[exp.TryCast(this=digits, to=node.to)])
    if isinstance(node, exp.ApproxQuantile):
        value, quantile = node.this.sql("duckdb"), node.args["quantile"].sql("duckdb")
        # The value at 0-based rank floor(p * n), never past the last.
        kept = f"LIST({value} ORDER BY {value}) FILTER (WHERE {value} IS NOT NULL)"
        count = f"COUNT({value})"
        rank = f"LEAST(CAST(FLOOR({quantile} * {count}) AS BIGINT), {count} - 1) + 1"
        return sqlglot.parse_one(f"LIST_EXTRACT({kept}, {rank})", read="duckdb")
    if isinstance(node, exp.Anonymous) and node.name.upper() == "MAP_AGG":
        key, value = (part.sql("duckdb") for part in node.expressions)
        pairs = f"LIST(ROW({key}, {value})) FILTER (WHERE {key} IS NOT NULL)"
        return sqlglot.parse_one(f"MAP_FROM_ENTRIES({pairs})", read="duckdb")
    if isinstance(node, exp.Anonymous) and node.name.upper() == "JSON_ARRAY_LENGTH":
        value = node.expressions[0].sql("duckdb")
        return sqlglot.parse_one(
            f"CASE WHEN json_type({value}) = 'ARRAY' THEN json_array_length({value}) END",
            read="duckdb",
        )
    if isinstance(node, exp.JSONArrayContains):
        text, value = node.this.sql("duckdb"), node.expression.sql("duckdb")
        its = f"list_contains(CAST(json_extract({text}, '$[*]') AS JSON[]), to_json({value}))"
        return sqlglot.parse_one(
            f"CASE WHEN ({value}) IS NOT NULL AND json_valid({text}) "
            f"AND json_type({text}) = 'ARRAY' THEN {its} END",
            read="duckdb",
        )
    if isinstance(node, exp.JSONExtractScalar | exp.JSONExtract):
        text = (
            f"(CASE WHEN json_valid({node.this.sql('duckdb')}) THEN {node.this.sql('duckdb')} END)"
        )
        path = exp.Literal.string(_json_path(node.expression)).sql("duckdb")
        if isinstance(node, exp.JSONExtract):
            return sqlglot.parse_one(f"json_extract({text}, {path})", read="duckdb")
        return sqlglot.parse_one(
            f"CASE WHEN json_type({text}, {path}) IN ('OBJECT', 'ARRAY') THEN NULL "
            f"ELSE json_extract_string({text}, {path}) END",
            read="duckdb",
        )
    return node


def _json_path(path: exp.Expression) -> str:
    """A JSONPath as DuckDB reads it: a key not a plain name quoted (`$."a b"`), where
    Trino brackets it (`$["a b"]`)."""
    if not isinstance(path, exp.JSONPath):
        return path.name
    written = ""
    for part in path.expressions:
        if isinstance(part, exp.JSONPathRoot):
            written += "$"
        elif isinstance(part, exp.JSONPathKey):
            key = str(part.this)
            plain = key.isidentifier() and key.isascii()
            written += f".{key}" if plain else '."' + key.replace('"', '\\"') + '"'
        elif isinstance(part, exp.JSONPathSubscript):
            written += f"[{part.this}]"
        else:
            raise ValueError(f"JSONPath part not translated: {part!r}")
    return written


def _great_circle(a: exp.Expression, b: exp.Expression) -> str:
    """Trino's great-circle distance (GeoFunctions.greatCircleDistance) of two points made
    above (struct_pack), in metres."""

    def part(point: exp.Expression, name: str) -> str:
        return f"radians(struct_extract({point.sql('duckdb')}, '{name}'))"

    lat1, lng1, lat2, lng2 = part(a, "lat"), part(a, "lng"), part(b, "lat"), part(b, "lng")
    delta = f"({lng1} - {lng2})"
    t1 = f"(cos({lat2}) * sin({delta}))"
    t2 = f"(cos({lat1}) * sin({lat2}) - sin({lat1}) * cos({lat2}) * cos({delta}))"
    t3 = f"(sin({lat1}) * sin({lat2}) + cos({lat1}) * cos({lat2}) * cos({delta}))"
    return f"(atan2(sqrt({t1} * {t1} + {t2} * {t2}), {t3}) * {EARTH_RADIUS_M!r})"


def to_duckdb(sql: str) -> str:
    """`sql` (Trino) as DuckDB runs it the way Trino would. Each node is rewritten after
    the nodes under it, so a rewrite that wraps a node's children (a cast's rounding) keeps
    their own (a percentile in it): one translation of a construct, whatever surrounds it."""
    tree = sqlglot.parse_one(sql, read="trino")
    _of_one_type(tree)
    # Reversed depth-first order: every node after all of its descendants.
    for node in reversed(list(tree.walk(bfs=False))):
        rewritten = _rewrite(node)
        if rewritten is node:
            continue
        if node is tree:
            tree = rewritten
        else:
            node.replace(rewritten)
    return tree.sql("duckdb")
