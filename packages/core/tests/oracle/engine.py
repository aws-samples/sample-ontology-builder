"""The compiled side: compile a spec, run its SQL in DuckDB over the rows, and compare the
result with the interpreter's (test_query_semantics.py's `run`, kept apart so the
interpreter shares nothing with it).

KNORIA_ORACLE_COMPILER=plan compiles with the phase 2 plan compiler (query/plan) instead
of the phase 1 one; a shape it does not plan yet is `unplanned`, neither a refusal nor a
failure."""

import itertools
import math
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import duckdb
from trino_duckdb import to_duckdb

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.compiler.result import answer_rows
from knoria_core.query.plan import PlanRefusal, compile_plan
from knoria_core.query.plan import answer_rows as plan_rows
from knoria_core.query.spec import QuerySpec
from oracle.interpreter import Answer, Loose, Undefined, bin_rank, interpret

_TYPES = {
    "string": "VARCHAR",
    "double": "DOUBLE",
    "bigint": "BIGINT",
    "date": "DATE",
    "timestamp": "TIMESTAMP",
}


def database(
    snapshot: KnowledgeSnapshot, rows: dict[str, list[tuple]]
) -> duckdb.DuckDBPyConnection:
    db = duckdb.connect()
    db.execute("SET threads = 1")  # the same rows in the same order on every run (shrinking)
    # DuckDB 1.5's rewrite of `row_number() ... <= 1` into arg_max keeps the wrong row of a
    # group of NULL key (a per-group top 1 gave 2.0 over 3.5): the harness, not the SQL.
    db.execute("SET disabled_optimizers = 'top_n_window_elimination'")
    for table in snapshot.tables:
        db.execute(f'CREATE SCHEMA IF NOT EXISTS "{table.database}"')
        columns = ", ".join(
            f'"{c.name}" {_TYPES.get(c.type, c.type.upper())}' for c in table.columns
        )
        db.execute(f'CREATE TABLE "{table.database}"."{table.name}" ({columns})')
        data = rows.get(table.id, [])
        if data:
            marks = ", ".join("?" for _ in table.columns)
            db.executemany(f'INSERT INTO "{table.database}"."{table.name}" VALUES ({marks})', data)
    return db


_DAYLIKE = re.compile(r"^(\d{4}-\d{2}-\d{2})([ T]00:00:00(\.0+)?)?$")


def plain(value: Any) -> Any:
    """One value as both sides are compared: numbers as float, midnight as a day."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, datetime):
        return value.date() if value.time() == datetime.min.time() else value
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        match = _DAYLIKE.match(value)
        if match:
            return date.fromisoformat(match.group(1))
    return value


@dataclass
class Outcome:
    # match | mismatch | refused_both | unsupported | uncovered | compiled_undefined | crash
    kind: str
    detail: str = ""
    refusal: str = ""
    undefined: str = ""
    expected: Answer | None = None
    actual: list[tuple] | None = None
    sql: str = ""
    notes: list[str] = field(default_factory=list)


# phase1 (query/compiler) or plan (query/plan).
COMPILER = os.environ.get("KNORIA_ORACLE_COMPILER", "phase1")
# KNORIA_ORACLE_REWRITE=0: the plan compiler's plans as made, no rewrite (§2.5: every
# rewrite passes the survey with it on and off).
REWRITE = os.environ.get("KNORIA_ORACLE_REWRITE", "1") != "0"


class Unplanned(Exception):
    """A shape the plan compiler does not plan yet (M1: the single-table shape only)."""


def _ran(snapshot, rows, sql: str) -> list[list]:
    duck = to_duckdb(sql)  # as Trino runs it (trino_duckdb.py, held to Athena)
    db = database(snapshot, rows)
    try:
        return [list(r) for r in db.sql(duck).fetchall()]
    finally:
        db.close()


def _plan_only(spec: QuerySpec) -> str:
    """A field only the plan compiler reads (a rows_in's range of days), if set."""
    every = [
        *spec.rows_in,
        *(r for m in spec.measures for r in m.rows_in),
        *(d.rows_in for d in spec.dimensions if d.rows_in is not None),
    ]
    ranged = any(r.start_days is not None or r.end_days is not None for r in every)
    return "rows_in.start_days/end_days" if ranged else ""


class Refused(Exception):
    """A compiler refused the spec: its code and words, either compiler's."""


def execute(
    snapshot, spec, rows, compiler: str | None = None
) -> tuple[list[tuple], str, list[str]]:
    """The compiled answer as the answer path shows it (query/answer.py): the SQL's rows,
    the columns carried after them taken off (answer_rows), and cut to spec.limit (T3:
    a series keeps its newest rows)."""
    if (compiler or COMPILER) == "plan":
        try:
            planned = compile_plan(snapshot, spec, today_is=date(2026, 9, 27), rewrite=REWRITE)
        except PlanRefusal as error:
            if error.code == "plan.unplanned":
                raise Unplanned(error.params["field"]) from error
            raise Refused(f"{error.code}: {error.text}") from error
        own, said_plan = plan_rows(planned, _ran(snapshot, rows, planned.sql))
        said_codes = [n.code for n in [*planned.head, *planned.notes, *said_plan]]
        newest_kept, sql = planned.newest_kept, planned.sql
    else:
        unread = _plan_only(spec)
        if unread:
            # Phase 1 does not read these fields: its answer would leave them out.
            raise Refused(f"phase 1 does not read {unread}")
        try:
            compiled = compile_spec(snapshot, spec)
        except CompileError as error:
            raise Refused(f"{error.code}: {error.text}") from error
        own, said = answer_rows(compiled, _ran(snapshot, rows, compiled.sql))
        said_codes = [n.code for n in [*compiled.notes, *said]]
        newest_kept, sql = compiled.newest_kept, compiled.sql
    if len(own) > spec.limit:
        own = own[-spec.limit :] if newest_kept else own[: spec.limit]
    got = [tuple(plain(v) for v in r) for r in own]
    return got, sql, said_codes


def differ(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    rows: dict[str, list[tuple]],
    compiler: str | None = None,
) -> Outcome:
    """§5.2 item 2: a coded refusal, or interpreter == DuckDB."""
    try:
        expected: Answer | None = interpret(snapshot, spec, rows)
        undefined = None
    except Undefined as error:
        expected, undefined = None, error
    try:
        actual, sql, notes = execute(snapshot, spec, rows, compiler)
        refusal = None
    except Unplanned as error:
        return Outcome("unplanned", str(error), undefined=undefined.code if undefined else "")
    except Refused as error:
        actual, sql, notes, refusal = None, "", [], str(error)
    except Exception as error:  # a crash is never a refusal
        return Outcome(
            "crash",
            f"{type(error).__name__}: {error}",
            expected=expected,
            undefined=undefined.code if undefined else "",
        )
    if undefined is not None:
        if not undefined.strict:
            return Outcome(
                "uncovered", undefined.code, undefined=undefined.code, refusal=refusal or ""
            )
        if refusal is not None:
            return Outcome(
                "refused_both", undefined.code, refusal=refusal, undefined=undefined.code
            )
        return Outcome(
            "compiled_undefined",
            str(undefined),
            undefined=undefined.code,
            actual=actual,
            sql=sql,
            notes=notes,
        )
    if refusal is not None:
        return Outcome("unsupported", refusal[:80], refusal=refusal, expected=expected)
    problem = compare(expected, actual)
    return Outcome(
        "mismatch" if problem else "match",
        problem or "",
        expected=expected,
        actual=actual,
        sql=sql,
        notes=notes,
    )


def same(a: Any, b: Any) -> bool:
    """Values agree: a Loose value is any of its readings (D6); floats within 1e-6."""
    if isinstance(a, Loose):
        return any(same(x, b) for x in a.options)
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, int | float) and isinstance(b, int | float):
        return math.isclose(float(a), float(b), rel_tol=1e-6, abs_tol=1e-6)
    return plain(a) == plain(b)


def _row_same(a: tuple, b: tuple) -> bool:
    return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))


def compare(expected: Answer, actual: list[tuple]) -> str | None:
    """Order-insensitive unless ordered; optional rows may be present or not. An answer of
    several readings (Answer.either) is right when it is any of them."""
    found = _compare(expected, actual)
    for reading in expected.either if found else ():
        if _compare(reading, actual) is None:
            return None
    return found


def _compare(expected: Answer, actual: list[tuple]) -> str | None:
    width = len(expected.labels)
    for r in actual:
        if len(r) != width:
            return f"width: {len(r)} columns, expected {width} ({expected.labels})"
    k = expected.keys
    required = [r.values for r in expected.rows if r.required]
    optional = [r.values for r in expected.rows if not r.required]
    if expected.tied_cut:
        return _tied(expected, actual, required, k)
    left = list(actual)
    for want in required:
        hit = next((i for i, got in enumerate(left) if _row_same(want, got)), None)
        if hit is None:
            near = [got for got in left if _row_same(want[:k], got[:k])]
            return f"missing {want!r}" + (f" (got {near[0]!r})" if near else "")
        left.pop(hit)
    for got in left:
        if not any(_row_same(want, got) for want in optional):
            return f"extra {got!r}"
    return _ordered(expected, actual)


def _tied(expected: Answer, actual: list[tuple], required: list[tuple], k: int) -> str | None:
    """A cut inside tied values: every row must be a right row, and the ranked values kept
    must be the ones the cut keeps."""
    everything = [r.values for r in expected.candidates or expected.rows]
    if expected.count_bounds is not None:
        lo, hi = expected.count_bounds
        if not lo <= len(actual) <= hi:
            return f"tied cut: {len(actual)} rows, expected {lo}..{hi}"
    for got in actual:
        if not any(_row_same(want, got) for want in everything):
            return f"tied cut: unexpected {got!r}"
    return _ordered(expected, actual)


def _ordered(expected: Answer, actual: list[tuple]) -> str | None:
    k = expected.keys
    if expected.order == "time" and expected.time_key is not None:
        seen = [r[expected.time_key] for r in actual if r[expected.time_key] is not None]
        if any(a > b for a, b in itertools.pairwise(seen)):
            return "order: not in time order"
    if expected.order == "rank" and k < len(expected.labels):
        seen = [r[k] for r in actual if isinstance(r[k], int | float)]
        pairs = itertools.pairwise(seen)
        if expected.descending and any(a < b - 1e-9 for a, b in pairs):
            return "order: not highest first"
        if not expected.descending and any(a > b + 1e-9 for a, b in pairs):
            return "order: not lowest first"
    if expected.order == "bins" and expected.time_key is not None:
        ranks = [bin_rank(r[expected.time_key]) for r in actual]
        if any(a > b for a, b in itertools.pairwise(ranks)):
            return "order: not in the ranges' order"
    if expected.order == "steps" and [r[0] for r in actual] != sorted(r[0] for r in actual):
        return "order: steps"
    return None
