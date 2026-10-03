"""Classes of difference ruled and scheduled: each named with its finding and its fix unit,
by a predicate narrow enough that any other difference still fails (d5, 2026-10-04).

Found by the base world's draws (its members table moved every seed): each reproduces on
main's code (a2fab2cc), so each is a defect the oracle had not drawn yet, not one the base
world made. A class leaves this list with its fix.
"""

import hashlib
import json

from oracle.causes import without_lookback
from oracle.engine import Outcome, compare, differ
from oracle.generator import Example


def lookback_from_rows(ex: Example, out: Outcome, compiler: str) -> bool:
    """K-lookback-from-rows (both compilers; fix unit 79): with no period and a calendar
    from the rows, a figure read back from the first bucket is NULL, not the bucket
    before's value its own data covers (§2.3 rule 3). The other figures are right."""
    if out.kind != "mismatch" or ex.spec.period is not None:
        return False
    plain = without_lookback(ex.spec)
    return plain is not None and differ(ex.world.snapshot, plain, ex.world.rows, compiler).kind == (
        "match"
    )


def other_date_calendar(ex: Example, out: Outcome, compiler: str) -> bool:
    """K-other-date-calendar (the plan; fix unit 79): buckets by a date that is not an
    event table's own time span only the rows' first to last bucket (§2.3); the plan fills
    the question's period, 0 in the buckets outside it. The interpreter's rows are all in
    the plan's, and every other row is of figures 0."""
    if compiler != "plan" or out.kind != "mismatch" or out.expected is None or not out.actual:
        return False
    snapshot = ex.world.snapshot
    other = [
        d
        for d in ex.spec.dimensions
        if d.time_grain
        and d.column
        and (
            snapshot.table(d.table).role != "event"
            or next(c for c in snapshot.table(d.table).columns if c.name == d.column).role != "time"
        )
    ]
    if not other:
        return False
    zero = [r for r in out.actual if all(v in (0, 0.0) for v in r[len(ex.spec.dimensions) :])]
    rest = [r for r in out.actual if r not in zero]
    return bool(zero) and compare(out.expected, rest) is None


def drawn(ex: Example) -> str:
    """A digest of one draw: its spec and its rows."""
    text = json.dumps(
        [
            ex.spec.model_dump(mode="json"),
            {t: [list(map(str, r)) for r in rows] for t, rows in sorted(ex.world.rows.items())},
        ],
        sort_keys=True,
    )
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# K-funnel-one-moment (both compilers; fix unit 4f): of two rows of one subject at one
# moment, the interpreter orders them by every column, so a column no step reads decides
# which step takes which row (4f, 2026-10-04: the tie order, not a reused row). Pinned to
# its draws until the fix: a predicate on the reading would also hide a reused row.
FUNNEL_ONE_MOMENT = frozenset({"bfd0271a6759bd7f"})  # the base world's survey seed 7944


def funnel_one_moment(ex: Example, out: Outcome, compiler: str) -> bool:
    return ex.spec.funnel is not None and out.kind == "mismatch" and drawn(ex) in FUNNEL_ONE_MOMENT


def phase1_metric_rows_in_top(ex: Example, out: Outcome, compiler: str) -> bool:
    """K-phase1-metric-rows_in-top (phase 1; fix unit 8e): a metric's figure with rows_in
    on its own table, absent, under a top per group: phase 1 counts rows the rows_in
    keeps none of."""
    s = ex.spec
    return (
        compiler == "phase1"
        and out.kind == "mismatch"
        and s.top_per_group is not None
        and any(
            m.metric
            and any(
                not r.present
                and r.table == next(x.table for x in ex.world.snapshot.metrics if x.id == m.metric)
                for r in m.rows_in
            )
            for m in s.measures
        )
    )


CLASSES = {
    "K-lookback-from-rows": lookback_from_rows,
    "K-other-date-calendar": other_date_calendar,
    "K-funnel-one-moment": funnel_one_moment,
    "K-phase1-metric-rows_in-top": phase1_metric_rows_in_top,
}


def known(ex: Example, out: Outcome, compiler: str) -> str:
    """The named class of a difference, or "" (it fails)."""
    return next((name for name, test in CLASSES.items() if test(ex, out, compiler)), "")
