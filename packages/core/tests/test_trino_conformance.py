"""The tests' executor (trino_duckdb.py) answers as the live engine does: each probe of a
Trino-DuckDB difference our SQL can hit, a query on literal VALUES whose Athena answer
is recorded (conformance/trino.json), is answered the same by DuckDB through it. A probe
the executor does not close is one our SQL does not reach, said why, and the reaching is
checked where it can be (every division has a DOUBLE operand). With KNORIA_ATHENA=1 the
probes are asked of Athena again, so that a new engine version is a failing test."""

import json
import os
import sys
from datetime import date
from pathlib import Path

import duckdb
import pytest
import sqlglot
from sqlglot import exp
from trino_duckdb import to_duckdb

HERE = Path(__file__).parent
RECORDED = json.loads((HERE / "conformance" / "trino.json").read_text(encoding="utf-8"))
PROBES = {p["name"]: p for p in RECORDED["probes"]}


def _one(value) -> object:
    """A value as both engines print it, compared alike (true/True, Infinity/inf, a date
    and its midnight timestamp, a number and its float)."""
    if value is None:
        return None
    said = str(value).strip().replace("'", "").replace("None", "null")
    said = {"True": "true", "False": "false", "inf": "Infinity"}.get(said, said)
    if len(said) == 19 and said.endswith(" 00:00:00"):
        said = said[:10]
    try:
        return float(said)
    except ValueError:
        return said


def _answer(rows) -> list[list]:
    return [[_one(v) for v in row] for row in rows]


def _duckdb(sql: str) -> dict:
    try:
        rows = duckdb.connect().execute(to_duckdb(sql)).fetchall()
    except duckdb.Error:
        return {"error": True}
    return {"rows": _answer(rows)}


@pytest.mark.parametrize("name", sorted(PROBES))
def test_the_executor_answers_each_probe_as_athena_did(name):
    probe = PROBES[name]
    trino = probe["trino"]
    expected = {"error": True} if trino.get("error") else {"rows": _answer(trino["rows"])}
    got = _duckdb(probe["sql"])
    if "not_reached" in probe:
        # Not closed: our SQL does not write it (why), so it cannot differ in an answer.
        assert got != expected, f"{name} now agrees: take it out of not_reached"
        return
    assert got == expected


def test_every_division_the_compilers_write_has_a_double_operand():
    """Trino divides integers into an integer, DuckDB into a fraction: not closed by the
    executor, so never written. Over generated questions on both compilers."""
    sys.path.insert(0, str(HERE))
    from oracle.generator import SHAPES, RandomChooser, example, over_example, shaped_example

    from knoria_core.query.compiler import compile_spec
    from knoria_core.query.plan import compile_plan

    def doubled(e: exp.Expression) -> bool:
        return any(
            isinstance(c, exp.Cast) and c.to.this == exp.DataType.Type.DOUBLE for c in e.walk()
        )

    def written(ex) -> list[str]:
        found = []
        for compile_it in (
            lambda: compile_spec(ex.world.snapshot, ex.spec).sql,
            lambda: compile_plan(ex.world.snapshot, ex.spec, today_is=date(2026, 9, 27)).sql,
        ):
            try:
                found.append(compile_it())
            except Exception:
                continue
        return found

    divisions = 0
    for i in range(150):
        kind = SHAPES[i % len(SHAPES)]
        drawn = [example(RandomChooser(i)), shaped_example(RandomChooser(i), kind)]
        for ex in [*drawn, over_example(RandomChooser(i))]:
            for sql in written(ex):
                for d in sqlglot.parse_one(sql, read="trino").find_all(exp.Div):
                    divisions += 1
                    assert doubled(d.this) or doubled(d.expression), d.sql("trino")
    assert divisions > 0


@pytest.mark.network
@pytest.mark.skipif(
    os.environ.get("KNORIA_ATHENA") != "1", reason="Athena runs with KNORIA_ATHENA=1"
)
def test_athena_still_answers_each_probe_as_recorded():
    """Read-only, literal VALUES through the deployed worker's source query (scans nothing)."""
    sys.path.insert(0, str(HERE.parents[2] / "scripts"))
    from gold_derive import Warehouse

    project, source = os.environ["KNORIA_ATHENA_PROJECT"], os.environ["KNORIA_ATHENA_SOURCE"]
    warehouse = Warehouse(project, source, 1.0)
    for name, probe in PROBES.items():
        found = warehouse.run(probe["sql"])
        got = {"error": True} if isinstance(found, str) else {"rows": _answer(found.rows)}
        trino = probe["trino"]
        expected = {"error": True} if trino.get("error") else {"rows": _answer(trino["rows"])}
        assert got == expected, name
