"""Classes of difference ruled and scheduled: each named with its finding and its fix unit,
by a predicate narrow enough that any other difference still fails (d5, 2026-10-04).

Found by the base world's draws (its members table moved every seed): each reproduces on
main's code (a2fab2cc), so each is a defect the oracle had not drawn yet, not one the base
world made. A class leaves this list with its fix.
"""

from oracle.engine import Outcome
from oracle.generator import Example


def phase1_first_day_trend(ex: Example, out: Outcome, compiler: str) -> bool:
    """K-phase1-first-day-trend (phase 1; fix unit: its deletion, step 5): new subjects
    bucketed by their first day, an inner query's, as written in a text date: phase 1
    reads the inner first day as no date, every bucket NULL. The plan answers it
    (2026-10-07)."""
    return compiler == "phase1" and out.kind == "mismatch" and "over.first_day_trend" in ex.features


def plan_calendar_other_date_cover(ex: Example, out: Outcome, compiler: str) -> bool:
    """K-calendar-other-date-cover (the plan's, and phase 1's; fix unit (g), after the
    5a+5b+(f) batch; goes when (g) lands). A day breakdown on a date other than the
    partition key, no period: the plan bounds the calendar by the partition's cover, and a
    row whose bucketed date lies past it is lost (oracle 10k on d7cf0f68, guided 1359:
    shipped 08-23 beyond paid_on's 08-03). Live has it too (main c03ff303)."""
    spec = ex.spec
    return (
        out.kind == "mismatch"
        and out.detail.startswith("missing ")
        and spec.period is None
        and "dimension.second_date" in ex.features
        and "pay_time.partition" in ex.features
    )


def interpreter_presence_calendar(ex: Example, out: Outcome, compiler: str) -> bool:
    """K-presence-calendar (the interpreter's; d5's ruling 2026-10-07: a presence group is
    a breakdown, crossed with the calendar; fixed in the oracle with unit (g), and goes
    then). A breakdown of rows elsewhere (있음/없음) beside a day bucket: the plan writes
    the calendar's row of 0 for the 없음 group, the interpreter writes none (guided 4991).
    The 없음 group's own rows are in both answers alike."""
    spec = ex.spec
    return (
        compiler == "plan"
        and out.kind == "mismatch"
        and out.detail.startswith("extra ('없음', ")
        and any(d.rows_in is not None for d in spec.dimensions)
        and any(d.time_grain for d in spec.dimensions)
    )


CLASSES = {
    "K-phase1-first-day-trend": phase1_first_day_trend,
    "K-calendar-other-date-cover": plan_calendar_other_date_cover,
    "K-presence-calendar": interpreter_presence_calendar,
}


def known(ex: Example, out: Outcome, compiler: str) -> str:
    """The named class of a difference, or "" (it fails)."""
    return next((name for name, test in CLASSES.items() if test(ex, out, compiler)), "")
