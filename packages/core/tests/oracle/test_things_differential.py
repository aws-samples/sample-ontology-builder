"""Questions that ask of each row what its thing has elsewhere (D62), of a month of it (D63), anew
by the date the question reads the row by (D65), and by the column its rows are of it by (D56),
answer as the interpreter counts: each case of things_generator.py drawn at least THINGS_DRAWS
times, written by hand and as a document's definition held. Where a question is left to another path
(`plan.unplanned`) or sent back, it is by a reason named here and no other.

    KNORIA_ORACLE=1 mise exec -- uv run pytest \
        packages/core/tests/oracle/test_things_differential.py -m oracle -s
"""

import os
from collections import Counter

import pytest

from core.query.plan.held import collapsed, placed
from oracle.engine import Outcome, differ
from oracle.things_generator import (
    CLOCKS,
    LEFT_AT,
    SAID_DAYS,
    THINGS_CASES,
    TOLD_CASES,
    things_draws,
    told_draws,
)

ON = os.environ.get("KNORIA_ORACLE") == "1"
N = int(os.environ.get("KNORIA_ORACLE_EXAMPLES", "1000"))
SEED = int(os.environ.get("KNORIA_ORACLE_SEED", "0"))
# Each case, at least this often (a tenth of a survey's examples, up to 200).
THINGS_DRAWS = max(50, min(200, N // 10))

pytestmark = [
    pytest.mark.oracle,
    pytest.mark.skipif(not ON, reason="the oracle runs with KNORIA_ORACLE=1"),
]

# Which cases leave a question to another path, and why (plan.unplanned).
LEFT = {
    "left": "where a condition on the row's thing has no plan (things_generator.LEFT_AT)",
    "anew": "whose month is asked: the question reads the rows by two dates",
    "whose": "whose the rows a thing is told by are, by a row kept in a partition for each day",
}
# What the compiler sends back that the definition tables answer.
SENT_BACK = {"rows_in.not_yet": "a day, a week or a month the data does not reach yet"}
# What the definition tables say nothing of, whatever is asked of a row's thing.
NOT_COVERED = {
    "gap.same_moment": "which of two rows of one moment is the one before",
    "over.uncovered_period": "an inner question of days the data does not reach",
    "condition.unreachable": "a column of a thing the rows name by two columns, neither told",
}
# The least share of each case both sides answer and answer alike.
LEAST = {case: 0.7 for case in (*THINGS_CASES, *TOLD_CASES)} | {"left": 0.0}


def _wrong(out: Outcome) -> bool:
    if out.kind == "unsupported":
        return out.refusal.split(":")[0] not in SENT_BACK
    if out.kind == "uncovered":
        return out.detail not in NOT_COVERED
    return out.kind not in ("match", "refused_both", "unplanned")


def _drawn(features: Counter, *names: str) -> None:
    for name in names:
        assert features[f"things.{name}"] > 0, name


def test_every_question_of_a_rows_thing_answers_as_the_interpreter_counts():
    kinds: Counter = Counter()
    features: Counter = Counter()
    left: Counter = Counter()
    wrong = []
    for seed, case, ex in things_draws(THINGS_DRAWS, SEED):
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[(case, out.kind)] += 1
        features.update(ex.features if out.kind == "match" else ())
        if out.kind == "unplanned":
            left[(case, out.detail)] += 1
            features.update(f for f in ex.features if f.startswith("things.left."))
        elif _wrong(out):
            wrong.append((case, seed, out.kind, out.detail[:200], out.refusal[:200]))
    print("things draws:", dict(kinds))
    print("things left:", dict(left))
    print("things features:", dict(sorted(features.items())))
    assert not wrong, wrong[:5]
    assert {case for case, _ in left} <= set(LEFT)
    assert kinds[("left", "unplanned")] == THINGS_DRAWS
    for case in THINGS_CASES:
        assert kinds[(case, "match")] >= LEAST[case] * THINGS_DRAWS, case
    # Every way of asking it, of counting by it and of saying which of its days was answered.
    _drawn(
        features,
        *(f"clock.{c}" for c in CLOCKS),
        *("ruled", "two_dates", "any", "one", "made", "share", "present.True", "present.False"),
        *(f"op.{op}" for op in ("=", "!=", ">", ">=", "<", "<=")),
        *(f"of.{a}" for a in ("count", "sum", "avg", "min", "max", "count_distinct", "median")),
        *(f"rows.o.{t}" for t in ("stays", "chores", "helpers", "kept")),
        *(f"in.{place}" for place in ("filters", "own", "classes")),
        *(f"tree.{kind}" for kind in ("any_of", "all_of", "none_of", "nested")),
        *("otherwise.True", "otherwise.False", "classes.share", "along.filled"),
        *(f"bucket.{grain}" for grain in ("day", "week", "month")),
        *(f"after.{n}" for n in (0, 1, 2)),
        *("of_day.its own", "of_day.its hut", "anew.by_another_date"),
        *(f"whose.{by}" for by in ("hut_id", "first_id", "belongs")),
        *("each.shown", "each.counted", "each.its_own"),
        *(f"along.{op}" for op in ("previous", "running_total", "moving_average", "change_rate")),
        *("before.previous", "before.year_ago", "overall.all", "overall.within"),
        *("across.own", "across.both", "over.kept", "over.classes"),
        *(f"snapshot.{how}" for how in ("counted", "newest", "states", "its day", "its month")),
        *(f"left.{how}" for how in LEFT_AT),
    )


def test_a_definition_told_by_each_things_rows_answers_as_the_interpreter_reads_it():
    """The interpreter writes each definition in its place by itself; and a spec it is placed in is
    the one written, placed again the same."""
    kinds: Counter = Counter()
    features: Counter = Counter()
    sent: Counter = Counter()
    wrong = []
    for seed, case, ex, held in told_draws(THINGS_DRAWS, SEED):
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows, held)
        kinds[(case, out.kind)] += 1
        features.update(ex.features if out.kind == "match" else ())
        if _wrong(out) or out.kind == "unplanned":
            wrong.append((case, seed, out.kind, out.detail[:200], out.refusal[:200]))
        found = placed(ex.spec, held)
        if found.undated:
            assert (found.spec, out.undefined) == (ex.spec, "held.rows_undated"), (case, seed)
            sent[case] += 1
            continue
        assert collapsed(found.spec) == ex.spec, (case, seed)
        assert placed(found.spec, held).spec == found.spec, (case, seed)
    print("told draws:", dict(kinds))
    print("told features:", dict(sorted(features.items())))
    assert not wrong, wrong[:5]
    for case in TOLD_CASES:
        assert kinds[(case, "match")] >= LEAST[case] * THINGS_DRAWS, case
    # Which days are meant is asked of each that says none, but of a number of the question's rows.
    assert set(sent) == {*TOLD_CASES} - {"figures"}
    for name in (
        *(f"told.days.{days}" for days in SAID_DAYS),
        *(f"told.within.{days}" for days in ("question", "ever")),
        *(f"told.in.{how}" for how in ("alone", "none_of", "any_of", "own")),
    ):
        assert features[name] > 0, name
