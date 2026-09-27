"""Execution accuracy: does the answer's result equal the gold query's result?

Results are compared as multisets of rows. Column order and names do not matter,
and the answer may carry extra columns (code names beside codes): each gold column
must map to a distinct answer column so that the rows match. Numbers compare to six
significant digits; dates compare as dates whatever their text form.
"""

import hashlib
import json
import re
from collections import Counter
from itertools import product

import sqlglot
from sqlglot import exp

from knoria_core.analysis.athena import QueryResult

# Hyphenated only: an 8-digit number is more often an amount than a date.
_DAY = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:[ T]00:00:00(?:\.0+)?)?")
_MONTH = re.compile(r"(\d{4})-(\d{2})")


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
    except sqlglot.errors.ParseError as error:
        raise NotReadOnly(f"unparsable: {error}") from error
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise NotReadOnly("a gold query must be exactly one SELECT")
    [statement] = statements
    ctes = {cte.alias_or_name for cte in statement.find_all(exp.CTE)}
    return {
        f"{t.db}.{t.name}" for t in statement.find_all(exp.Table) if t.name not in ctes and t.db
    }
