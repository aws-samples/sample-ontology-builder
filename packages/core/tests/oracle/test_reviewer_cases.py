"""The interpreter against the reviewer's hand-computed cases (2026-09-27, p1c: time,
period, period2, rows, cross): synthetic knowledge and rows, no customer data, each with
the value the reviewer worked out by hand. It runs no compiler; it is part of the normal
suite and prints how many cases match.

reviewer_cases.jsonl holds each case as data: the snapshot and spec as the models dump
them, rows with dates tagged ({"d": ...}, {"t": ...}), the hand value ("refuse" for a
refusal), and how it is compared: rows (unordered, engine.compare), funnel (the subjects
reached per step), last (the newest row of a series cut to ROWS_SHOWN), subset (the hand
rows are among the answer's). Where a later decision superseded the hand value, the
case's `decision` names it and the expectation follows it.
"""

import copy
import json
from collections import Counter
from datetime import date, datetime
from pathlib import Path

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.spec import QuerySpec
from oracle.engine import _row_same, compare
from oracle.interpreter import Undefined, interpret

CASES = Path(__file__).resolve().parent / "reviewer_cases.jsonl"
PASSING = ("match", "refusal match", "uncovered")


def _value(v):
    if isinstance(v, dict) and set(v) == {"d"}:
        return date.fromisoformat(v["d"])
    if isinstance(v, dict) and set(v) == {"t"}:
        return datetime.fromisoformat(v["t"])
    if isinstance(v, list):
        return [_value(x) for x in v]
    return v


def _rows(rows: list) -> list[tuple]:
    return [tuple(_value(r)) for r in rows]


def verdict(case: dict) -> tuple[str, str]:
    """The case's class and, when it fails, why."""
    snapshot = KnowledgeSnapshot.model_validate(case["snapshot"])
    spec = QuerySpec.model_validate(case["spec"])
    rows = {t: _rows(rs) for t, rs in case["rows"].items()}
    expected = case["expected"]
    try:
        answer = interpret(snapshot, spec, rows)
    except Undefined as error:
        if not error.strict:
            return "uncovered", error.code
        if expected == "refuse" or case["refuse_ok"]:
            return "refusal match", ""
        return "interpreter-only refusal", str(error)
    if expected == "refuse":
        return "answered where refusal expected", repr([r.values for r in answer.rows])[:300]
    hand = _rows(expected)
    mode = case["mode"]
    if mode == "funnel":
        got = [r.values[2] for r in answer.rows]
        want = [r[0] for r in hand]
        return ("match", "") if got == want else ("mismatch", f"reached {got}, by hand {want}")
    if mode == "last":
        newest = max(answer.rows, key=lambda r: r.values[0])
        ok = len(hand) == 1 and _row_same(newest.values, hand[0])
        return ("match", "") if ok else ("mismatch", f"newest {newest.values}, by hand {hand}")
    if mode == "subset":
        missing = [h for h in hand if not any(_row_same(r.values, h) for r in answer.rows)]
        return ("match", "") if not missing else ("mismatch", f"missing {missing}")
    unordered = copy.copy(answer)
    if not case["keep_order"]:
        unordered.order = None  # a hand list is written in no particular order
    why = compare(unordered, hand)
    if why is None:
        return "match", ""
    return "mismatch", f"{why} | interpreter {[r.values for r in answer.rows]}"[:500]


def test_the_interpreter_gives_the_reviewer_s_hand_values():
    cases = [json.loads(line) for line in CASES.read_text().splitlines() if line.strip()]
    results = [(c, *verdict(c)) for c in cases]
    table = Counter(kind for _, kind, _ in results)
    print(f"\nreviewer cases: {len(cases)}")
    for kind, n in table.most_common():
        print(f"  {n:>4}  {kind}")
    superseded = sum(1 for c in cases if c["decision"])
    print(f"  ({superseded} expectations follow a later decision; see `decision`)")
    failed = [(c["case"], kind, why) for c, kind, why in results if kind not in PASSING]
    assert not failed, "\n".join(f"{kind}: {name}: {why}" for name, kind, why in failed)
