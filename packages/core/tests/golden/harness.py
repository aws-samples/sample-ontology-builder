"""Run a compiled QuerySpec on generated rows, the same rows for any compiler.

The rows are made from the knowledge alone (and the values the specs name), so two
compilers of one spec can be told apart by what their SQL returns, not by how it reads:
the golden results are what the compiler returned when they were recorded, and a
compiler that changes how it writes SQL must return the same.
"""

import hashlib
import json
import random
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from knoria_core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from knoria_core.query.spec import QuerySpec

# The tests' executor, in the folder above (build.py runs this module as a script too).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from trino_duckdb import to_duckdb

ROWS = 60
_TYPES = {
    "string": "VARCHAR",
    "varchar": "VARCHAR",
    "double": "DOUBLE",
    "float": "DOUBLE",
    "bigint": "BIGINT",
    "int": "BIGINT",
    "integer": "BIGINT",
    "date": "DATE",
    "timestamp": "TIMESTAMP",
    "boolean": "BOOLEAN",
}


def _duck_type(kind: str) -> str:
    kind = kind.lower()
    if kind.startswith("decimal"):
        return "DOUBLE"
    return _TYPES.get(kind.split("(")[0], "VARCHAR")


def _walk(value: Any, found: list[tuple[str, str, Any]]) -> None:
    """Every (table, column, value) a spec names in a condition."""
    if isinstance(value, dict):
        if {"table", "column", "op"} <= value.keys() and "value" in value:
            found.append((value["table"], value["column"], value["value"]))
        for inner in value.values():
            _walk(inner, found)
    elif isinstance(value, list):
        for inner in value:
            _walk(inner, found)


def _days(snapshot: KnowledgeSnapshot, specs: list[QuerySpec]) -> tuple[date, date]:
    """The days the rows spread over: around the periods asked and the newest data."""
    days = []
    for spec in specs:
        for period in (spec.period, spec.over.period if spec.over else None):
            if period:
                days += [period.start, period.end]
    for table in snapshot.tables:
        for value in [*table.latest_partition.values(), table.newest_date or ""]:
            text = value[:10]
            if len(text) == 10 and text[4] == "-":
                days.append(date.fromisoformat(text))
            elif len(text) >= 8 and text[:8].isdigit():
                days.append(date(int(text[:4]), int(text[4:6]), int(text[6:8])))
    if not days:
        days = [date(2026, 7, 1), date(2026, 7, 31)]
    return min(days) - timedelta(days=45), max(days) + timedelta(days=45)


def rows_for(snapshot: KnowledgeSnapshot, specs: list[QuerySpec]) -> dict[str, list[list[Any]]]:
    """Rows for every table: values the specs and the knowledge name, keys shared by the
    columns that join or are named alike, days around the periods asked."""
    named: list[tuple[str, str, Any]] = []
    for spec in specs:
        _walk(spec.model_dump(mode="json"), named)
    pools: dict[tuple[str, str], set[str]] = {}

    def pool(table: str, column: str) -> set[str]:
        return pools.setdefault((table, column), set())

    for table, column, value in named:
        for v in value if isinstance(value, list) else [value]:
            if isinstance(v, str) and v and "%" not in v:
                pool(table, column).add(v)
    for metric in snapshot.metrics:
        for f in metric.filters:
            values = f.value if isinstance(f.value, list) else [f.value]
            pool(metric.table, f.column).update(str(v) for v in values if v)
    domains = {d.id: d for d in snapshot.code_domains}
    for table in snapshot.tables:
        for c in table.columns:
            if c.code_domain in domains:
                pool(table.id, c.name).update(list(domains[c.code_domain].values)[:4])
            if c.excludes_rows_when:
                pool(table.id, c.name).update({c.excludes_rows_when, "N"})
            pool(table.id, c.name).update(c.values[:4])
        for k, v in table.latest_partition.items():
            pool(table.id, k).add(v)
    for join in snapshot.joins:
        for c, v in join.parent_conditions:
            pool(join.parent_table, c).add(str(v))
    # Keys: the columns of a join, and identifiers named alike, share one pool.
    keys: dict[str, set[tuple[str, str]]] = {}
    for join in snapshot.joins:
        for c, p in join.pairs:
            group = keys.setdefault(f"{join.parent_table}.{p}", set())
            group |= {(join.child_table, c), (join.parent_table, p)}
    for table in snapshot.tables:
        for c in table.columns:
            if c.role == "identifier" and not c.partition_key:
                keys.setdefault(f"name:{c.name}", set()).add((table.id, c.name))
    shared: dict[tuple[str, str], set[str]] = {}
    for members in keys.values():
        joined = set().union(*(pool(t, c) for t, c in members))
        for member in members:
            shared.setdefault(member, set()).update(joined)
    for member, values in shared.items():
        if values:
            pool(*member).update(values)

    low, high = _days(snapshot, specs)
    span = (high - low).days
    data: dict[str, list[list[Any]]] = {}
    for table in snapshot.tables:
        seed = int(hashlib.sha256(table.id.encode()).hexdigest()[:8], 16)
        rng = random.Random(seed)
        rows = []
        for i in range(ROWS):
            row = []
            for c in table.columns:
                row.append(
                    _value(rng, table, c.name, c.type, c.role, pool(table.id, c.name), low, span, i)
                )
            rows.append(row)
        data[table.id] = rows
    return data


def _value(
    rng, table: TableKnowledge, name: str, kind: str, role: str, known: set[str], low, span, i
):
    kind = kind.lower()
    if rng.random() < 0.04 and role not in {"identifier"} and name not in table.latest_partition:
        return None
    example = table.latest_partition.get(name, "")
    if kind.startswith(("date",)) and not kind.startswith("datetime"):
        return low + timedelta(days=rng.randrange(span))
    if kind.startswith("timestamp"):
        day = low + timedelta(days=rng.randrange(span))
        return datetime(day.year, day.month, day.day, rng.randrange(24), rng.randrange(60))
    if kind.startswith(("bigint", "int", "integer", "tinyint", "smallint")):
        numbers = [v for v in known if v.lstrip("-").isdigit()]
        if numbers and rng.random() < 0.7:
            return int(rng.choice(sorted(numbers)))
        return (
            rng.randrange(1, 9)
            if role in {"identifier", "code", "dimension"}
            else rng.randrange(0, 50)
        )
    if kind.startswith(("double", "float", "decimal", "real")):
        return round(rng.uniform(0, 100), 2)
    if kind.startswith("boolean"):
        return rng.random() < 0.5
    # Text: a known value most of the time; dates written as the table writes them.
    if name in table.latest_partition or role == "time" or name.endswith(("_dt", "_dtm", "_date")):
        day = low + timedelta(days=rng.randrange(span))
        if example and name in table.latest_partition and rng.random() < 0.5:
            return example
        if len(example) == 8 and example.isdigit():
            return day.strftime("%Y%m%d")
        if name.endswith("_dtm") or (role == "time" and not name.endswith("_dt")):
            return f"{day.isoformat()} {rng.randrange(24):02d}:{rng.randrange(60):02d}:00"
        return day.isoformat()
    if known and rng.random() < 0.8:
        return rng.choice(sorted(known))
    return f"{name}_{rng.randrange(1, 6)}"


def load(
    data: dict[str, list[list[Any]]], snapshot: KnowledgeSnapshot
) -> duckdb.DuckDBPyConnection:
    db = duckdb.connect()
    db.execute("SET threads = 1")  # the same answer every run, ties included
    for table in snapshot.tables:
        db.execute(f'CREATE SCHEMA IF NOT EXISTS "{table.database}"')
        columns = ", ".join(f'"{c.name}" {_duck_type(c.type)}' for c in table.columns)
        db.execute(f'CREATE TABLE "{table.database}"."{table.name}" ({columns})')
        if data.get(table.id):
            marks = ", ".join("?" for _ in table.columns)
            db.executemany(
                f'INSERT INTO "{table.database}"."{table.name}" VALUES ({marks})', data[table.id]
            )
    return db


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, datetime):
        return (
            value.date().isoformat()
            if value.time() == datetime.min.time()
            else value.isoformat(" ")
        )
    if isinstance(value, date):
        return value.isoformat()
    if (
        isinstance(value, str)
        and len(value) >= 19
        and value[10] == " "
        and value.endswith("00:00:00")
    ):
        return value[:10]  # a day cast to text as a timestamp reads as that day
    return value


def run(db: duckdb.DuckDBPyConnection, sql: str) -> dict[str, Any]:
    """What the SQL returns on the rows, order kept (a compiler's ORDER BY is part of
    what it answers), or why DuckDB could not run it."""
    try:
        rows = db.sql(to_duckdb(sql)).fetchall()  # as Trino runs it (trino_duckdb.py)
    except Exception as error:  # a function DuckDB lacks: recorded, not raised
        return {"error": f"{type(error).__name__}: {str(error).splitlines()[0][:200]}"}
    return {"rows": [[_plain(v) for v in row] for row in rows]}


def key(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]
