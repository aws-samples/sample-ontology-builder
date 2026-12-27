"""Definition table agg.median counted (plan/median.median_query, met by its groups' keys
with the other figures: plan/median.met) answers as it did sorted (sorted_median.py, the
plan's SQL until 2026-12-11): one answer, of one type, on DuckDB as Trino runs it
(trino_duckdb.py). Over values drawn of every kind a median reads (DOUBLEs of every
magnitude and both signs, zeros of either sign, REALs, whole numbers and DECIMALs at their
largest, of several scales), groups of an odd and an even count, of one value, of values
alike, of NULLs among them or alone, a NULL key, and no rows; and over every plan shape a
median is drawn in, each sum, average, least or greatest of a column of a generated
question given a median of its own beside it (its conditions, rows and period alike):
several medians in one question, beside other figures, under their own conditions, of a
metric, over an inner query, of the time between two dates, in decimals; and a metric's own
SQL (knowledge/sql.metric_query) under each of its filters."""

import os
import random
import struct
import sys
from datetime import date
from pathlib import Path

import duckdb
import pytest
import sqlglot
from sqlglot import exp

from core.knowledge.model import MetricKnowledge
from core.knowledge.sql import metric_sql
from core.query.plan import lower_nodes
from core.query.plan.median import MEDIAN, median_query, met
from core.query.spec import InnerQuery, Measure, QuerySpec
from core.sqltree import Names, aliased, column, fragment, number, subquery

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import Refused, Unplanned, execute
from oracle.generator import (
    DECIMALS_KINDS,
    RandomChooser,
    decimals_example,
    example,
    over_example,
    typed_example,
)
from sorted_median import sorted_median
from test_plan_resolve import SHOP
from test_query_semantics import loaded
from trino_duckdb import to_duckdb


def _double(r: random.Random) -> float:
    """A finite double of any magnitude: subnormal, about the smallest normal, about 1,
    about the largest, of either sign, or a zero of either sign."""
    exponent = r.choice([0, 0, 1, 2, r.randrange(1, 2047), r.randrange(1000, 1050), 2045, 2046])
    bits = (r.getrandbits(1) << 63) | (exponent << 52) | r.getrandbits(52)
    return r.choice([struct.unpack("<d", struct.pack("<Q", bits))[0]] * 6 + [0.0, -0.0])


def _real(r: random.Random) -> float:
    """A finite REAL, as the double it is exactly."""
    exponent = r.choice([0, 1, r.randrange(1, 255), 254])
    bits = (r.getrandbits(1) << 31) | (exponent << 23) | r.getrandbits(23)
    return struct.unpack("<f", struct.pack("<I", bits))[0]


def _whole(bits: int):
    def drawn(r: random.Random) -> int:
        top = 2 ** (bits - 1)
        return r.choice([-top, top - 1, r.randrange(-top, top) >> r.randrange(bits)])

    return drawn


def _scaled(digits: int, scale: int, below: int):
    """A DECIMAL(digits, scale) below 10^below in magnitude (so that its median is within
    the DECIMAL it is answered in: median_type)."""

    def drawn(r: random.Random) -> str:
        top = 10 ** (below + scale) - 1
        whole = r.choice([top, -top, r.randrange(-top, top + 1) >> r.randrange(4 * digits)])
        sign, said = "-" if whole < 0 else "", str(abs(whole)).rjust(scale + 1, "0")
        return (
            f"{sign}{said[: len(said) - scale]}.{said[len(said) - scale :]}"
            if scale
            else str(whole)
        )

    return drawn


# Each kind of value a median reads, its SQL type and how one is drawn.
KINDS = {
    "DOUBLE": _double,
    "REAL": _real,
    "BIGINT": _whole(64),
    "INTEGER": _whole(32),
    "DECIMAL(10, 2)": _scaled(10, 2, 8),
    # DuckDB multiplies a DECIMAL(18, s) in 18 digits (Trino in 19): the largest of them
    # halved overflow there, sorted or counted alike; below 10^11 they do not.
    "DECIMAL(18, 6)": _scaled(18, 6, 11),
    "DECIMAL(20, 6)": _scaled(20, 6, 14),
    "DECIMAL(38, 0)": _scaled(38, 0, 37),
    "DECIMAL(38, 37)": _scaled(38, 37, 0),
}


def _groups(r: random.Random, drawn) -> list[tuple[int | None, object]]:
    """(group, value) rows: 300 groups of 0 to 30 values, a few drawn again (values alike),
    some NULL; group 0 of NULLs alone; a group of a NULL key."""
    rows: list[tuple[int | None, object]] = [(0, None), (0, None)]
    for g in [*range(1, 300), None]:
        alike = [drawn(r) for _ in range(3)]
        for _ in range(r.choice([1, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10, 15, 30])):
            if r.random() < 0.15:
                rows.append((g, None))
            else:
                rows.append((g, r.choice(alike) if r.random() < 0.4 else drawn(r)))
    r.shuffle(rows)
    return rows


def _table(kind: str, rows: list[tuple[int | None, object]]) -> duckdb.DuckDBPyConnection:
    db = duckdb.connect()
    db.execute(f"CREATE TABLE t (g INTEGER, x {kind})")

    def said(v: object) -> str:
        if v is None:
            return "NULL"
        return f"CAST('{v!r}' AS {kind})" if isinstance(v, float) else f"CAST('{v}' AS {kind})"

    values = ", ".join(f"({'NULL' if g is None else g}, {said(v)})" for g, v in rows)
    db.execute(f"INSERT INTO t VALUES {values}")
    return db


def _counted(of: str, keyed: bool, where: str | None) -> str:
    """The median of x (by g when `keyed`) over t as the plan writes it: counted, met with
    the groups' own row by the key."""
    rows = exp.select().from_("t")
    if where:
        rows = rows.where(where)
    keys = [("g", exp.column("g"))] if keyed else []
    parts: list[tuple[exp.Select, dict[str, str]]] = []
    if keyed:
        parts.append((rows.select(aliased(exp.column("g"), "g")).group_by(number(1)), {}))
    names = Names()
    parts.append((median_query(rows, exp.column("x"), names, of, keys), {"m": MEDIAN}))
    source, values = met(parts, [k for k, _ in keys], ["m"], names)
    outputs = [*(aliased(values[k], k) for k, _ in keys), aliased(values["m"], "m")]
    query = exp.Select(expressions=outputs).from_(source)
    return (query.group_by(number(1)) if keyed else query).sql("trino")


def _sorted_sql(of: str, keyed: bool, where: str | None) -> str:
    median = sorted_median(exp.column("x"), of).sql("trino")
    kept = f" WHERE {where}" if where else ""
    return f"SELECT {'g, ' if keyed else ''}{median} AS m FROM t{kept}" + (
        " GROUP BY g" if keyed else ""
    )


def _typed(rows: list[tuple]) -> dict:
    return {row[:-1]: (type(row[-1]), row[-1]) for row in rows}


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_the_counted_median_is_the_sorted_one_of_every_kind_of_values(kind):
    """By group and over every row, over the NULLs alone and over no row: the same median of
    the same type, group for group, a group of no value NULL in both."""
    r = random.Random(f"median forms {kind}")
    db = _table(kind, _groups(r, KINDS[kind]))
    for keyed, where in ((True, None), (False, None), (False, "g = 0"), (False, "g < 0")):
        counted = _typed(db.execute(to_duckdb(_counted(kind, keyed, where))).fetchall())
        sorted_ = _typed(db.execute(to_duckdb(_sorted_sql(kind, keyed, where))).fetchall())
        assert counted == sorted_, (kind, keyed, where)
        if keyed:
            assert counted[(0,)] == (type(None), None) and (None,) in counted
            assert len(counted) == 301


def _sorted_groups(q, plan, rows, keys, keyed, figures, medians):
    """lower_nodes._met_by_group with each median one aggregate beside the other figures
    (sorted_median), of the rows they read: no query of its own, and none to meet."""
    each = dict(figures)
    for m in medians:
        row = lower_nodes._of_row(q, m)
        middle = sorted_median(row.counted(), row.type)
        whole = m.measure.whole
        each[m.name] = lower_nodes._unless_missing(row.missing(), middle) if whole else middle
    items = [*(aliased(k, n) for n, k in keys), *(aliased(v, n) for n, v in each.items())]
    one = lower_nodes._read(q, rows, items)
    if keys:
        one = one.group_by(*(number(p) for p in range(1, len(keys) + 1)))
    alias = q.names("o")
    values = {n: column(alias, n) for n, _ in keys}
    values |= {n: fragment("arbitrary(:v)", v=column(alias, n)) for n in each}
    return subquery(one, alias), values


_TWINNED = ("sum", "avg", "min", "max")


def _beside(measures: list[Measure]) -> list[Measure]:
    """Each sum, average, least and greatest of a column with a median of its own after
    them all, of the same column, conditions, rows and time."""
    twins = [
        m.model_copy(update={"aggregation": "median", "label": f"{m.label} 중앙값"})
        for m in measures
        if m.metric is None and m.aggregation in _TWINNED and (m.column or m.between)
    ]
    return [*measures, *twins]


def _with_medians(spec: QuerySpec) -> QuerySpec:
    update: dict = {"measures": _beside(list(spec.measures))}
    if isinstance(spec.over, InnerQuery):
        update["over"] = spec.over.model_copy(update={"measures": _beside(spec.over.measures)})
    return spec.model_copy(update=update)


def _drawn(n: int):
    for i in range(n):
        c = RandomChooser(10_000 + i)
        made = [example, typed_example, over_example][i % 3](c)
        yield i, made
        yield (
            i,
            decimals_example(RandomChooser(20_000 + i), DECIMALS_KINDS[i % len(DECIMALS_KINDS)]),
        )


def _answer(ex, spec: QuerySpec) -> tuple:
    """The answer, or the refusal (the same of both forms); a crash (a PlanBug, any other
    error) is a failure of either form, never an agreement."""
    try:
        got, sql, notes = execute(ex.world.snapshot, spec, ex.world.rows)
    except (Refused, Unplanned) as error:
        return ("refused", type(error).__name__, str(error)), ""
    return ("answered", [tuple((type(v), v) for v in row) for row in got], notes), sql


N = int(os.environ.get("KNORIA_ORACLE_EXAMPLES", "60")) if os.environ.get("KNORIA_ORACLE") else 60


def test_every_plan_shape_of_a_median_answers_as_the_sorted_one(monkeypatch):
    """Generated questions, each sum, average, least and greatest of a column given a median
    beside it, in the question and in its inner query, and the questions drawn with a
    median already: the same answer counted and sorted (or the same refusal), and the
    counted SQL reads no array of values."""
    differing, unlike, answered = [], [], 0
    for i, ex in _drawn(N):
        spec = _with_medians(ex.spec)
        counted, sql = _answer(ex, spec)
        with monkeypatch.context() as patched:
            patched.setattr(lower_nodes, "_met_by_group", _sorted_groups)
            sorted_, old_sql = _answer(ex, spec)
        if counted != sorted_:
            differing.append((i, counted, sorted_, sql, old_sql))
        if counted[0] == "answered" and _has_median(spec):
            answered += 1
            written, before = ("".join(q.upper().split()) for q in (sql, old_sql))
            if not (_COUNTED in written and _SORTED not in written and _SORTED in before):
                unlike.append(i)
    told = [f"{i}: counted {c!r:.400} / sorted {s!r:.400}" for i, c, s, *_ in differing]
    assert not differing, "\n".join(told)
    assert unlike == [], unlike
    assert answered >= N // 2, answered


# The counted median's running count (median_query) and the sorted one's array, as the SQL
# reads once its spaces are taken out, in upper case.
_COUNTED = 'ROWSBETWEENUNBOUNDEDPRECEDINGANDCURRENTROW)AS"UPTO"'
_SORTED = "ELEMENT_AT(ARRAY_AGG("


def _has_median(spec: QuerySpec) -> bool:
    """A median of its own aggregation in the question or its inner query (a metric's is
    its definition's: not told here)."""
    inner = spec.over.measures if isinstance(spec.over, InnerQuery) else []
    return any(m.aggregation == "median" for m in [*spec.measures, *inner])


# A metric's own conditions (MetricKnowledge.filters): none, of another column (one value,
# all but one, a list), of the value itself, and one no row meets.
_FILTERS = [
    [],
    [{"column": "user_id", "op": "=", "value": "u1"}],
    [{"column": "user_id", "op": "!=", "value": "u2"}],
    [{"column": "amt", "op": ">", "value": "0"}],
    [
        {"column": "user_id", "op": "in", "value": ["u1", "u3"]},
        {"column": "amt", "op": "<=", "value": "1000"},
    ],
    [{"column": "user_id", "op": "=", "value": "nobody"}],
]


def _sorted_metric(sql: str) -> str:
    """A metric's median as the sorted form reads the rows its counted SQL counts: that
    query's FROM and WHERE (the metric's filters, the table's rules, its newest partition
    and the value held) with its value sorted (sorted_median), one row."""
    tree = sqlglot.parse_one(sql, read="trino")
    counted = next(s for s in tree.find_all(exp.Select) if "c" in s.named_selects)
    x = next(e.this for e in counted.expressions if e.alias == "x")
    rows = counted.copy()
    rows.set("group", None)
    rows.set("expressions", [aliased(sorted_median(x.copy()), "value")])
    return rows.sql("trino")


def test_a_metric_s_median_counted_is_the_sorted_one_under_each_of_its_filters():
    """knowledge/sql.metric_query's median of the orders' amounts (a DOUBLE: of every
    magnitude, both zeros, values alike, NULLs), under each of _FILTERS, over orders of two
    days (the newest partition read alone) some cancelled (the table's rule): the same
    value counted and sorted, of no row kept NULL."""
    r = random.Random("metric medians")
    for drawn in range(40):
        alike = [_double(r) for _ in range(3)]
        orders = [
            (
                r.choice(["20260729", "20260729", "20260728"]),
                date(2026, 7, 29),
                None,
                r.choice(["u1", "u2", "u3", None]),
                r.choice(["OK", "OK", "OK", "CANCEL", None]),
                None if r.random() < 0.15 else r.choice([_double(r), r.choice(alike)]),
            )
            for _ in range(r.choice([0, 1, 2, 3, 5, 8, 13, 30]))
        ]
        db = loaded(SHOP, {"dw.orders": orders})
        for i, filters in enumerate(_FILTERS):
            metric = MetricKnowledge.model_validate(
                {
                    "id": f"dw.orders.m{i}",
                    "name": f"m{i}",
                    "label": "주문액 중앙값",
                    "table": "dw.orders",
                    "aggregation": "median",
                    "target_column": "amt",
                    "time_column": "ordered_on",
                    "filters": filters,
                }
            )
            known = SHOP.model_copy(update={"metrics": [*SHOP.metrics, metric]})
            sql = metric_sql(known, metric)
            counted = db.execute(to_duckdb(sql)).fetchall()
            sorted_ = db.execute(to_duckdb(_sorted_metric(sql))).fetchall()
            said = [[(type(v), v) for v in row] for row in counted]
            assert said == [[(type(v), v) for v in row] for row in sorted_], (drawn, i)
            assert "ELEMENT_AT(ARRAY_AGG(" not in "".join(sql.upper().split())
