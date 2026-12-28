"""Questions of the parts of dates (D61), and of the times of day a condition writes (D64), answer
as the interpreter counts: each case of date_generator.py drawn at least DATE_DRAWS times, of days
and hours a table stores as a timestamp or as text, of rows of none, over midnight, of a snapshot's
days and beside every other thing a question asks. Where a question is left to another path
(`plan.unplanned`), it is by a reason named here and no other.

    KNORIA_ORACLE=1 mise exec -- uv run pytest \
        packages/core/tests/oracle/test_date_differential.py -m oracle -s
"""

import os
from collections import Counter

import pytest

from oracle.date_generator import AS_DAYS, DATE_CASES, SAID_AS, WRITTEN, date_draws
from oracle.engine import differ

ON = os.environ.get("KNORIA_ORACLE") == "1"
N = int(os.environ.get("KNORIA_ORACLE_EXAMPLES", "1000"))
SEED = int(os.environ.get("KNORIA_ORACLE_SEED", "0"))
# Each case, at least this often (a tenth of a survey's examples, up to 200).
DATE_DRAWS = max(50, min(200, N // 10))

pytestmark = [
    pytest.mark.oracle,
    pytest.mark.skipif(not ON, reason="the oracle runs with KNORIA_ORACLE=1"),
]

# Where a question of days is left to another path, by the place told (plan.unplanned).
LEFT = {
    "dimensions[0]": "a snapshot's count by a part of its day",
    "dimensions[0].fill": "empty buckets filled beside a part of the bucketed date",
    "filters": "buckets left out that nothing measured bounds, or too many of them",
    "measures": "figures of one snapshot of different days, by a bucket of its day",
    "measures[0].filters": "a snapshot's count of its day beside something else",
    "measures[0].gap": "the row before of the days asked, of no period",
    "measures[1]": "a figure along time beside a part of its date",
    "o.shelves.base_dt": "a snapshot asked of its days in part",
    "time.text_form": "a funnel's steps, or the row before, in the order of a text; or a time of"
    " day asked of a text seen to write several forms, or none",
    "time.days_among_times": "a list of days and times of day together",
}
# The least share of each case both sides answer and answer alike.
LEAST = dict.fromkeys(DATE_CASES, 0.5) | {"no_part": 0.0}


def test_every_question_of_a_part_of_a_date_answers_as_the_interpreter_counts():
    kinds: Counter = Counter()
    features: Counter = Counter()
    left: Counter = Counter()
    wrong = []
    for seed, case, ex in date_draws(DATE_DRAWS, SEED):
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[(case, out.kind)] += 1
        features.update(ex.features)
        if out.kind == "unplanned":
            left[(case, out.detail)] += 1
        elif out.kind not in ("match", "refused_both", "uncovered"):
            wrong.append((case, seed, out.kind, out.detail[:200], out.refusal[:200]))
    print("date draws:", dict(kinds))
    print("date left:", dict(left))
    print("date features:", dict(sorted(features.items())))
    assert not wrong, wrong[:5]
    assert {place for _, place in left} <= set(LEFT)
    for case in DATE_CASES:
        assert kinds[(case, "match")] >= LEAST[case] * DATE_DRAWS, case
    assert kinds[("no_part", "refused_both")] == DATE_DRAWS
    # Every part, operator and way of writing a time was drawn.
    for name in (
        *(f"date.part.{p}" for p in WRITTEN),
        *(f"date.by.{p}" for p in WRITTEN),
        *(f"date.clock.{form}" for form in ("timestamp", "iso", "iso_t", "compact")),
        *(f"date.shelf.{form}" for form in ("iso", "compact", "date")),
        *(f"date.op.{op}" for op in ("=", "!=", "in", "not in", ">", ">=", "<", "<=")),
        *(f"date.op.{op}" for op in ("between", "is null", "is not null")),
        *(f"date.night.{kind}" for kind in ("any_of", "none_of", "hour_of_day", "time_of_day")),
        *(f"date.snapshot.by.{grain}" for grain in ("month", "week", "day", "year")),
        "date.no_part.between",
        *(f"date.moment.said.{how}" for how in SAID_AS),
        *(f"date.moment.days.{how}" for how in (*AS_DAYS, "but")),
        *(f"date.moment.op.{op}" for op in ("=", "!=", "in", "not in", "<", "<=", ">", ">=")),
        *(f"date.moment.where.{place}" for place in ("filters", "own", "any_of", "none_of")),
        *(f"date.moment.seen.{texts}" for texts in ("as written", "none", "both")),
        *(f"date.moment.clock.{form}" for form in ("timestamp", "iso", "iso.z", "iso_t.z")),
        *(f"date.moment.{more}" for more in ("op.between", "clock.compact", "among_days")),
        *(f"date.moment.beside_a_day.{end}" for end in ("first", "last")),
    ):
        assert features[name] > 0, name
