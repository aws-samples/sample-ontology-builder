"""The tests' executor (trino_duckdb.py) answers as the live engine does: each probe of a
Trino-DuckDB difference our SQL can hit, a query on literal VALUES whose Athena answer
is recorded (conformance/trino.json), is answered the same by DuckDB through it. A probe
the executor does not close is one our SQL does not reach, said why, and the reaching is
checked where it can be (every division has a DOUBLE operand). With KNORIA_ATHENA=1 the
probes are asked of Athena again, so that a new engine version is a failing test.

A probe of SQL new to the compilers awaits its record (`awaiting`, what it checks, and
`defined`, the answer its definition gives, never Athena's): DuckDB is held to the
definition until then, and the KNORIA_ATHENA=1 run asks Athena, holds it to the definition
too and prints the answer to record as its `trino`. Athena's answers come from Athena."""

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
ANSWERED = {name: p for name, p in PROBES.items() if "trino" in p}
AWAITING = {name: p for name, p in PROBES.items() if "awaiting" in p}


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


def _expected(said: dict) -> dict:
    return {"error": True} if said.get("error") else {"rows": _answer(said["rows"])}


def test_each_probe_holds_athena_s_answer_or_awaits_it():
    """Never both, never neither: a probe's `trino` is Athena's own answer, recorded from
    Athena; one not yet asked holds the answer its definition gives instead."""
    for name, probe in PROBES.items():
        assert ("trino" in probe) != ("awaiting" in probe), name
        assert ("defined" in probe) == ("awaiting" in probe), name


@pytest.mark.parametrize("name", sorted(ANSWERED))
def test_the_executor_answers_each_probe_as_athena_did(name):
    probe = ANSWERED[name]
    expected = _expected(probe["trino"])
    got = _duckdb(probe["sql"])
    if "not_reached" in probe:
        # Not closed: our SQL does not write it (why), so it cannot differ in an answer.
        assert got != expected, f"{name} now agrees: take it out of not_reached"
        return
    assert got == expected


def test_the_executor_answers_each_probe_awaiting_athena_as_its_definition_says():
    """One test over them all, so that none awaiting is no skip (CI_SKIPS)."""
    wrong = []
    for name, probe in sorted(AWAITING.items()):
        got = _duckdb(probe["sql"])
        # Not closed (not_reached): our SQL does not write it, so it cannot differ in an answer.
        if (got == _expected(probe["defined"])) == ("not_reached" in probe):
            wrong.append(name)
    assert wrong == []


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


# The figures beside each group by its keys (definition table measure.overall: a group of
# no value meets the figures of no value): joined as the compilers join them (lower_nodes.
# same_keys, beside.*) and as they did until 2026-12-11, on IS NOT DISTINCT FROM alone
# (beside_null_safe.*, the tests' oracle), over the same rows. Of each case: its keys'
# types (as single._key_outputs declares a group key's), the groups' rows (an id, each key),
# the figures' rows (each key, a figure) and the side none of whose rows is kept, if any.
# Each key is written as text and read in its type, as a group key is cast to its type,
# so that a NaN, an infinity and a negative zero are written alike on both engines.
_WHOLE = (
    "(1, NULL), (2, '0'), (3, '1'), (4, '-1'), (5, '2')",
    "(NULL, 10), ('0', 20), ('1', 30), ('-1', 40)",
)
_FLOATING = (
    "(1, NULL), (2, '0'), (3, '-0'), (4, 'NaN'), (5, 'Infinity'), (6, '-Infinity'), "
    "(7, '1.5'), (8, 'NaN'), (9, '2.5')"
)
_WIDE = "99999999999999999999999999999999999.99"
BESIDE_ROWS: dict[str, tuple[tuple[str, ...], str, str, str]] = {
    "varchar": (
        ("VARCHAR",),
        "(1, NULL), (2, ''), (3, '∅'), (4, 'a'), (5, NULL), (6, 'a'), (7, 'b')",
        "(NULL, 10), ('', 20), ('∅', 30), ('a', 40), ('z', 50)",
        "",
    ),
    "bigint": (
        ("BIGINT",),
        "(1, NULL), (2, '0'), (3, '1'), (4, '-1'), (5, NULL), (6, '0'), "
        "(7, '9223372036854775807'), (8, '5')",
        "('0', 20), (NULL, 10), ('1', 30), ('-1', 40), ('9223372036854775807', 50), ('6', 60)",
        "",
    ),
    "integer": (("INTEGER",), *_WHOLE, ""),
    "smallint": (("SMALLINT",), *_WHOLE, ""),
    "tinyint": (("TINYINT",), *_WHOLE, ""),
    "decimal": (
        ("DECIMAL(10, 2)",),
        "(1, NULL), (2, '0.00'), (3, '1.50'), (4, '-1.25'), (5, '1.5'), (6, '-0.00'), (7, '2')",
        "(NULL, 10), ('0', 20), ('1.5', 30), ('-1.25', 40)",
        "",
    ),
    "decimal_wide": (
        ("DECIMAL(38, 2)",),
        f"(1, NULL), (2, '{_WIDE}'), (3, '-{_WIDE}'), (4, '0.01')",
        f"(NULL, 10), ('{_WIDE}', 20), ('-{_WIDE}', 30), ('0', 40)",
        "",
    ),
    # The figures' zero negative (GROUP BY keeps the first of -0 and 0 it reads), the REAL's
    # positive: a key of either sign meets both.
    "double": (
        ("DOUBLE",),
        _FLOATING,
        "(NULL, 10), ('-0', 20), ('NaN', 30), ('Infinity', 40), ('-Infinity', 50), "
        "('1.5', 60), ('9', 90)",
        "",
    ),
    "real": (
        ("REAL",),
        _FLOATING,
        "(NULL, 10), ('0', 20), ('NaN', 30), ('Infinity', 40), ('-Infinity', 50), "
        "('1.5', 60), ('9', 90)",
        "",
    ),
    "date": (
        ("DATE",),
        "(1, NULL), (2, '1970-01-01'), (3, '2026-07-01'), (4, NULL), (5, '2026-07-02')",
        "(NULL, 10), ('1970-01-01', 20), ('2026-07-01', 30)",
        "",
    ),
    "timestamp": (
        ("TIMESTAMP",),
        "(1, NULL), (2, '1970-01-01 00:00:00'), (3, '2026-07-01 10:00:00.123'), "
        "(4, '2026-07-01 10:00:00.124')",
        "(NULL, 10), ('1970-01-01 00:00:00', 20), ('2026-07-01 10:00:00.123', 30)",
        "",
    ),
    "boolean": (
        ("BOOLEAN",),
        "(1, NULL), (2, 'false'), (3, 'true'), (4, NULL), (5, 'false')",
        "(NULL, 10), ('false', 20)",
        "",
    ),
    "composite": (
        ("VARCHAR", "BIGINT"),
        "(1, NULL, '0'), (2, '', NULL), (3, NULL, NULL), (4, '', '0'), (5, 'a', NULL), "
        "(6, NULL, '0'), (7, '∅', '0')",
        "(NULL, '0', 10), ('', NULL, 20), (NULL, NULL, 30), ('', '0', 40), ('a', '1', 50), "
        "('∅', NULL, 60)",
        "",
    ),
    "no_figures": (("VARCHAR",), "(1, NULL), (2, 'a')", "('a', 10)", "figures"),
    "no_groups": (("VARCHAR",), "(1, 'a')", "(NULL, 10), ('a', 20)", "groups"),
}


def _beside_probe(case: str, on) -> str:
    """A case's groups LEFT JOINed to its figures `on` the keys (name, type), each group's
    id and the figure it met, ordered."""
    types, groups, figures, empty = BESIDE_ROWS[case]
    keys = [f"k{n}" for n in range(len(types))]
    typed = ", ".join(f"CAST({k} AS {t}) AS {k}" for k, t in zip(keys, types, strict=True))
    left = f"SELECT i, {typed} FROM (VALUES {groups}) AS v(i, {', '.join(keys)})"
    right = f"SELECT {typed}, y FROM (VALUES {figures}) AS w({', '.join(keys)}, y)"
    left += " WHERE i < 0" if empty == "groups" else ""
    right += " WHERE y < 0" if empty == "figures" else ""
    met = on(list(zip(keys, types, strict=True))).sql("trino")
    return f"SELECT l.i, r.y FROM ({left}) AS l LEFT JOIN ({right}) AS r ON {met} ORDER BY l.i, r.y"


def beside_probes() -> dict[str, str]:
    """Every beside probe's SQL by its name: the join as the compilers write it (beside.*)
    and IS NOT DISTINCT FROM alone (beside_null_safe.*)."""
    from core.query.plan.lower_nodes import same_keys
    from core.sqltree import all_of
    from core.sqltree import column as col

    def null_safe(keys: list[tuple[str, str]]) -> exp.Expr | None:
        return all_of([exp.NullSafeEQ(this=col("l", k), expression=col("r", k)) for k, _ in keys])

    probes = {}
    for case in BESIDE_ROWS:
        probes[f"beside.{case}"] = _beside_probe(case, lambda keys: same_keys("l", "r", keys))
        probes[f"beside_null_safe.{case}"] = _beside_probe(case, null_safe)
    return probes


def test_the_beside_probes_ask_the_join_the_compilers_write():
    """Definition table measure.overall: each beside probe is the compilers' own join of a
    group's figures (lower_nodes.same_keys: beside.*), a key of each type a group key is
    written in, NULL, its type's zero beside it ('', 0, 1970-01-01, FALSE), '∅', a NaN, both
    infinities and both zeros of a REAL and a DOUBLE, the widest DECIMAL, two keys partly
    NULL, a group's rows met twice, a group and a figure met by none and an empty side;
    and the form it replaced on 2026-12-11 over the same rows (beside_null_safe.*)."""
    written = {name: p["sql"] for name, p in PROBES.items() if name.startswith("beside")}
    assert written == beside_probes()
    assert len(written) == 2 * len(BESIDE_ROWS)


def test_each_beside_probe_meets_the_rows_its_null_safe_twin_meets():
    """The join the compilers write meets each group's figures as IS NOT DISTINCT FROM alone
    meets them, on Athena (its recorded answers): the same rows, each as often."""
    for case in BESIDE_ROWS:
        twins = [PROBES[f"{form}.{case}"] for form in ("beside", "beside_null_safe")]
        said = [_expected(p.get("trino") or p["defined"])["rows"] for p in twins]
        new, old = (sorted(map(tuple, rows), key=repr) for rows in said)
        assert new == old, case
        # Not vacuous: a group met (but where a side is empty), and one met by none.
        empty = BESIDE_ROWS[case][3]
        assert any(y is not None for _, y in new) == (not empty), case
        assert any(y is None for _, y in new) == (empty != "groups"), case


def test_the_beside_probes_are_bound_to_their_recording():
    """Recorded from Athena on 2026-12-11 (the KNORIA_ATHENA=1 run of 7eb9cf87c), one query
    a probe: every beside probe, its SQL the one asked (the digest of each probe's, in the
    order of the recording, a line each), on literal VALUES alone, nothing scanned."""
    batch = next(
        item for item in RECORDED["additional_recordings"] if item["id"] == "beside-hash-2026-12-11"
    )
    probes = [PROBES[name] for name in batch["probes"]]
    sql = "\n".join(p["sql"] for p in probes)
    assert hashlib.sha256(sql.encode()).hexdigest() == batch["sql_sha256"]
    assert batch["literal_values_only"] and batch["data_scanned_bytes"] == 0
    assert batch["query_executions"] == len(probes)
    assert sorted(batch["probes"]) == sorted(beside_probes())
    for probe in probes:
        assert probe["recording"] == batch["id"]
        assert not list(sqlglot.parse_one(probe["sql"], read="trino").find_all(exp.Table))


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
    """Read-only, literal VALUES through the deployed worker's source query (scans nothing).
    Every probe is asked before any is failed; of a probe awaiting its record, Athena's
    answer is printed, `record <name>: <its trino>` (pytest -s shows it on a pass)."""
    sys.path.insert(0, str(HERE.parents[2] / "scripts"))
    from gold_derive import Warehouse

    project, source = os.environ["KNORIA_ATHENA_PROJECT"], os.environ["KNORIA_ATHENA_SOURCE"]
    warehouse = Warehouse(project, source, 1.0)
    differing = []
    for name, probe in PROBES.items():
        found = warehouse.run(probe["sql"])
        got = {"error": True} if isinstance(found, str) else {"rows": _answer(found.rows)}
        if "awaiting" in probe:
            # Athena's answer, to record as the probe's `trino` (rows as Athena wrote them).
            said = {"error": True} if isinstance(found, str) else {"rows": found.rows}
            print(f"record {name}: {json.dumps(said, ensure_ascii=False)}")
        if got != _expected(probe.get("trino") or probe["defined"]):
            differing.append(name)
    assert differing == []
