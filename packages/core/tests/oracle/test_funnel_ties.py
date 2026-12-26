"""D7's rows of one moment: a funnel's answer is a function of the columns it reads. Rows
tied in time are ordered by what the steps read of their table (its subject, time and
the steps' conditions' columns), in the table's column order, each by its type, NULL
last: never by a column the question does not read, a verified key included. On the
interpreter and the compiler alike; part of the normal suite.

Drawn by the base-world oracle (seed 7944): an unread platform column, NULL on one of
two rows of a day, decided which the middle step took."""

from datetime import date, datetime

import pytest

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.spec import Condition, Funnel, QuerySpec, Step
from oracle.engine import execute
from oracle.interpreter import interpret

PAY = "f.pay"


def _pay(*, key: bool = False, first: ColumnKnowledge | None = None) -> KnowledgeSnapshot:
    columns = [
        ColumnKnowledge(name="txn_id", type="string", role="identifier"),
        ColumnKnowledge(name="paid_on", type="date", role="time"),
        ColumnKnowledge(name="player_id", type="string", role="identifier"),
        ColumnKnowledge(name="platform", type="string", role="code"),
        ColumnKnowledge(name="amt", type="double", role="measure"),
    ]
    table = TableKnowledge(
        id=PAY,
        source_id="s",
        database="f",
        name="pay",
        role="event",
        columns=[*([first] if first else []), *columns],
        key_columns=["txn_id"] if key else [],
        key_verified=key,
    )
    return KnowledgeSnapshot.model_validate(
        {
            "project_id": "p",
            "version": 1,
            "created_at": "2026-10-04T00:00:00Z",
            "analysis_runs": [],
            "tables": [table.model_dump()],
            "joins": [],
            "code_domains": [],
            "concepts": [],
            "metrics": [],
        }
    )


def _amt(op: str, value: str) -> Condition:
    return Condition(table=PAY, column="amt", op=op, value=value)


def _funnel(*steps: list[Condition]) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        funnel=Funnel(
            table=PAY,
            subject="player_id",
            time="paid_on",
            steps=[Step(label=f"s{i}", filters=f) for i, f in enumerate(steps)],
        ),
    )


# s0 a payment of 5 or more, s1 any payment, s2 one of 5 or more again: the middle step
# takes one of the two payments of 7/06; the one it takes decides the last.
REPEAT = _funnel([_amt(">=", "5")], [], [_amt(">=", "5")])
ROWS = [
    ("t3", date(2026, 7, 2), "p1", "aos", 10.0),
    ("t2", date(2026, 7, 6), "p1", None, 1.0),
    ("t1", date(2026, 7, 6), "p1", "ios", 5.0),
]


def _reached(snapshot: KnowledgeSnapshot, spec: QuerySpec, rows: list[tuple]) -> dict:
    data = {PAY: rows}
    got = {"interpreter": [r.values[2] for r in interpret(snapshot, spec, data).rows]}
    answer, _, _ = execute(snapshot, spec, data)
    got["plan"] = [r[2] for r in answer]
    return got


def _all(reached: list[int]) -> dict:
    return {"interpreter": reached, "plan": reached}


def test_rows_of_one_moment_are_ordered_by_what_the_steps_read():
    # amt 1 before amt 5 on 7/06: the middle step takes amt 1, the last amt 5.
    assert _reached(_pay(), REPEAT, ROWS) == _all([1, 1, 1])


@pytest.mark.parametrize(
    "platforms", [("aos", None, "ios"), ("aos", "ios", None), ("x", "zz", "a")]
)
def test_a_column_the_question_does_not_read_moves_no_count(platforms):
    rows = [(*r[:3], p, r[4]) for r, p in zip(ROWS, platforms, strict=True)]
    assert _reached(_pay(), REPEAT, rows) == _all([1, 1, 1])
    # Nor one the table holds before every other.
    noise = ColumnKnowledge(name="aaa", type="string", role="attribute")
    first = [(n, *r) for n, r in zip(("b", "c", "a"), rows, strict=True)]
    assert _reached(_pay(first=noise), REPEAT, first) == _all([1, 1, 1])


def test_a_verified_key_tells_rows_apart_but_does_not_order_them():
    # The key orders amt 5 (t1) before amt 1 (t2): it is not read, so it moves nothing.
    assert _reached(_pay(key=True), REPEAT, ROWS) == _all([1, 1, 1])


def test_tied_values_are_ordered_by_their_type():
    # 5 before 10 as numbers ('10.0' before '5.0' as text): the first step takes 5,
    # leaving 10 to the second.
    spec = _funnel([], [_amt(">=", "10")])
    rows = [
        ("t1", date(2026, 7, 6), "p1", "aos", 10.0),
        ("t2", date(2026, 7, 6), "p1", "aos", 5.0),
    ]
    assert _reached(_pay(), spec, rows) == _all([1, 1])


def test_a_step_written_as_a_day_is_taken_again_on_another_day_whatever_came_between():
    """Seed 1227003779: paid on a day, called at 23:00 of it, and paid once more on that day. The
    second payment is on the day of the call, and on that of the first: it is no payment again."""
    calls = TableKnowledge(
        id="f.calls",
        source_id="s",
        database="f",
        name="calls",
        role="event",
        columns=[
            ColumnKnowledge(name="called_at", type="timestamp", role="time"),
            ColumnKnowledge(name="player_id", type="string", role="identifier"),
        ],
    )
    known = _pay()
    known = known.model_copy(update={"tables": [*known.tables, calls]})
    paid, called = Step(label="paid"), Step(label="called", table=calls.id, time="called_at")
    funnel = Funnel(table=PAY, subject="player_id", time="paid_on", steps=[paid, called, paid])
    days = [("p1", 6), ("p1", 6), ("p2", 6), ("p2", 8)]
    data = {
        PAY: [(f"t{i}", date(2026, 7, d), p, "aos", 1.0) for i, (p, d) in enumerate(days)],
        calls.id: [(datetime(2026, 7, 6, 23), "p1"), (datetime(2026, 7, 8, 23), "p2")],
    }
    spec = QuerySpec(answerable=True, funnel=funnel)
    assert [r.values[2] for r in interpret(known, spec, data).rows] == [2, 2, 1]
    assert [r[2] for r in execute(known, spec, data)[0]] == [2, 2, 1]


def test_the_question_s_own_conditions_narrow_the_rows_and_order_none():
    # Both platforms kept: which comes first is the steps' amounts', not the platform's.
    platforms = Condition(table=PAY, column="platform", op="in", value=["aos", "ios"])
    spec = REPEAT.model_copy(update={"filters": [platforms]})
    rows = [
        ("t3", date(2026, 7, 2), "p1", "aos", 10.0),
        ("t2", date(2026, 7, 6), "p1", "ios", 1.0),
        ("t1", date(2026, 7, 6), "p1", "aos", 5.0),
    ]
    assert _reached(_pay(), spec, rows) == _all([1, 1, 1])
