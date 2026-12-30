"""The compiled side: compile a spec, run its SQL in DuckDB over the rows, and compare the
result with the interpreter's (test_query_semantics.py's `run`, kept apart so the
interpreter shares nothing with it). The compiler is the plan's (query/plan): a shape it
does not plan yet is `unplanned`, neither a refusal nor a failure."""

import itertools
import math
import os
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import duckdb
from trino_duckdb import to_duckdb

from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import KnowledgeSnapshot
from core.query.defined_concepts import with_definitions
from core.query.held import HeldDefinition
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan import answer_rows as plan_rows
from core.query.plan.chosen_dates import with_chosen_of
from core.query.plan.held import placed
from core.query.restated_rows import rows_read
from core.query.settle import by_sense
from core.query.spec import QuerySpec
from oracle.interpreter import (
    TODAY,
    Answer,
    Loose,
    Row,
    Undefined,
    asked_place,
    bin_rank,
    interpret,
    within_place,
)
from oracle.said_rows import Named
from oracle.uncovered import ANSWERED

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
    db.execute("SET TimeZone = 'UTC'")  # Athena's session, not this machine's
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
    """Keep numeric precision; compare midnight and its day alike."""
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
    # Each code shown with the name beside it, where the interpreter answers the code alone:
    # none of `actual`'s columns.
    named: list[tuple] = field(default_factory=list)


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


class Refused(Exception):
    """The compiler refused the spec: its code and words."""


def sensed(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> tuple[QuerySpec, tuple[int, ...]]:
    """The spec as the answer path reads its sense of time before the compiler
    (settle.by_sense), and the measures it was read for; a sense refused there is a
    refusal (Refused)."""
    reading = by_sense(snapshot, spec)
    if reading.refused:
        raise Refused(f"{reading.code}: {reading.refused}")
    return reading.spec, reading.read


def execute(snapshot, spec, rows) -> tuple[list[tuple], str, list[str]]:
    """The compiled answer as the answer path shows it (query/answer.py): its sense of time
    read first (sensed), the SQL's rows, the columns carried after them taken off
    (answer_rows), and cut to spec.limit (T3: a series keeps its newest rows). Read, as
    the answer path reads it, over the knowledge whose JSON fields are columns (json_
    columns.with_field_columns); the rows are of the tables' own columns."""
    got, sql, said, _ = _executed(snapshot, spec, rows)
    return got, sql, said


def _executed(snapshot, spec, rows) -> tuple[list[tuple], str, list[str], dict[int, int]]:
    """`execute`, and the place of each column that is the name of a code beside it (Plan
    Compiled.name_columns), with the place of its code."""
    view = with_chosen_of(with_field_columns(snapshot), spec)
    spec, read = sensed(view, spec)
    try:
        planned = compile_plan(view, spec, today_is=TODAY, rewrite=REWRITE, sense_read=read)
    except PlanRefusal as error:
        if error.code == "plan.unplanned":
            raise Unplanned(error.params["field"]) from error
        raise Refused(f"{error.code}: {error.text}") from error
    own, said_plan = plan_rows(planned, _ran(snapshot, rows, planned.sql))
    said_codes = [n.code for n in [*planned.head, *planned.notes, *said_plan]]
    newest_kept, sql = planned.newest_kept, planned.sql
    if len(own) > spec.limit:
        own = own[-spec.limit :] if newest_kept else own[: spec.limit]
    got = [tuple(plain(v) for v in r) for r in own]
    roles = planned.column_schema.columns if planned.name_columns else ()
    names = {i: c.of for i, c in enumerate(roles) if c.role == "dimension_label"}
    return got, sql, said_codes, names


def as_placed(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    held: Mapping[str, HeldDefinition],
    question: str = "",
    told: Collection[str] = (),
) -> QuerySpec:
    """The spec as the answer path compiles it: what its references to calculations say of
    their rows read (restated_rows; `told`: the calculations the writer was told both readings
    of), then every definition placed, and the concepts people defined counted as defined
    (defined_concepts). One the reading sends back is a refusal (Refused)."""

    def beside(written: QuerySpec) -> QuerySpec:
        found = rows_read(snapshot, written, held, question, told)
        if found.unsettled:
            raise Refused(f"{found.unsettled[0].code}: {found.unsettled[0].said}")
        return found.spec

    put = placed(spec, held, beside, snapshot=snapshot).spec
    if not snapshot.terms:
        return put
    defined = with_definitions(snapshot, put, question, TODAY)
    if defined.refused is not None:
        raise Refused(defined.refused.code)
    return defined.spec


def differ(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    rows: dict[str, list[tuple]],
    held: Mapping[str, HeldDefinition] | None = None,
    question: str = "",
    named: Named | None = None,
    told: Collection[str] = (),
) -> Outcome:
    """§5.2 item 2: a coded refusal, or interpreter == DuckDB. `held`: the definitions the
    spec refers to by id, the interpreter's own substitution of them against the compiled
    spec they are placed in (as_placed); `told`: those the writer was told both readings of.
    `named`: what the one who asks means, the compiled spec held to that and not to what it
    says itself."""
    try:
        expected: Answer | None
        if named:
            expected, *others = (
                interpret(snapshot, meant, rows, held=held, beside=named.beside, told=held or ())
                for meant in named.meant
            )
            expected = replace(expected, either=[*expected.either, *others])
        else:
            expected = interpret(snapshot, spec, rows, held=held, told=told)
        undefined = None
    except Undefined as error:
        expected, undefined = None, error
    beside: list[tuple] = []
    try:
        compiled = as_placed(snapshot, spec, held, question, told) if held else spec
        actual, sql, notes, names = _executed(snapshot, compiled, rows)
        refusal = None
        # The interpreter answers a code alone, but where it answers its name itself (a
        # membership's category).
        if expected is not None and actual and len(actual[0]) > len(expected.labels):
            beside = [(r[code], r[name]) for r in actual for name, code in names.items()]
            actual = [tuple(v for i, v in enumerate(r) if i not in names) for r in actual]
    except Unplanned as error:
        if undefined is not None and undefined.code.startswith("days.said"):
            # Of the newest day beside days of its own (D71): neither counts it.
            code, left = undefined.code, f"plan.unplanned: {error}"
            return Outcome("uncovered", code, undefined=code, refusal=left)
        return Outcome("unplanned", str(error), undefined=undefined.code if undefined else "")
    except Refused as error:
        actual, sql, notes, refusal = None, "", [], str(error)
    except PlanRefusal as error:  # a held definition placed refused (held.cycle, held.size)
        actual, sql, notes, refusal = None, "", [], f"{error.code}: {error.text}"
    except Exception as error:  # a crash is never a refusal
        return Outcome(
            "crash",
            f"{type(error).__name__}: {error}",
            expected=expected,
            undefined=undefined.code if undefined else "",
        )
    if undefined is not None:
        if not undefined.strict:
            # The definition tables say nothing of it. Answered all the same it is held to the
            # reasons known to be (uncovered.py): any other is a hole in them or in the compiler.
            known = refusal is not None or undefined.code in ANSWERED
            return Outcome(
                "uncovered" if known else "compiled_undefined",
                undefined.code,
                undefined=undefined.code,
                refusal=refusal or "",
                actual=actual,
                sql=sql,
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
    if named:
        # A figure a calculation is made of is shown once where another is written as it is.
        asked = expected.keys + len(spec.measures)
        expected, actual = _first(expected, asked), [row[:asked] for row in actual]
    problem = compare(expected, actual)
    return Outcome(
        "mismatch" if problem else "match",
        problem or "",
        expected=expected,
        actual=actual,
        sql=sql,
        notes=notes,
        named=beside,
    )


def _first(answer: Answer, columns: int) -> Answer:
    """The answer by its first columns alone, in every reading of it."""

    def cut(rows: list[Row]) -> list[Row]:
        return [replace(r, values=r.values[:columns]) for r in rows]

    return replace(
        answer,
        labels=answer.labels[:columns],
        rows=cut(answer.rows),
        candidates=cut(answer.candidates),
        either=[_first(x, columns) for x in answer.either],
    )


def same(a: Any, b: Any) -> bool:
    """Exact values agree; only two floating-point results get a tolerance."""
    if isinstance(a, Loose):
        return any(same(x, b) for x in a.options)
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-6)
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


def _out_of_place(expected: Answer, before: tuple, after: tuple) -> bool:
    """D55: whether one row shown before another belongs after it."""
    for asked in expected.asked:
        a, b = before[asked.column], after[asked.column]
        first, second = asked_place(asked, a), asked_place(asked, b)
        if first == second:
            continue  # one value, at its digits where it is worked out in doubles (D72)
        floats = isinstance(a, float) and isinstance(b, float)
        if floats and math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9):
            return False  # one value but for its last bits: either may be first
        return second < first
    return False


def _ordered(expected: Answer, actual: list[tuple]) -> str | None:
    k = expected.keys
    if expected.order == "time" and expected.time_key is not None:
        seen = [r[expected.time_key] for r in actual if r[expected.time_key] is not None]
        if seen != sorted(seen, reverse=expected.descending):
            return "order: not in time order"
    if expected.order == "asked" and any(
        _out_of_place(expected, a, b) for a, b in itertools.pairwise(actual)
    ):
        return "order: not as asked"
    by = k + expected.ranked  # the measure the order is by (definition table order.asked)
    if expected.order == "rank" and by < len(expected.labels):
        # A place counted within a breakdown: each group's rows together, the groups in the
        # breakdown's order, the place's order within each (Answer.within).
        runs = [
            list(run)
            for _, run in itertools.groupby(actual, key=lambda r: within_place(expected, r))
        ]
        places = [within_place(expected, run[0]) for run in runs]
        if any(a >= b for a, b in itertools.pairwise(places)):
            return "order: not each group's rows together, in the breakdown's order"
        for run in runs:
            seen = [r[by] for r in run if isinstance(r[by], int | float | Decimal)]
            for a, b in itertools.pairwise(seen):
                if isinstance(a, float) and isinstance(b, float) and abs(a - b) <= 1e-9:
                    continue
                if expected.descending and a < b:
                    return "order: not highest first"
                if not expected.descending and a > b:
                    return "order: not lowest first"
    if expected.order == "bins" and expected.time_key is not None:
        ranks = [bin_rank(r[expected.time_key]) for r in actual]
        if any(a > b for a, b in itertools.pairwise(ranks)):
            return "order: not in the ranges' order"
    if expected.order == "labels" and expected.time_key is not None:
        place = {label: i for i, label in enumerate(expected.among)}
        ranks = [place.get(r[expected.time_key], len(place)) for r in actual]
        if any(a > b for a, b in itertools.pairwise(ranks)):
            return "order: not in the labels' order"
    if expected.order == "steps" and [r[0] for r in actual] != sorted(r[0] for r in actual):
        return "order: steps"
    return None
