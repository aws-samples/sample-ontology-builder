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


CLASSES = {"K-phase1-first-day-trend": phase1_first_day_trend}


def known(ex: Example, out: Outcome, compiler: str) -> str:
    """The named class of a difference, or "" (it fails)."""
    return next((name for name, test in CLASSES.items() if test(ex, out, compiler)), "")
