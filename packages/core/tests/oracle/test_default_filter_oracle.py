"""Definition table scope.default_filter on the plan compiler: a person's default filter, applied
by the code to a drawn spec naming no value of its column, answers as the interpreter
counts the spec it made, and as the interpreter counts the drawn spec with the condition
written by hand where the rows of that table are counted (the spec's conditions, the
inner query's under `over`, a rows_in's or a during's own). Synthetic: the oracle's world,
its purchases' platform and its players' country each held to a value by one term. Then figures
of several tables, one term of a share on two or three of them (D57). Then rows that no share is on,
which name a row of the table one is on: held by it wherever a question reads that row, a date of it
too, or what a label is told by.

    KNORIA_ORACLE=1 KNORIA_ORACLE_EXAMPLES=2000 mise exec -- uv run pytest \\
        packages/core/tests/oracle/test_default_filter_oracle.py -m oracle -s
"""

import os
from collections import Counter
from datetime import UTC, datetime

import pytest

from core.knowledge.model import TermKnowledge, TermRef
from core.query.default_filter import with_default_filters
from core.query.spec import QuerySpec
from oracle.engine import compare, differ
from oracle.generator import (
    DAILY,
    HEADS,
    LOGINS,
    PAY,
    PLAYERS,
    RandomChooser,
    across_example,
    condition_example,
    example,
    parent_date_example,
    ranged_example,
    shaped_example,
)
from oracle.interpreter import Undefined, interpret

ON = os.environ.get("KNORIA_ORACLE") == "1"
N = int(os.environ.get("KNORIA_ORACLE_EXAMPLES", "1000"))
SEED = int(os.environ.get("KNORIA_ORACLE_SEED", "0"))

pytestmark = [
    pytest.mark.oracle,
    pytest.mark.skipif(not ON, reason="the oracle runs with KNORIA_ORACLE=1"),
]


def _term(platforms: list[str]) -> TermKnowledge:
    return _scope(
        [
            TermRef(table=PAY, column="platform", values=platforms),
            TermRef(table=PLAYERS, column="country", values=["KR"]),
        ]
    )


def _scope(refers: list[TermRef]) -> TermKnowledge:
    return TermKnowledge(
        term="우리 범위",
        meaning="이 프로젝트를 쓰는 사람들의 범위",
        refers=refers,
        default_filter=True,
        source="oracle",
        added_by="oracle",
        added_at=datetime(2026, 10, 19, tzinfo=UTC),
    )


def _conditions(written) -> list[dict]:
    if isinstance(written, dict):
        own = [written] if {"table", "column", "op"} <= written.keys() else []
        return own + [c for v in written.values() for c in _conditions(v)]
    if isinstance(written, list):
        return [c for v in written for c in _conditions(v)]
    return []


def _of(snapshot, measure: dict) -> str:
    """The table whose rows a figure written as JSON counts (a metric's own)."""
    metrics = {m.id: m.table for m in snapshot.metrics}
    return metrics.get(measure.get("metric") or "", measure.get("table") or "")


def _counted(snapshot, level: dict) -> set[str]:
    """The tables a query level written as JSON counts rows of: its figures' (a metric's
    table), its breakdowns', its conditions' and its funnel's."""
    found = {_of(snapshot, m) for m in level["measures"]}
    found |= {d["table"] for d in level["dimensions"]} | {f.get("table") for f in level["filters"]}
    if level.get("funnel"):
        found |= {level["funnel"]["table"], *(s["table"] for s in level["funnel"]["steps"])}
    return found


def _reads_one(part, table: str) -> bool:
    """Whether a part of a spec written as JSON reads a column of `table`'s row, or asks for rows
    elsewhere (a RowsIn, which alone has a `having`) of that row or from a date of it."""
    if isinstance(part, list):
        return any(_reads_one(v, table) for v in part)
    if not isinstance(part, dict):
        return False
    if "having" in part:
        return part["subject"] == table or _reads_one(part["of"], table)
    read = part.get("table") == table and bool(part.get("column"))
    return read or any(_reads_one(v, table) for v in part.values())


def _names(snapshot, child: str, parent: str) -> bool:
    """Whether a row of one table names a row of another, however far (N:1)."""
    return any(
        j.parent_table == parent or _names(snapshot, j.parent_table, parent)
        for j in snapshot.joins
        if j.child_table == child
    )


def _named_by(snapshot, written: dict, level: dict, table: str, shares: set[str]) -> list[dict]:
    """Where a level asks its rows by the row of `table` that each of them names, other than by a
    column it filters them or breaks them down by: the level itself, by the date of its period or
    of a window's start, by what a label is told by or rows elsewhere are asked from, by the time
    between two dates; else each figure that alone does. Never rows with a share of their own."""

    def dated(date: dict, pick: str | None, per: str | None) -> dict:
        """A date of the row named, or the row among whose own one is picked."""
        return date if pick is None else {"table": per, "column": "any"}

    def lasts(window) -> list:
        w = window or {}
        return [w["column"], dated(w["anchor"], w["anchor_pick"], w["per"])] if w else []

    whole = [written["period"], level.get("period"), level["rows_in"]]
    whole += [[d["labels"], d["rows_in"]] for d in level["dimensions"]]
    whole += [lasts(w) for w in level["windows"]]
    # The time between two dates is a number of each row counted.
    dates = [d for m in level["measures"] if m["between"] for d in m["between"].values()]
    whole += [dated(d, d["pick"], d["per"]) for d in dates if isinstance(d, dict)]
    own = {_of(snapshot, m) for m in level["measures"]} or {d["table"] for d in level["dimensions"]}
    its = {t for t in own - shares if _names(snapshot, t, table)}
    if its and _reads_one(whole, table):
        return [level]
    parts = [(m, [m["rows_in"], m["filters"], lasts(m["window"])]) for m in level["measures"]]
    return [m for m, asks in parts if _of(snapshot, m) in its and _reads_one(asks, table)]


def _another_value(condition: dict, ref: TermRef) -> bool:
    """Whether a condition on the refer's column asks for another scope: anything but the
    column held (= or in, no code set) to exactly the refer's values. One holding it to
    them is the asker's own scope said again, not another: the default still holds
    everywhere its table's rows are counted (draw 418: a figure's own iOS condition, the
    default iOS). A test of its nulls holds no value and names none other: neither
    another scope nor the asker's."""
    if condition["op"] in ("is null", "is not null"):
        return False
    value = condition["value"]
    values = sorted(value if isinstance(value, list) else [value])
    own = condition["op"] in ("=", "in") and condition.get("code_set") is None
    return not (own and values == sorted(ref.values))


def _by_hand(snapshot, spec: QuerySpec, term: TermKnowledge) -> QuerySpec:
    """The drawn spec with each refer's condition written by hand where its table's rows
    are counted or named (_named_by), for a refer whose column the spec reads in no condition
    holding another value and no breakdown of a level that counts (a row list showing it is none);
    and said to be the term's, of which each of several tables is held to its own share."""
    refs = term.refers
    shares = {ref.table for ref in refs}
    written = spec.model_dump(mode="json")
    level = written["over"] if written.get("over") else written
    places = [
        *written.get("rows_in", []),
        *(level.get("rows_in", []) if level is not written else []),
    ]
    for m in [*written["measures"], *(level["measures"] if level is not written else [])]:
        places += m.get("rows_in", [])
    places += [d["rows_in"] for d in written["dimensions"] if d.get("rows_in")]
    if written.get("during"):
        places.append(written["during"])
    conditions = _conditions(written)
    breakdowns = [
        *(written["dimensions"] if written["measures"] else []),
        *(level["dimensions"] if level is not written and level["measures"] else []),
    ]
    named = {(d["table"], d["column"]) for d in breakdowns}
    metrics = {m.id: m for m in snapshot.metrics}
    counted = [m.get("metric") for m in [*written["measures"], *level["measures"]]]
    for metric in (metrics[i] for i in counted if i in metrics):
        named |= {(metric.table, f.column) for f in metric.filters}  # "iOS 매출" names it

    def lifted(ref: TermRef) -> bool:
        on_it = [c for c in conditions if (c["table"], c["column"]) == (ref.table, ref.column)]
        return (ref.table, ref.column) in named or any(_another_value(c, ref) for c in on_it)

    named_by = {r.table: _named_by(snapshot, written, level, r.table, shares) for r in refs}
    read = [r for r in refs if named_by[r.table] or _read_at(snapshot, written, level, places, r)]
    # One term: lifted on any of its columns, lifted on all (F4).
    if not read or any(lifted(ref) for ref in read):
        return QuerySpec.model_validate(written)
    for ref in refs:
        values = list(ref.values)
        condition = {"table": ref.table, "column": ref.column, "op": "in", "value": values}
        if len(values) == 1:
            condition = {**condition, "op": "=", "value": values[0]}
        if ref.table in _counted(snapshot, level) or level in named_by[ref.table]:
            level["filters"] = [*level["filters"], condition]
        else:
            # A figure's own condition on the table counts its rows there (F3).
            for m in level["measures"]:
                own = any(f.get("table") == ref.table for f in m.get("filters") or [])
                if own or m in named_by[ref.table]:
                    m["filters"] = [*m["filters"], condition]
        for place in places:
            if place.get("table") == ref.table:
                place["filters"] = [*place.get("filters", []), condition]
    return QuerySpec.model_validate({**written, "defaulted": [term.term]})


def _read_at(snapshot, written: dict, level: dict, places: list[dict], ref: TermRef) -> bool:
    """Whether a refer's table is counted somewhere the hand writes it: the level, a
    figure's own condition, a rows_in or a during (the default's places)."""
    return (
        ref.table in _counted(snapshot, level)
        or any(
            f.get("table") == ref.table for m in level["measures"] for f in m.get("filters") or []
        )
        or any(p.get("table") == ref.table for p in places)
    )


def test_a_default_filter_answers_as_the_condition_written_by_hand():
    kinds: Counter = Counter()
    wrong = []
    n = max(200, N // 5)
    for i in range(n):
        c = RandomChooser(SEED * 1_000_003 + i)
        ex = example(c)
        term = _term(c.pick([["aos"], ["ios"], ["aos", "ios"]]))
        known = ex.world.snapshot.model_copy(update={"terms": [term]})
        applied = with_default_filters(known, ex.spec, "")
        if not applied.defaulted:
            kinds["not_applied"] += 1
            continue
        hand = _by_hand(known, ex.spec, term)
        out = differ(known, applied, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash"):
            wrong.append((i, out.kind, out.detail[:200]))
        if out.kind != "match":
            continue
        try:
            expected = interpret(known, hand, ex.world.rows)
        except Undefined as error:
            wrong.append((i, "hand_undefined", str(error)[:200]))
            continue
        if problem := compare(expected, out.actual):
            wrong.append((i, "hand", problem[:200], applied.model_dump_json(exclude_defaults=True)))
        else:
            kinds["hand_match"] += 1
    print("default filter:", dict(kinds))
    # Most draws read no purchases or players (the grammar's other tables): not applied.
    assert kinds["hand_match"] >= n // 8, dict(kinds)
    assert not wrong, wrong[:5]


# A share of one scope that each table may hold: a code of its own, or the column that names the
# player there.
SHARES = {
    PAY: [("platform", ["aos"]), ("platform", ["aos", "ios"]), ("player_id", ["p1", "p2"])],
    LOGINS: [("player_id", ["p1"]), ("player_id", ["p1", "p2"])],
    DAILY: [("grade", ["VIP"]), ("player_id", ["p1", "p2"])],
    PLAYERS: [("country", ["KR"]), ("country", ["KR", "JP"])],
}


@pytest.mark.parametrize("kind", ["own", "case", "calendar", "moved", "inner", "via"])
def test_figures_of_several_tables_are_each_held_to_the_scope_as_the_interpreter_counts(kind):
    """Each table's rows by the share on their own table alone, by those they reach where it has
    none, and refused where they reach none: the figures shown, or made first and counted again."""
    kinds: Counter = Counter()
    wrong = []
    n = max(400, N // 5)
    for i in range(n):
        c = RandomChooser(SEED * 1_000_003 + i)
        ex = across_example(c, kind)
        # A question by player asks for every player, whom no share on them then holds.
        named = kind not in ("inner", "via")
        shares = {t: [s for s in x if named or s[0] != "player_id"] for t, x in SHARES.items()}
        refers = []
        for table in c.subset([t for t, x in shares.items() if x], 2, 3):
            column, values = c.pick(shares[table])
            refers.append(TermRef(table=table, column=column, values=values))
        known = ex.world.snapshot.model_copy(update={"terms": [_scope(refers)]})
        applied = with_default_filters(known, ex.spec, "")
        if not applied.defaulted:
            kinds["not_applied"] += 1
            continue
        out = differ(known, applied, ex.world.rows)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unsupported"):
            wrong.append((i, out.kind, out.detail[:200]))
    print("default filter of several tables:", kind, dict(kinds))
    assert kinds["match"] >= n // 8, dict(kinds)
    assert not wrong, wrong[:5]


# What reads a row that each counted one names, by other than a column those are filtered or broken
# down by: the date its period is of, a window starts from, a time is counted from or rows
# elsewhere are asked from, and what its labels are told by.
READ_ON = {
    "period": parent_date_example,
    "labels": lambda c: condition_example(c, "row_labels"),
    "window": lambda c: shaped_example(c, "window"),
    "between": lambda c: shaped_example(c, "between"),
    "elsewhere": ranged_example,
}
NAMED = {
    PLAYERS: ("country", ["KR", "JP"]),
    HEADS: ("state", ["P", "Q"]),
    PAY: ("platform", ["aos", "ios"]),
}


@pytest.mark.parametrize("kind", list(READ_ON))
def test_rows_no_share_is_on_are_held_by_the_row_they_name_wherever_it_is_read(kind):
    kinds: Counter = Counter()
    wrong = []
    n = max(400, N // 5)
    for i in range(n):
        c = RandomChooser(SEED * 1_000_003 + i)
        ex = READ_ON[kind](c)
        there = [t for t in NAMED if any(x.id == t for x in ex.world.snapshot.tables)]
        if not there:  # A world of other tables, drawn where a period is refused.
            continue
        refers = []
        for table in c.subset(there, 1, 2):
            column, values = NAMED[table]
            refers.append(TermRef(table=table, column=column, values=values[: c.int(1, 2)]))
        term = _scope(refers)
        known = ex.world.snapshot.model_copy(update={"terms": [term]})
        hand, applied = _by_hand(known, ex.spec, term), with_default_filters(known, ex.spec, "")
        out = differ(known, applied, ex.world.rows)
        kinds[out.kind if applied.defaulted else "not_applied"] += 1
        if out.kind == "match" and applied.defaulted != hand.defaulted:
            wrong.append((i, "placed", hand.model_dump_json(exclude_defaults=True)))
        if not applied.defaulted or out.kind == "refused_both":
            continue
        refused = out.kind == "unsupported" and differ(known, ex.spec, ex.world.rows).kind
        if out.kind in ("mismatch", "compiled_undefined", "crash") or refused == "match":
            wrong.append((i, out.kind, out.detail[:200]))
        if out.kind == "match":
            if problem := compare(interpret(known, hand, ex.world.rows), out.actual):
                spec = applied.model_dump_json(exclude_defaults=True)
                wrong.append((i, "hand", problem[:200], spec))
            kinds["named"] += any(_named_alone(known, ex.spec, r.table, term) for r in refers)
    print("default filter by the row named:", kind, dict(kinds))
    assert kinds["named"] >= n // 20, dict(kinds)
    assert not wrong, wrong[:5]


def _named_alone(snapshot, spec: QuerySpec, table: str, term: TermKnowledge) -> bool:
    """Whether the drawn spec reads the table by the row named, and counts none of its rows."""
    written = spec.model_dump(mode="json")
    level = written["over"] if written.get("over") else written
    named = _named_by(snapshot, written, level, table, {r.table for r in term.refers})
    return bool(named) and table not in _counted(snapshot, level)
