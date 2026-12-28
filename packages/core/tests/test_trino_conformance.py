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
import math
import os
import re
import sys
from datetime import date, datetime, time
from decimal import Decimal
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
    "time": (
        ("TIME",),
        "(1, NULL), (2, '00:00:00'), (3, '10:00:00.123'), (4, NULL), (5, '10:00:00.124')",
        "(NULL, 10), ('00:00:00', 20), ('10:00:00.123', 30)",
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

    def joined(keys: list[tuple[str, str]]) -> exp.Expr:
        return same_keys([(col("l", k), col("r", k), t) for k, t in keys])

    probes = {}
    for case in BESIDE_ROWS:
        probes[f"beside.{case}"] = _beside_probe(case, joined)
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


MET_RECORDING = "met-null-key-2026-12-11"


def _bound(ids: tuple[str, ...], prefix: str) -> list[str]:
    """The probes named `prefix`... that the recordings `ids` hold, each recording bound to
    the probes it asked: their SQL the one asked (the digest of each probe's, in the order
    of the recording, a line each), one query a probe, literal VALUES alone, nothing
    scanned."""
    held = []
    for batch in RECORDED["additional_recordings"]:
        if batch["id"] not in ids:
            continue
        probes = [PROBES[name] for name in batch["probes"]]
        sql = "\n".join(p["sql"] for p in probes)
        assert hashlib.sha256(sql.encode()).hexdigest() == batch["sql_sha256"]
        assert batch["literal_values_only"] and batch["data_scanned_bytes"] == 0
        assert batch["query_executions"] == len(probes)
        for probe in probes:
            assert probe["recording"] == batch["id"]
            assert not list(sqlglot.parse_one(probe["sql"], read="trino").find_all(exp.Table))
        held += [name for name in batch["probes"] if name.startswith(prefix)]
    return held


def test_the_beside_probes_are_bound_to_their_recording():
    """Recorded from Athena on 2026-12-11: the beside probes of each key type but TIME by the
    KNORIA_ATHENA=1 run of 7eb9cf87c (beside-hash-2026-12-11), TIME's (of a zero of its own
    since) with the met probes; a probe new since awaits its record."""
    held = _bound(("beside-hash-2026-12-11", MET_RECORDING), "beside")
    waiting = [name for name in AWAITING if name.startswith("beside")]
    assert sorted(held + waiting) == sorted(beside_probes())


# The groups of the parts of a drill-across met on their keys (D12: each figure's rows
# grouped on their own, the groups met; a group of no value meets the group of no value of
# another part, no other): FULL OUTER JOINed as the compilers join them (lower_nodes._met,
# same_keys: met.*) and as they did until 2026-12-11, on each key's text, no value written
# '∅' (met_sentinel.*), over the same groups. Of each case: its keys' types, each part's
# groups (an id, each key; a key once in a part, as a part is grouped by them; an ARRAY's
# written in its type) and how the old join met them: as defined, crossed (no value and
# '∅' one text, each met by both), split (-0 and 0 written apart) or failed (Trino casts no
# ARRAY to text).
MET_ROWS: dict[str, tuple[tuple[str, ...], tuple[str, ...], str]] = {
    "varchar": (
        ("VARCHAR",),
        ("(1, NULL), (2, '∅'), (3, ''), (4, 'a')", "(10, NULL), (20, '∅'), (30, 'b')"),
        "crossed",
    ),
    # No value and the zero it is put at, a part's each: one bucket of the hash, met by none.
    "varchar_apart": (("VARCHAR",), ("(1, NULL), (2, 'a')", "(10, ''), (20, 'a')"), "as defined"),
    "double": (
        ("DOUBLE",),
        (
            "(1, NULL), (2, 'NaN'), (3, '-0'), (4, '1.5'), (5, 'Infinity')",
            "(10, NULL), (20, 'NaN'), (30, '0'), (40, '2.5'), (50, '-Infinity')",
        ),
        "split",
    ),
    "real": (
        ("REAL",),
        (
            "(1, NULL), (2, 'NaN'), (3, '0'), (4, 'Infinity')",
            "(10, NULL), (20, 'NaN'), (30, '-0'), (40, '-Infinity')",
        ),
        "split",
    ),
    "bigint": (
        ("BIGINT",),
        ("(1, NULL), (2, '0'), (3, '9223372036854775807')", "(10, NULL), (20, '0'), (30, '-1')"),
        "as defined",
    ),
    "decimal": (
        ("DECIMAL(10, 2)",),
        ("(1, NULL), (2, '0.00'), (3, '1.50'), (4, '-1.25')", "(10, NULL), (20, '0'), (30, '1.5')"),
        "as defined",
    ),
    "date": (
        ("DATE",),
        ("(1, NULL), (2, '1970-01-01')", "(10, NULL), (20, '1970-01-01'), (30, '2026-07-01')"),
        "as defined",
    ),
    "timestamp": (
        ("TIMESTAMP",),
        (
            "(1, NULL), (2, '1970-01-01 00:00:00')",
            "(10, '1970-01-01 00:00:00'), (20, '2026-07-01 10:00:00.123')",
        ),
        "as defined",
    ),
    "time": (
        ("TIME",),
        (
            "(1, NULL), (2, '00:00:00'), (3, '10:00:00.123')",
            "(10, NULL), (20, '00:00:00'), (30, '10:00:00.124')",
        ),
        "as defined",
    ),
    "boolean": (
        ("BOOLEAN",),
        ("(1, NULL), (2, 'false')", "(10, 'false'), (20, 'true')"),
        "as defined",
    ),
    "composite": (
        ("VARCHAR", "BIGINT"),
        (
            "(1, NULL, '0'), (2, '', NULL), (3, NULL, NULL), (4, '∅', '0')",
            "(10, NULL, '0'), (20, '', '0'), (30, NULL, NULL), (40, '∅', NULL)",
        ),
        "crossed",
    ),
    # The third part met on the key of the first two's group (the first's, else the second's).
    "three": (
        ("VARCHAR",),
        ("(1, NULL), (2, 'x')", "(10, '∅'), (20, 'x')", "(100, NULL), (200, '∅'), (300, 'x')"),
        "crossed",
    ),
    "array": (
        ("ARRAY(VARCHAR)",),
        (
            "(1, NULL), (2, ARRAY['a']), (3, ARRAY[NULL])",
            "(10, NULL), (20, ARRAY['a']), (30, ARRAY[NULL]), (40, ARRAY['b'])",
        ),
        "failed",
    ),
}


def _met_probe(case: str, on) -> str:
    """A case's parts FULL OUTER JOINed `on` their keys (each key's two sides and type), each
    part after those before it on the key their group holds (the first's, else the next's,
    as _met writes it): the id of each part's group met, ordered."""
    from core.sqltree import column as col

    types, parts, _ = MET_ROWS[case]
    keys = [f"k{n}" for n in range(len(types))]
    typed = ", ".join(f"CAST({k} AS {t}) AS {k}" for k, t in zip(keys, types, strict=True))
    aliases = [f"p{n}" for n in range(len(parts))]

    def part(n: int) -> str:
        return f"(SELECT i, {typed} FROM (VALUES {parts[n]}) AS v(i, {', '.join(keys)})) AS p{n}"

    def held(key: str, upto: int) -> exp.Expr:
        values = [col(a, key) for a in aliases[:upto]]
        return values[0] if upto == 1 else exp.Coalesce(this=values[0], expressions=values[1:])

    sql = f"SELECT {', '.join(f'p{n}.i AS i{n}' for n in range(len(parts)))} FROM {part(0)}"
    for n in range(1, len(parts)):
        sides = [(held(k, n), col(aliases[n], k), t) for k, t in zip(keys, types, strict=True)]
        sql += f" FULL OUTER JOIN {part(n)} ON {on(sides).sql('trino')}"
    return sql + " ORDER BY " + ", ".join(f"i{n}" for n in range(len(parts)))


def met_probes() -> dict[str, str]:
    """Every met probe's SQL by its name: the parts joined as the compilers join them
    (met.*) and on each key's text, no value written '∅' (met_sentinel.*)."""
    from core.query.plan.lower_nodes import same_keys
    from core.sqltree import all_of, cast, string

    def text(key: exp.Expr) -> exp.Expr:
        return exp.Coalesce(this=cast(key, "VARCHAR"), expressions=[string("∅")])

    def sentinel(sides: list[tuple[exp.Expr, exp.Expr, str]]) -> exp.Expr | None:
        return all_of(
            [exp.EQ(this=text(mine), expression=text(theirs)) for mine, theirs, _ in sides]
        )

    probes = {}
    for case in MET_ROWS:
        probes[f"met.{case}"] = _met_probe(case, same_keys)
        probes[f"met_sentinel.{case}"] = _met_probe(case, sentinel)
    return probes


def _met_key(text: str, kind: str) -> object:
    """A key as a case's VALUES write it, read in its type: NaN, an infinity and -0 a float,
    a DECIMAL its number, an ARRAY its elements."""
    if text == "NULL":
        return None
    if kind.startswith("ARRAY"):
        return tuple(None if e == "NULL" else e[1:-1] for e in re.findall(r"NULL|'[^']*'", text))
    if text.startswith("'"):
        text = text[1:-1]
    if kind in ("DOUBLE", "REAL"):
        return float(text)
    if kind.startswith("DECIMAL"):
        return Decimal(text)
    if kind in ("BIGINT", "INTEGER"):
        return int(text)
    if kind == "DATE":
        return date.fromisoformat(text)
    if kind == "TIMESTAMP":
        return datetime.fromisoformat(text)
    if kind == "TIME":
        return time.fromisoformat(text)
    if kind == "BOOLEAN":
        return text == "true"
    return text


def _met_groups(literal: str, types: tuple[str, ...]) -> list[tuple[int, list]]:
    """A part's groups from its VALUES: each its id and its keys."""
    found = []
    for inner in re.findall(r"\(([^()]*)\)", literal):
        items = re.findall(r"NULL|ARRAY\[[^\]]*\]|'[^']*'|-?\d+", inner)
        found.append(
            (int(items[0]), [_met_key(t, k) for t, k in zip(items[1:], types, strict=True)])
        )
    return found


def _not_distinct(a: object, b: object) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
        return True
    return a == b


def met_defined(case: str) -> list[list]:
    """The groups of a case's parts met as D12 meets them: a part's group with the group of
    the parts before whose every key is not distinct from its own (NULL only NULL, a NaN a
    NaN, -0 0), at most one (a key once in a part); each part's id of the group met."""
    types, parts, _ = MET_ROWS[case]
    met: list[tuple[list, list]] = []  # each group met so far: its parts' ids, its keys
    for n, literal in enumerate(parts):
        groups, taken = _met_groups(literal, types), set()
        out = []
        for ids, keys in met:
            found = [g for g in groups if all(map(_not_distinct, keys, g[1], strict=True))]
            assert len(found) <= 1, case
            taken |= {g[0] for g in found}
            out.append(([*ids, found[0][0] if found else None], keys))
        out += [([None] * n + [i], keys) for i, keys in groups if i not in taken]
        met = out
    rows = sorted((ids for ids, _ in met), key=lambda r: [(i is None, i or 0) for i in r])
    return [[None if i is None else str(i) for i in r] for r in rows]


def test_the_met_probes_ask_the_join_the_compilers_write():
    """D12: each met probe is the compilers' own FULL OUTER JOIN of a drill-across's parts
    (lower_nodes._met, same_keys: met.*), a key of each type a group key is written in, NULL
    beside its type's zero ('', 0, 1970-01-01, FALSE) and '∅', a NaN, both infinities and
    both zeros of a REAL and a DOUBLE, a DECIMAL written in two scales, two keys partly NULL,
    three parts, an ARRAY; and the join it replaced on 2026-12-11 (met_sentinel.*)."""
    written = {name: p["sql"] for name, p in PROBES.items() if name.startswith("met")}
    assert written == met_probes()
    assert len(written) == 2 * len(MET_ROWS)


def test_each_met_probe_meets_the_groups_the_definition_meets():
    """On Athena (its recorded answers), the parts' groups met as the compilers join them
    are those D12 meets, each once; the old join's are too where it met them as defined,
    and not where it crossed no value with '∅' or split -0 from 0; on an ARRAY it failed."""
    for case, (_, parts, old) in MET_ROWS.items():
        new, before = (PROBES[f"{form}.{case}"] for form in ("met", "met_sentinel"))
        assert _expected(new.get("trino") or new["defined"]) == {"rows": _answer(met_defined(case))}
        said = _expected(before.get("trino") or before["defined"])
        if old == "failed":
            assert said == {"error": True}, case
            continue
        assert (said["rows"] == _answer(met_defined(case))) == (old == "as defined"), case
        # Not vacuous: a group met by all the parts, and one met by none.
        rows = met_defined(case)
        assert any(None not in r for r in rows) and any(None in r for r in rows), case
        assert len(rows[0]) == len(parts), case


def test_the_met_probes_are_bound_to_their_recording():
    """Recorded from Athena on 2026-12-11 (met-null-key-2026-12-11, the KNORIA_ATHENA=1 run
    of d6c3769c8, the TIME beside probes with them), one query a probe; a probe new since
    awaits its record."""
    held = _bound((MET_RECORDING,), "met")
    waiting = [name for name in AWAITING if name.startswith("met")]
    assert sorted(held + waiting) == sorted(met_probes())


# The time from one moment of a row to another (definition table expression.elapsed): of each
# case, the times asked, each its two moments (START and END, what they are chosen from, or
# back from END to START), its unit and whether whole units alone are counted. Ninety minutes,
# thirty seconds and a half, over midnight; a third moment the row has none of. LATER is 13
# months from START by their dates, and not yet by the clock; two days end a month of 31 days
# and a February.
START, END, NONE, LATER = "opened_at", "finished_at", "redone_at", "promised_at"
OF_JANUARY, OF_FEBRUARY = "due_on", "since"
MOMENTS_AT = {
    START: datetime(2026, 7, 1, 23, 50),
    END: datetime(2026, 7, 2, 1, 20, 30, 500_000),
    NONE: None,
    LATER: datetime(2027, 8, 1, 0, 10),
    OF_JANUARY: date(2026, 1, 31),
    OF_FEBRUARY: date(2025, 2, 28),
}
# The months and the years that are over from one of them, or a day, to another, by hand.
MONTHS: list[tuple[object, object, str, float | None]] = [
    (START, LATER, "month", 13),
    (START, LATER, "year", 1),
    (LATER, START, "month", -13),
    (START, END, "month", 0),
    (OF_JANUARY, date(2026, 2, 27), "month", 0),
    (OF_JANUARY, date(2026, 2, 28), "month", 1),
    (OF_JANUARY, date(2026, 3, 30), "month", 1),
    (OF_JANUARY, date(2026, 3, 31), "month", 2),
    (date(2026, 2, 28), OF_JANUARY, "month", -1),
    (OF_FEBRUARY, date(2025, 3, 28), "month", 1),
    (date(2024, 2, 29), OF_FEBRUARY, "month", 12),
    (date(2024, 2, 29), OF_FEBRUARY, "year", 1),
    (OF_FEBRUARY, date(2024, 2, 29), "year", -1),
    (date(2023, 1, 31), OF_JANUARY, "year", 3),
    (date(2023, 2, 1), OF_JANUARY, "year", 2),
    (OF_JANUARY, NONE, "month", None),
]
ELAPSED: dict[str, list[tuple[object, object, str, bool]]] = {
    "clock": [(START, END, unit, False) for unit in ("hour", "minute", "second")],
    "clock_back": [(END, START, unit, False) for unit in ("hour", "minute", "second")],
    "whole": [(START, END, unit, True) for unit in ("hour", "minute", "second")],
    "whole_back": [(END, START, unit, True) for unit in ("hour", "minute", "second")],
    "days": [(START, END, "day", False), (END, START, "day", False)],
    "chosen": [
        (START, {kind: [END, other]}, "minute", False)
        for kind in ("first_of", "latest_of", "earliest_of")
        for other in (START, NONE)
    ]
    + [(START, {"first_of": [NONE, END]}, "minute", False)],
    "months": [(start, end, unit, False) for start, end, unit, _ in MONTHS],
}


def elapsed_probes() -> dict[str, str]:
    """Every elapsed probe's SQL by its name: each time as the plan writes it for a row, the
    row's moments in the place of its columns."""
    from test_plan_elapsed import KNOWN, between, figure, spec, when

    from core.query.plan import compile_plan

    def moment(m: object) -> dict:
        if isinstance(m, dict):
            return {kind: [moment(x) for x in among] for kind, among in m.items()}
        if isinstance(m, date):
            return {"day": m.isoformat()}
        return when(str(m), *(["fix.shops"] if m == OF_FEBRUARY else []))

    def held(node: exp.Expression) -> exp.Expression:
        if not isinstance(node, exp.Column):
            return node
        at = MOMENTS_AT[node.name]
        if at is not None and not isinstance(at, datetime):
            return sqlglot.parse_one(f"CAST('{at.isoformat()}' AS DATE)", read="trino")
        said = "NULL" if at is None else f"'{at.isoformat(' ', 'milliseconds')}'"
        return sqlglot.parse_one(f"CAST({said} AS TIMESTAMP)", read="trino")

    probes = {}
    for case, times in ELAPSED.items():
        written = []
        for start, end, unit, whole in times:
            asked = between(moment(start), moment(end), unit, whole=whole)
            sql = compile_plan(KNOWN, spec(figure(asked)), today_is=date(2026, 7, 31)).sql
            most = sqlglot.parse_one(sql, read="trino").find(exp.Max)
            assert most is not None
            written.append(most.this.transform(held).sql("trino"))
        probes[f"elapsed.{case}"] = "SELECT " + ", ".join(written)
    return probes


def elapsed_defined(case: str) -> list[object]:
    """The times of a case by their definition: days between the two dates, else what the
    clock ran in the unit, below zero where the end is first, its whole units toward zero; of
    a moment that is none, none (the latest and the earliest of two are none where one is);
    months and years as they are written above."""
    if case == "months":
        return [None if n is None else float(n) for *_, n in MONTHS]

    def at(m: object) -> datetime | None:
        if not isinstance(m, dict):
            return MOMENTS_AT[str(m)]
        [(kind, among)] = m.items()
        each = [at(x) for x in among]
        if kind == "first_of":
            return next((x for x in each if x is not None), None)
        known = [x for x in each if x is not None]
        if len(known) < len(each):
            return None
        return max(known) if kind == "latest_of" else min(known)

    found: list[object] = []
    for start, end, unit, whole in ELAPSED[case]:
        a, b = at(start), at(end)
        if a is None or b is None:
            found.append(None)
        elif unit == "day":
            found.append(float((b.date() - a.date()).days))
        else:
            ran = (b - a).total_seconds() / {"hour": 3600, "minute": 60, "second": 1}[unit]
            found.append(float(math.trunc(ran)) if whole else ran)
    return found


def test_the_elapsed_probes_ask_the_times_the_plan_writes():
    """Definition table expression.elapsed: each elapsed probe is the plan's own time between
    two moments of a row, by the clock and in whole units, forward and back, in days, and to
    one of several moments, one of them none; and its answer the one its definition gives."""
    written = {name: p["sql"] for name, p in PROBES.items() if name.startswith("elapsed.")}
    assert written == elapsed_probes()
    for case in ELAPSED:
        probe = PROBES[f"elapsed.{case}"]
        assert _expected(probe.get("trino") or probe["defined"]) == {
            "rows": [elapsed_defined(case)]
        }, case


# A number of a row brought to a multiple of a unit (definition table expression.rounded): of
# each case the unit, and the numbers as a column of the kind holds them, each brought down, up
# and to the nearer. Half of one, as much below zero, a DOUBLE just short of a number and one
# just past it (200 * 0.29, 50 * 1.1), one already there, none, and one no decimal holds;
# the largest of 15 digits a DECIMAL(38, 12) holds, and the first past it.
KINDS = {"weight": "DOUBLE", "price": "DECIMAL(12, 3)"}
ROUNDED: dict[str, tuple[float, str, list[str | None]]] = {
    "whole_of_double": (
        1,
        "weight",
        ["1234.5", "-1234.5", "57.99999999999999", "55.00000000000001", "1200", None, "1E27"],
    ),
    "most_of_double": (1, "weight", ["9.99999999999999E25", "-9.99999999999999E25", "1E26"]),
    "whole_of_decimal": (1, "price", ["1234.500", "-1234.500", "0.005", "1200.000", None]),
    "ten_of_double": (10, "weight", ["1235", "-1235", "1234.999", "1200"]),
    "ten_of_decimal": (10, "price", ["1235.000", "-1235.000", "1234.999", "1200.000"]),
    "hundredth_of_double": (0.01, "weight", ["1.005", "-1.005", "0.30000000000000004"]),
    "hundredth_of_decimal": (0.01, "price", ["1.005", "-1.005", "0.300"]),
    "fifteen_of_double": (15, "weight", ["1237.5", "-1237.5", "1200", "14.999"]),
    "fifteen_of_decimal": (15, "price", ["1237.500", "-1237.500", "1200.000", "14.999"]),
}


def _brought() -> dict[str, list[dict]]:
    """Each rounded case's expressions, as a spec writes them, in the order asked."""
    from test_plan_rounded import col, rounded

    return {
        case: [rounded(col(name), way, unit) for _ in held for way in ("down", "up", "nearest")]
        for case, (unit, name, held) in ROUNDED.items()
    }


def rounded_probes() -> dict[str, str]:
    """Every rounded probe's SQL by its name: each number as the plan writes it for a row,
    what the row holds in the place of its column."""
    from test_plan_rounded import KNOWN, figure, spec

    from core.query.plan import compile_plan

    probes = {}
    for case, asked in _brought().items():
        _, name, held = ROUNDED[case]
        written = []
        for e, value in zip(asked, [v for v in held for _ in range(3)], strict=True):
            said = "NULL" if value is None else f"'{value}'"
            is_ = sqlglot.parse_one(f"CAST({said} AS {KINDS[name]})", read="trino")
            sql = compile_plan(KNOWN, spec(figure(e)), today_is=date(2026, 7, 31)).sql
            most = sqlglot.parse_one(sql, read="trino").find(exp.Max)
            assert most is not None
            at = most.this.transform(
                lambda node, is_=is_: is_.copy() if isinstance(node, exp.Column) else node
            )
            written.append(at.sql("trino"))
        probes[f"rounded.{case}"] = "SELECT " + ", ".join(written)
    return probes


def rounded_defined(case: str) -> list[object]:
    """The numbers of a case by their definition, as the interpreter works them out (D53)."""
    sys.path.insert(0, str(HERE))
    from oracle.interpreter import _brought as brought

    from core.query.spec import Expression

    _, name, held = ROUNDED[case]
    found: list[object] = []
    for e, value in zip(_brought()[case], [v for v in held for _ in range(3)], strict=True):
        rounded = Expression.model_validate(e).rounded
        assert rounded is not None
        number = None if value is None else (float if name == "weight" else Decimal)(value)
        made = None if number is None else brought(number, rounded)
        found.append(None if made is None else float(made))
    return found


def test_the_rounded_probes_ask_the_numbers_the_plan_writes():
    """Definition table expression.rounded: each rounded probe is the plan's own number for a
    row, and its answer the one its definition gives, whatever the row holds."""
    written = {name: p["sql"] for name, p in PROBES.items() if name.startswith("rounded.")}
    assert written == rounded_probes()
    for case in ROUNDED:
        probe = PROBES[f"rounded.{case}"]
        assert _expected(probe.get("trino") or probe["defined"]) == {
            "rows": [rounded_defined(case)]
        }, case


ROW_RECORDING = "row-times-and-units-2026-12-26"


def test_the_elapsed_and_rounded_probes_are_bound_to_their_recording():
    """Recorded from Athena on 2026-12-26, map_agg.no_key with them, one query a probe; a probe
    new since awaits its record."""
    for prefix, probes in (("elapsed", elapsed_probes()), ("rounded", rounded_probes())):
        held = _bound((ROW_RECORDING,), prefix)
        waiting = [name for name in AWAITING if name.startswith(prefix)]
        assert sorted(held + waiting) == sorted(probes)


def test_the_count_of_things_said_by_two_columns_is_bound_to_its_recording():
    """Recorded from Athena on 2026-12-27: how many things a group's rows are of, each once, and
    those of the rows a condition keeps, as they are written (lower_nodes._things)."""
    held = _bound(("things-counted-2026-12-27",), "count_distinct")
    assert held == ["count_distinct.row_of_two"]
    written = PROBES[held[0]]["sql"]
    assert "COUNT(DISTINCT ROW(a, b))" in written
    assert "COUNT(DISTINCT CASE WHEN x > 1 THEN ROW(a, b) END)" in written


# The median probes' rows (definition table agg.median): their VALUES, those columns, a
# condition on them, and what is taken from the median so that its last places show.
MEDIAN_ROWS = {
    "even": ("(4E0), (1E0), (3E0), (2E0)", "x", "", ""),
    "odd": ("(3E0), (1E0), (2E0)", "x", "", ""),
    "single": ("(5E0)", "x", "", ""),
    "duplicates": ("(1E0), (1E0), (1E0), (9E0)", "x", "", ""),
    "nulls": ("(CAST(NULL AS DOUBLE)), (1E0), (CAST(NULL AS DOUBLE)), (3E0)", "x", "", ""),
    "all_null": ("(CAST(NULL AS DOUBLE)), (CAST(NULL AS DOUBLE))", "x", "", ""),
    "no_rows": ("(1E0)", "x", "x > 1E0", ""),
    "integer_half": ("(1), (2)", "x", "", ""),
    "bigint_exact": ("(9007199254740994), (9007199254740993)", "x", "", "9007199254740993"),
    "decimal_scale": (
        "(CAST('0.02' AS DECIMAL(10, 2))), (CAST('0.01' AS DECIMAL(10, 2)))",
        "x",
        "",
        "",
    ),
    "decimal_exact": (
        "(CAST('123456789012345678.02' AS DECIMAL(38, 2))), "
        "(CAST('123456789012345678.01' AS DECIMAL(38, 2)))",
        "x",
        "",
        "CAST('123456789012345678' AS DECIMAL(38, 2))",
    ),
    "grouped": ("('a', 1E0), ('a', 2E0), ('b', CAST(NULL AS DOUBLE)), ('c', 7E0)", "g, x", "", ""),
    "own_condition": (
        "('y', 1E0), ('n', 100E0), ('y', 3E0), (CAST(NULL AS VARCHAR), 50E0)",
        "k, x",
        "",
        "",
    ),
    "decimal_near_max": (
        "(CAST('9999999999999999999999999999999999998' AS DECIMAL(38, 0))), "
        "(CAST('9999999999999999999999999999999999999' AS DECIMAL(38, 0)))",
        "x",
        "",
        "CAST('9999999999999999999999999999999999998' AS DECIMAL(38, 0))",
    ),
    "decimal_max_mixed_signs": (
        "(CAST('-99999999999999999999999999999999999999' AS DECIMAL(38, 0))), "
        "(CAST('99999999999999999999999999999999999999' AS DECIMAL(38, 0)))",
        "x",
        "",
        "",
    ),
    "decimal_past_range": (
        "(CAST('10000000000000000000000000000000000000' AS DECIMAL(38, 0))), "
        "(CAST('10000000000000000000000000000000000000' AS DECIMAL(38, 0)))",
        "x",
        "",
        "",
    ),
    "decimal_max_scale": (
        "(CAST('0.1' AS DECIMAL(38, 38))), (CAST('0.2' AS DECIMAL(38, 38)))",
        "x",
        "",
        "",
    ),
    "double_min_subnormal": ("(4.9E-324)", "x", "", ""),
    "double_two_min_subnormals": ("(4.9E-324), (4.9E-324)", "x", "", ""),
    "double_rounded_once": ("(4.9E-324), (4.450147717014404E-308)", "x", "", ""),
    "double_max_pair": ("(1.7976931348623157E308), (1.7976931348623157E308)", "x", "", ""),
    "double_mixed_signs": ("(-1.7976931348623157E308), (1.7976931348623157E308)", "x", "", ""),
    "signed_zero": ("(-0E0)", "x", "", ""),
}
# The value own_condition's median reads: a figure's own condition inside it.
KEPT = "CASE WHEN k = 'y' THEN x END"


def _x(name: str) -> exp.Expr:
    return sqlglot.parse_one(KEPT, read="trino") if name == "own_condition" else exp.column("x")


def _sorted_probe(name: str) -> str:
    """A median probe as the compilers wrote the median until 2026-12-11, one aggregate
    of the values sorted into an array (sorted_median.py, the tests' oracle now)."""
    from sorted_median import sorted_median

    rows, columns, where, less = MEDIAN_ROWS[name]
    shown = ("g, " if name == "grouped" else "") + sorted_median(_x(name)).sql("trino")
    sql = f"SELECT {shown}{f' - {less}' if less else ''} FROM (VALUES {rows}) AS t ({columns})"
    sql += f" WHERE {where}" if where else ""
    return sql + (" GROUP BY g ORDER BY g" if name == "grouped" else "")


def _read(rows: str, columns: str, where: str = "") -> exp.Select:
    """A probe's rows, literal VALUES, as a SELECT of no outputs yet."""
    query = exp.select().from_(f"(VALUES {rows}) AS t ({columns})", dialect="trino")
    return query.where(where, dialect="trino") if where else query


def _met(
    read: exp.Select,
    keys: list[str],
    figures: dict[str, str],
    medians: dict[str, tuple[exp.Expr, str]],
) -> str:
    """The plan's shape of an aggregation with medians (lower_nodes._with_medians): the
    groups' own row of `figures` (SQL aggregates by name), each median counted
    (median_query, of its value and type), met by the keys (met), ordered by them."""
    from core.query.plan.median import MEDIAN, median_query, met
    from core.sqltree import Names, aliased, number

    keyed = [(k, exp.column(k)) for k in keys]
    parts: list[tuple[exp.Select, dict[str, str]]] = []
    if keys or figures:
        own = read.select(
            *(aliased(v, k) for k, v in keyed),
            *(aliased(sqlglot.parse_one(f, read="trino"), n) for n, f in figures.items()),
        )
        if keys:
            own = own.group_by(*(number(i + 1) for i in range(len(keys))))
        parts.append((own, {n: n for n in figures}))
    names = Names()
    for name, (x, of) in medians.items():
        parts.append((median_query(read, x, names, of, keyed), {name: MEDIAN}))
    source, values = met(parts, keys, [*figures, *medians], names)
    shown = [*keys, *figures, *medians]
    query = exp.Select(expressions=[aliased(values[c], c) for c in shown]).from_(source)
    if keys:
        query = query.group_by(*(number(i + 1) for i in range(len(keys)))).order_by(
            *(exp.Ordered(this=number(i + 1), nulls_first=False) for i in range(len(keys)))
        )
    return query.sql("trino")


def _running(rows: str, keys: list[str]) -> str:
    """The running count a median reads its middles at (median_query's query of `upto`):
    each value of a group once, the rows up to it in the values' order and the group's,
    ordered."""
    from core.query.plan.median import median_query
    from core.sqltree import Names

    read = _read(rows, ", ".join([*keys, "x"]))
    keyed = [(k, exp.column(k)) for k in keys]
    counted = median_query(read, exp.column("x"), Names(), keys=keyed)
    inner = next(q for q in counted.find_all(exp.Subquery) if "upto" in q.this.named_selects)
    picked = [exp.column(c) for c in (*keys, "x", "upto", "n")]
    order = [exp.Ordered(this=exp.column(c), nulls_first=False) for c in (*keys, "x")]
    return exp.select(*picked).from_(inner.copy()).order_by(*order).sql("trino")


def _counted_probe(name: str) -> str:
    """A median probe of MEDIAN_ROWS as the compilers write the median: counted
    (median_query, a metric's SQL), by a key met with the groups' own rows (met)."""
    from core.query.plan.median import MEDIAN, median_query
    from core.sqltree import Names

    rows, columns, where, less = MEDIAN_ROWS[name]
    read = _read(rows, columns, where)
    if name == "grouped":
        return _met(read, ["g"], {}, {"m": (_x(name), "")})
    query = median_query(read, _x(name), Names()).sql("trino")
    return f"SELECT {MEDIAN} - {less} FROM ({query}) AS q" if less else query


TWO_KINDS = "('a', 'y', 1E0), ('a', 'n', 5E0), ('a', 'y', 3E0), ('b', 'n', 2E0)"
BY_KEYS = (
    "('a', 1E0), ('a', 4E0), ('b', CAST(NULL AS DOUBLE)), ('b', CAST(NULL AS DOUBLE)), "
    "(CAST(NULL AS VARCHAR), 2E0), (CAST(NULL AS VARCHAR), 3E0), (CAST(NULL AS VARCHAR), 7E0)"
)
COUNTED = {"n": "count(*)", "s": "sum(x)"}


def median_probes() -> dict[str, str]:
    """Every median probe's SQL by its name: MEDIAN_ROWS counted, the constructs new to the
    counted median (a REAL read as a DOUBLE; the running counts ordered by a BIGINT, a
    DOUBLE and a DECIMAL and by a key; medians met with their groups' other figures by a
    key, a NULL one too, and with none) and the sorted ones they were (median_sorted.*)."""
    x = exp.column("x")
    probes = {f"median.{name}": _counted_probe(name) for name in MEDIAN_ROWS}
    from core.query.plan.median import median_query
    from core.sqltree import Names

    real = _read("(CAST(1E0 AS REAL)), (CAST(1.0000001192092896E0 AS REAL))", "x")
    probes["median.real_as_double"] = median_query(real, x, Names(), "REAL").sql("trino")
    probes["median.running_bigint"] = _running(
        "(9223372036854775807), (-9223372036854775808), (-1), (-1), (0), (5), "
        "(CAST(NULL AS BIGINT))",
        [],
    )
    probes["median.running_double"] = _running(
        "(2.5E0), (-1.5E0), (-1.5E0), (1.7976931348623157E308), (-4.9E-324), (4.9E-324), "
        "(CAST(NULL AS DOUBLE))",
        [],
    )
    probes["median.running_decimal"] = _running(
        "(CAST('-0.01' AS DECIMAL(38, 2))), "
        "(CAST('99999999999999999999999999999999999.99' AS DECIMAL(38, 2))), "
        "(CAST('-0.01' AS DECIMAL(38, 2))), (CAST('0.00' AS DECIMAL(38, 2))), "
        "(CAST('-99999999999999999999999999999999999.99' AS DECIMAL(38, 2)))",
        [],
    )
    probes["median.running_by_key"] = _running(
        "('a', 3), ('b', 1), ('a', 1), ('a', 3), ('b', 1)", ["g"]
    )
    probes["median.met_by_keys"] = _met(_read(BY_KEYS, "g, x"), ["g"], COUNTED, {"m": (x, "")})
    nulls = "(CAST(NULL AS DOUBLE)), (CAST(NULL AS DOUBLE))"
    probes["median.met_alone"] = _met(_read(nulls, "x"), [], COUNTED, {"m": (x, "")})
    probes["median.met_no_rows"] = _met(_read("(1E0)", "x", "x > 1E0"), [], COUNTED, {"m": (x, "")})
    kept = sqlglot.parse_one(KEPT, read="trino")
    probes["median.met_two_medians"] = _met(
        _read(TWO_KINDS, "g, k, x"), ["g"], {"n": "count(*)"}, {"m": (x, ""), "y": (kept, "")}
    )
    probes |= {f"median_sorted.{name}": _sorted_probe(name) for name in MEDIAN_ROWS}
    return probes


def test_the_median_probes_ask_the_median_the_compilers_write():
    """Definition table agg.median: each median probe is the compilers' own SQL of it over
    its literal VALUES (plan/median.median_query, met with the other figures by plan/
    median.met: median.*), of a column or of a figure's own condition, at its boundaries
    too (DECIMAL(38, 0) at its largest, DECIMAL(38, 38), the smallest and the largest
    doubles, signs apart, a negative zero); and the form it replaced on 2026-12-11, the
    tests' oracle, over the same rows (sorted_median.py: median_sorted.*)."""
    written = {name: p["sql"] for name, p in PROBES.items() if name.startswith("median")}
    assert written == median_probes()
    assert len(written) == 2 * len(MEDIAN_ROWS) + 9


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
