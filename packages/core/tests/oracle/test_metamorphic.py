"""§5.2 item 4: metamorphic relations, checked on the compiled SQL alone (DuckDB), no
interpreter in the verdict. M1-M8 of the doc, and M9: a figure read back along time
(previous, moving average) leaves every other figure as it was.

Carries the `oracle` marker (KNORIA_ORACLE=1). On 8fbfd15 M6 fails (a period on one
date prunes the partitions of another), M8 fails (a table's own rule hides the rule it
inherits: this module deletes rows by the interpreter's D3) and M9 fails (a sum over rows
of no value is NULL off the calendar and 0 on it). Release 1.1 closes M8 and M9; M6 stays:
the pruning by another date's range is kept, and said, until the partitions' lag behind
the dates is measured (a pending definition, not a 1.1 defect).
"""

import functools
import json
import os
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from hypothesis import HealthCheck, Phase, assume, given, seed, settings
from hypothesis import strategies as st
from hypothesis.database import DirectoryBasedExampleDatabase

from knoria_core.query.settle import settle
from knoria_core.query.spec import ColumnRef, Condition, Dimension, Measure, Period, QuerySpec
from oracle.causes import without_lookback
from oracle.engine import Refused, Unplanned, execute, same
from oracle.generator import (
    DAILY,
    LOGINS,
    PAY,
    PLAYERS,
    DrawChooser,
    _funnel,
    _lookback,
    _measure,
    example,
    world,
)
from oracle.interpreter import Data, Undefined, interpret, kept_by_rules

ON = os.environ.get("KNORIA_ORACLE") == "1"
pytestmark = [
    pytest.mark.oracle,
    pytest.mark.skipif(not ON, reason="the M0 oracle runs with KNORIA_ORACLE=1"),
]
# Two ways to run, both replayable:
# - KNORIA_ORACLE_SEED=n: every run draws the same examples from seed n (the hunt over
#   seeds; Hypothesis keeps no example database for a seeded run, by its design);
# - unset (the local gate): Hypothesis's example database (.hypothesis/examples,
#   gitignored) keeps each failing example and replays it first on the next run.
# Either way a failing example is written as each relation asked it, with the knowledge
# and rows it ran on, to KNORIA_ORACLE_FAILURES (docs/local/oracle-failures, gitignored:
# a file per test and seed, and a line in seeds.log), which oracle/replay.py reads back.
ROOT = Path(__file__).parents[4]
SEEDED = os.environ.get("KNORIA_ORACLE_SEED")
SEED = int(SEEDED) if SEEDED is not None else None
FAILURES = Path(os.environ.get("KNORIA_ORACLE_FAILURES", str(ROOT / "docs/local/oracle-failures")))
_SETTINGS = settings(
    max_examples=int(os.environ.get("KNORIA_ORACLE_METAMORPHIC", "150")),
    deadline=None,
    database=DirectoryBasedExampleDatabase(ROOT / ".hypothesis/examples"),
    print_blob=True,
    suppress_health_check=list(HealthCheck),
    # Shrinking this grammar takes minutes; KNORIA_ORACLE_SHRINK=1 turns it on.
    phases=[
        Phase.reuse,
        Phase.generate,
        *([Phase.shrink] if os.environ.get("KNORIA_ORACLE_SHRINK") else []),
    ],
)
_LOGGED: set[str] = set()
# The specs one example asked, in order, and the world they ran on (written on failure).
_ASKED: list[dict] = []
_WORLD: list = []


def RUNS(test):
    ran = _SETTINGS(test)
    return seed(SEED)(ran) if SEED is not None else ran


def recorded(test):
    """`test`, writing the example it fails on: the last one written is the shrunk one
    (Hypothesis runs the minimal failing example last)."""

    @functools.wraps(test)
    def run(*args, **kwargs):
        _ASKED.clear()
        _WORLD.clear()
        try:
            return test(*args, **kwargs)
        except AssertionError as failure:
            FAILURES.mkdir(parents=True, exist_ok=True)
            out = FAILURES / f"{test.__name__}-seed{SEED if SEED is not None else 'db'}.json"
            said = {
                "test": test.__name__,
                "relation": (test.__doc__ or "").strip().splitlines()[0] if test.__doc__ else "",
                "seed": SEED,
                "compiler": os.environ.get("KNORIA_ORACLE_COMPILER", "phase1"),
                "failure": str(failure)[:2000],
                "asked": _ASKED,
                "knowledge": _WORLD[0].snapshot.model_dump(mode="json") if _WORLD else None,
                "rows": _WORLD[0].rows if _WORLD else None,
            }
            out.write_text(json.dumps(said, ensure_ascii=False, indent=1, default=str))
            if test.__name__ not in _LOGGED:  # once a run: shrinking fails it again
                _LOGGED.add(test.__name__)
                with (FAILURES / "seeds.log").open("a", encoding="utf-8") as log:
                    stamp = datetime.now(UTC).isoformat(timespec="seconds")
                    drawn = f"seed={SEED}" if SEED is not None else "seed=database"
                    log.write(f"{stamp}\t{test.__name__}\t{drawn}\t{said['compiler']}\t{out}\n")
            raise

    return run


def _empty_lists(spec) -> bool:
    """An empty value list crashes the compiler today (M8b, the differential suite's);
    the relations here are about the rest."""
    text = spec.model_dump_json()
    return '"value":[]' in text.replace(" ", "")


def answer(w, spec, compiler=None):
    """`compiler`: "plan" or "phase1" (default: KNORIA_ORACLE_COMPILER); a shape the plan
    compiler does not plan yet is no example."""
    assume(not _empty_lists(spec))
    asked = {"compiler": compiler, "spec": spec.model_dump(mode="json", exclude_defaults=True)}
    _ASKED.append(asked)
    _WORLD.append(w)
    try:
        got, sql, _ = execute(w.snapshot, spec, w.rows, compiler)
    except Refused, Unplanned:
        assume(False)
    asked.update(sql=sql, got=got, same_world=w is _WORLD[0])
    if w is not _WORLD[0]:
        asked["rows"] = w.rows  # another world than the first: its own rows
    return got


def total(rows, column=-1) -> float:
    return sum(float(r[column] or 0) for r in rows)


def q(**fields) -> QuerySpec:
    return QuerySpec(answerable=True, **fields)


COUNT_PAY = Measure(table=PAY, aggregation="count", label="건수")
SUM_PAY = Measure(table=PAY, aggregation="sum", column="amt", label="매출")
CODES = [(PAY, "platform", "aos"), (PAY, "status", "PAID"), (PLAYERS, "country", "KR")]


@RUNS
@given(
    st.data(),
    st.sampled_from(CODES),
    st.sampled_from([None, (date(2026, 7, 1), date(2026, 7, 31))]),
)
@recorded
def test_m1_equals_and_not_equals_make_the_whole(data, code, period):
    """M1 (§2.3): `= v` + `!= v` = everything, NULL rows included.

    Premises (COMPILER-DESIGN.md §2.3 정의 표): `pred.null`.
    """
    w = world(DrawChooser(data.draw))
    table, column, value = code
    p = Period(start=period[0], end=period[1]) if period else None
    whole = answer(w, q(measures=[COUNT_PAY], period=p))
    parts = [
        answer(
            w,
            q(
                measures=[COUNT_PAY],
                period=p,
                filters=[Condition(table=table, column=column, op=op, value=value)],
            ),
        )
        for op in ("=", "!=")
    ]
    assert total(parts[0]) + total(parts[1]) == total(whole)


BREAKDOWNS = [
    Dimension(table=PAY, column="platform", label="플랫폼"),
    Dimension(table=PLAYERS, column="country", label="국가"),
    Dimension(table=PAY, column="paid_on", label="월", time_grain="month"),
    Dimension(table=PLAYERS, column="signup_on", label="가입월", time_grain="month"),
]


@RUNS
@given(st.data(), st.sampled_from(BREAKDOWNS), st.sampled_from([COUNT_PAY, SUM_PAY]))
@recorded
def test_m2_an_additive_figure_by_a_breakdown_sums_to_its_total(data, dim, measure):
    """M2: the groups of an additive figure add up to the figure with no breakdown.

    Counted by the same date: a time bucket of the figure's table is the date its period
    is on (§2.1, D12), so where the table has two (a partition key and an event date,
    the total counted by the event date, C3b) the total names the bucket's date too.

    Premises (COMPILER-DESIGN.md §2.3 정의 표): `time.own`, `add`.
    """
    w = world(DrawChooser(data.draw))
    p = Period(start=date(2026, 6, 1), end=date(2026, 8, 31))
    if dim.time_grain and dim.table == measure.table:
        p = p.model_copy(update={"column": ColumnRef(table=dim.table, column=dim.column)})
    whole = answer(w, q(measures=[measure], period=p))
    split = answer(w, q(measures=[measure], dimensions=[dim], period=p))
    assert same(total(split), total(whole))


def _keyed(rows, keys: int, column: int) -> dict:
    return {tuple(r[:keys]): r[column] for r in rows}


@RUNS
@given(st.data())
@recorded
def test_m3_adding_a_figure_changes_no_other(data):
    """M3: a figure's values do not move when another figure is asked beside it.

    Premises (COMPILER-DESIGN.md §2.3 정의 표): `fig.own`, `time.own`, `empty.zero`.
    """
    c = DrawChooser(data.draw)
    w = world(c)
    table = c.pick([PAY, LOGINS, DAILY])
    a, b = _measure(c, w, table, set()), _measure(c, w, table, set())
    dims = [c.pick([*BREAKDOWNS[1:2], Dimension(table=table, column="player_id", label="id")])]
    p = Period(start=date(2026, 6, 1), end=date(2026, 8, 31)) if c.chance(0.5) else None
    alone = answer(w, q(measures=[a], dimensions=dims, period=p))
    both = answer(w, q(measures=[a, b], dimensions=dims, period=p))
    beside = _keyed(both, 1, 1)
    for key, value in _keyed(alone, 1, 1).items():
        assert key in beside and same(value, beside[key]), key


@RUNS
@given(st.data())
@recorded
def test_m4_the_order_of_the_figures_changes_only_the_columns(data):
    """M4: measures in another order give the same values in other columns.

    Premises (COMPILER-DESIGN.md §2.3 정의 표): `fig.own`.
    """
    c = DrawChooser(data.draw)
    w = world(c)
    table = c.pick([PAY, LOGINS])
    a, b = _measure(c, w, table, set()), _measure(c, w, table, set())
    dims = [BREAKDOWNS[1]]
    ab = answer(w, q(measures=[a, b], dimensions=dims))
    ba = answer(w, q(measures=[b, a], dimensions=dims))
    first = {r[0]: (r[1], r[2]) for r in ab}
    second = {r[0]: (r[2], r[1]) for r in ba}
    assert first.keys() == second.keys(), (ab, ba)
    for key, pair in first.items():
        assert all(same(x, y) for x, y in zip(pair, second[key], strict=True)), (
            key,
            ab,
            ba,
            [m.model_dump(exclude_defaults=True) for m in (a, b)],
        )


@RUNS
@given(st.data())
@recorded
def test_m5_settling_twice_is_settling_once(data):
    """M5: settle is idempotent.

    Premises (COMPILER-DESIGN.md §2.3 정의 표): `settle.fixed`.
    """
    ex = example(DrawChooser(data.draw))
    once = settle(ex.world.snapshot, ex.spec)
    assert settle(ex.world.snapshot, once) == once


@RUNS
@given(
    st.data(),
    st.sampled_from([COUNT_PAY, SUM_PAY, Measure(metric="o.logins.logins", label="접속")]),
)
@recorded
def test_m6_two_halves_of_a_period_add_up_to_the_period(data, measure):
    """M6: an additive figure over [a, m] plus (m, b] is the figure over [a, b].

    Premises (COMPILER-DESIGN.md §2.3 정의 표): `add`, `time.own`, `prune.read`.
    """
    w = world(DrawChooser(data.draw))
    whole = answer(
        w, q(measures=[measure], period=Period(start=date(2026, 6, 1), end=date(2026, 8, 31)))
    )
    first = answer(
        w, q(measures=[measure], period=Period(start=date(2026, 6, 1), end=date(2026, 7, 5)))
    )
    second = answer(
        w, q(measures=[measure], period=Period(start=date(2026, 7, 6), end=date(2026, 8, 31)))
    )
    assert same(total(first) + total(second), total(whole))


@RUNS
@given(st.data())
@recorded
def test_m7_a_snapshot_s_distinct_subjects_never_shrink_as_the_period_widens(data):
    """M7: count_distinct over a snapshot's days grows with the period.

    Premises (COMPILER-DESIGN.md §2.3 정의 표): `snap.day`.
    """
    w = world(DrawChooser(data.draw))
    m = Measure(table=DAILY, aggregation="count_distinct", column="player_id", label="유저")
    narrow = answer(w, q(measures=[m], period=Period(start=date(2026, 7, 1), end=date(2026, 7, 5))))
    wide = answer(w, q(measures=[m], period=Period(start=date(2026, 6, 1), end=date(2026, 8, 31))))
    assert total(wide) >= total(narrow)


def _without_ruled_rows(w):
    """The rows a table rule leaves out (own or inherited), deleted; the parents kept.

    A snapshot's day stays taken: a day whose rows the rules all leave out keeps them
    (a day of no row is a day the snapshot was not taken, NULL, where the rules leave
    it covered and 0: deleting the rows would delete the day, not only what it holds)."""
    data = Data(w.snapshot, w.rows)
    rows = dict(w.rows)
    for t in (PAY, LOGINS, DAILY):
        table = w.snapshot.table(t)
        names = [c.name for c in table.columns]
        kept = [r for r in w.rows[t] if kept_by_rules(data, t, dict(zip(names, r, strict=True)))]
        if table.role == "snapshot" and table.temporal_partition_keys:
            day = names.index(table.temporal_partition_keys[0])
            held = {r[day] for r in kept}
            kept += [r for r in w.rows[t] if r[day] not in held and r not in kept]
        rows[t] = kept
    return rows


@RUNS
@given(st.data())
@recorded
def test_m8_deleting_the_rows_a_rule_leaves_out_changes_nothing(data):
    """M8 (k_gap class): gaps, funnels, rows_in and figures are the same without the rows
    the rules exclude.

    Premises (COMPILER-DESIGN.md §2.3 정의 표): `rule.first`, `snap.day`, `rows_in.range`.
    """
    ex = example(DrawChooser(data.draw))
    w = ex.world
    kept = type(w)(**{**w.__dict__, "rows": _without_ruled_rows(w)})
    before = answer(w, ex.spec)
    after = answer(kept, ex.spec)
    assert sorted(map(repr, before)) == sorted(map(repr, after)), ex.spec


def m9_difference(full: list[tuple], reduced: list[tuple], spec) -> str | None:
    """M9 between the answer with the read-back figures (full) and without (reduced).
    Under a per-group top the rows kept among tied values may differ (D11): each group's
    kept values are compared instead of its rows."""
    keys = len(spec.dimensions)
    back = [
        i
        for i, m in enumerate(spec.measures)
        if m.derive and m.derive.op in ("previous", "moving_average", "change_rate")
    ]
    others = [i for i in range(len(spec.measures)) if i not in back]
    if spec.top_per_group is not None:
        g = spec.top_per_group.dimension

        def kept(rows, width):
            out: dict = {}
            for r in rows:
                out.setdefault(r[g], []).append(repr([r[keys + i] for i in width]))
            return {k: sorted(v) for k, v in out.items()}

        wide = kept(full, others)
        narrow = kept(reduced, range(len(others)))
        return None if wide == narrow else f"per-group top kept {narrow} / {wide}"
    wide = {tuple(r[:keys]): [r[keys + i] for i in others] for r in full}
    for r in reduced:
        key = tuple(r[:keys])
        if key not in wide:
            return f"row {key} only without the read-back figure"
        if not all(same(x, y) for x, y in zip(r[keys:], wide[key], strict=True)):
            return f"{key}: {list(r[keys:])} without, {wide[key]} with the read-back figure"
    if len(full) != len(reduced):
        return f"{len(full)} rows with the read-back figure, {len(reduced)} without"
    return None


@RUNS
@given(st.data())
@recorded
def test_m9_a_figure_read_back_along_time_leaves_every_other_value(data):
    """M9: adding previous or moving_average leaves every other value, share and rank
    included, where it was, and adds no row (F3).

    Premises (COMPILER-DESIGN.md §2.3 정의 표): `range.report`, `empty.zero`.
    """
    c = DrawChooser(data.draw)
    w = world(c)
    spec = _lookback(c, w, set())
    plain = without_lookback(spec)
    assume(plain is not None and spec.top is None)
    problem = m9_difference(answer(w, spec), answer(w, plain), spec)
    assert problem is None, problem


@RUNS
@given(st.data(), st.sampled_from([False, True]))
@recorded
def test_m9_through_the_plan_a_figure_read_back_leaves_every_other_value(data, filled):
    """M9 on the plan compiler (M2), whichever compiler answers the rest: the lookback
    is computed at an inner level and cut to the question's buckets, so a share, a
    rank or a per-group top beside it is as it was without it, and no row is added;
    with the calendar filled too.

    Premises (COMPILER-DESIGN.md §2.3 정의 표): `range.report`, `empty.zero`.
    """
    c = DrawChooser(data.draw)
    w = world(c)
    spec = _lookback(c, w, set())
    if filled and len(spec.dimensions) == 1:
        spec = spec.model_copy(
            update={"dimensions": [spec.dimensions[0].model_copy(update={"fill": True})]}
        )
    plain = without_lookback(spec)
    assume(plain is not None and spec.top is None)
    full = answer(w, spec, "plan")
    problem = m9_difference(full, answer(w, plain, "plan"), spec)
    assert problem is None, problem


def _tied(w, spec):
    """`w` with each funnel table's rows twice: the second at the same moment, its steps'
    condition columns the next row's values. Rows of one moment that the steps tell
    apart, whose order decides a step."""
    rows = dict(w.rows)
    for t in {s.table or spec.funnel.table for s in spec.funnel.steps}:
        names = [col.name for col in w.snapshot.table(t).columns]
        read = {f.column for s in spec.funnel.steps for f in s.filters if f.table == t}
        at = [names.index(n) for n in read]
        own = w.rows[t]
        moved = [
            tuple(own[(i + 1) % len(own)][k] if k in at else v for k, v in enumerate(r))
            for i, r in enumerate(own)
        ]
        rows[t] = [*own, *moved]
    return type(w)(**{**w.__dict__, "rows": rows})


def _with_unread_column(w, tables: set[str], values: dict[str, list], key: bool):
    """`w` with a column no question reads first in each of `tables` (`values`, its rows'),
    and, when `key`, it as an event table's verified key."""
    knowledge = w.snapshot.model_dump()
    rows = dict(w.rows)
    for t in knowledge["tables"]:
        if t["id"] not in tables:
            continue
        noise = {"name": "unread", "type": "string", "role": "attribute"}
        t["columns"] = [noise, *t["columns"]]
        if key and t["role"] == "event":
            t["key_columns"], t["key_verified"] = ["unread"], True
        rows[t["id"]] = [(v, *r) for v, r in zip(values[t["id"]], w.rows[t["id"]], strict=True)]
    snapshot = type(w.snapshot).model_validate(knowledge)
    return type(w)(**{**w.__dict__, "snapshot": snapshot, "rows": rows})


@RUNS
@given(st.data(), st.sampled_from([False, True]))
@recorded
def test_m10_a_column_the_question_does_not_read_moves_no_funnel(data, key):
    """M10 (seed 7944): a funnel's answer is of the columns it reads. A column no question
    reads, first in its table whatever its values, or that column as the table's verified
    key, changes no count: on the interpreter and both compilers.

    Premises (COMPILER-DESIGN.md §2.3 정의 표): `funnel.identity`.
    """
    c = DrawChooser(data.draw)
    drawn = world(c)
    spec = _funnel(c, drawn, set())
    w = _tied(drawn, spec)
    tables = {s.table or spec.funnel.table for s in spec.funnel.steps}
    values = {}
    for t in tables:
        n = len(w.rows[t])
        if key:
            order = data.draw(st.permutations(range(n)))
            values[t] = [f"k{i:04d}" for i in order]
        else:
            values[t] = data.draw(
                st.lists(st.sampled_from(["a", "b", None]), min_size=n, max_size=n)
            )
    other = _with_unread_column(w, tables, values, key)
    try:
        expected = interpret(w.snapshot, spec, w.rows)
    except Undefined:
        assume(False)
    assert [r.values for r in interpret(other.snapshot, spec, other.rows).rows] == [
        r.values for r in expected.rows
    ], spec
    for compiler in ("phase1", "plan"):
        assert answer(w, spec, compiler) == answer(other, spec, compiler), (compiler, spec)
