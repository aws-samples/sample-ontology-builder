"""The tests' executor (trino_duckdb.py) answers as the live engine does: each probe of a
Trino-DuckDB difference our SQL can hit, a query on literal VALUES whose Athena answer
is recorded (conformance/trino.json), is answered the same by DuckDB through it. A probe
the executor does not close is one our SQL does not reach, said why, and the reaching is
checked where it can be (every division has a DOUBLE operand). With KNORIA_ATHENA=1 the
probes are asked of Athena again, so that a new engine version is a failing test."""

import hashlib
import json
import os
import sys
from datetime import date
from pathlib import Path

import duckdb
import pytest
import sqlglot
from sqlglot import exp
from test_query_semantics import compiled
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


def test_decimal_average_probes_are_bound_to_the_one_values_capture():
    batch = next(
        item
        for item in RECORDED["additional_recordings"]
        if item["id"] == "decimal-average-2026-11-08"
    )
    probes = [PROBES[name] for name in batch["probes"]]
    sql = "\nUNION ALL\n".join(
        f"SELECT '{p['name']}' AS probe, CAST(v AS VARCHAR) AS value, typeof(v) AS kind "
        f"FROM ({p['sql'].replace(' FROM ', ' AS v FROM ', 1)}) AS result"
        for p in probes
    )
    assert hashlib.sha256(sql.encode()).hexdigest() == batch["sql_sha256"]
    assert batch["literal_values_only"] and batch["query_executions"] == 1
    assert batch["data_scanned_bytes"] == 0
    assert not list(sqlglot.parse_one(sql, read="trino").find_all(exp.Table))
    assert len(probes) == 21


def test_exact_number_probes_are_bound_to_their_capture_and_to_the_rounding_written():
    """The recorded roundings are the ones query/exact_numbers.py writes (decimal_round)."""
    from core.query.exact_numbers import decimal_round

    batch = next(
        item
        for item in RECORDED["additional_recordings"]
        if item["id"] == "exact-numbers-2026-12-04"
    )
    probes = [PROBES[name] for name in batch["probes"]]
    sql = "\nUNION ALL\n".join(
        f"SELECT '{p['name']}' AS probe, CAST(v AS VARCHAR) AS value, typeof(v) AS kind "
        f"FROM ({p['sql'].replace(' FROM ', ' AS v FROM ', 1)}) AS result"
        for p in probes
    )
    assert hashlib.sha256(sql.encode()).hexdigest() == batch["sql_sha256"]
    assert batch["literal_values_only"] and batch["data_scanned_bytes"] == 0
    assert not list(sqlglot.parse_one(sql, read="trino").find_all(exp.Table))
    for places in (0, 2):
        written = decimal_round(exp.column("x"), places).sql("trino")
        assert any(written in p["sql"] for p in probes)


@pytest.mark.parametrize("name", sorted(n for n in PROBES if n.endswith(".input_double")))
def test_decimal_average_input_conversion_keeps_the_native_double_result(name):
    probe = PROBES[name]
    assert probe["trino"]["output_type"] == "double"
    assert "not_reached" not in probe
    average = sqlglot.parse_one(probe["sql"], read="trino").find(exp.Avg)
    assert average is not None and isinstance(average.this, exp.Cast)
    assert average.this.to.this == exp.DataType.Type.DOUBLE
    with duckdb.connect() as connection:
        result = connection.execute(to_duckdb(probe["sql"]))
        assert str(result.description[0][1]) == "DOUBLE"
        assert _answer(result.fetchall()) == _answer(probe["trino"]["rows"])


def test_every_division_the_compilers_write_has_a_double_operand():
    """Trino divides integers into an integer, DuckDB into a fraction: not closed by the
    executor, so never written. Over generated questions."""
    sys.path.insert(0, str(HERE))
    from oracle.generator import SHAPES, RandomChooser, example, over_example, shaped_example

    from core.query.plan import compile_plan

    def doubled(e: exp.Expression) -> bool:
        return any(
            isinstance(c, exp.Cast) and c.to.this == exp.DataType.Type.DOUBLE for c in e.walk()
        )

    def written(ex) -> list[str]:
        found = []
        for compile_it in (
            lambda: compiled(ex.world.snapshot, ex.spec).sql,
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
