"""Classes of difference ruled and scheduled: each named with its finding and its fix unit,
by a predicate narrow enough that any other difference still fails (d5, 2026-10-04).

Found by the base world's draws (its members table moved every seed): each reproduces on
main's code (a2fab2cc), so each is a defect the oracle had not drawn yet, not one the base
world made. A class leaves this list with its fix.
"""

from oracle.engine import Outcome
from oracle.generator import Example


def _own_bucketed(dimensions) -> bool:
    raw = {(d.table, d.column) for d in dimensions if d.column and not d.time_grain and not d.bins}
    return any(d.time_grain and (d.table, d.column) in raw for d in dimensions)


def time_bucket_beside_its_own_column(ex: Example, out: Outcome, compiler: str) -> bool:
    """K-time-bucket-own-column (both compilers; fix unit 79, after adfa3adf's revert): a
    time bucket beside a breakdown on its own column's raw value (§2.3, d5 2026-10-05: the
    calendar's groups are the breakdowns apart from its time column). The calendar is
    crossed with that raw value, rows no data can hold (oracle 5319)."""
    s = ex.spec
    return out.kind == "mismatch" and (
        _own_bucketed(s.dimensions) or (s.over is not None and _own_bucketed(s.over.dimensions))
    )


CLASSES = {"K-time-bucket-own-column": time_bucket_beside_its_own_column}


def known(ex: Example, out: Outcome, compiler: str) -> str:
    """The named class of a difference, or "" (it fails)."""
    return next((name for name, test in CLASSES.items() if test(ex, out, compiler)), "")
