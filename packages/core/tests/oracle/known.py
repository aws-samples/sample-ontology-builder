"""Classes of difference ruled and scheduled: each named with its finding and its fix unit,
by a predicate narrow enough that any other difference still fails (d5, 2026-10-04).

Found by the base world's draws (its members table moved every seed): each reproduces on
main's code (a2fab2cc), so each is a defect the oracle had not drawn yet, not one the base
world made. A class leaves this list with its fix.
"""

from collections.abc import Callable

from oracle.engine import Outcome
from oracle.generator import Example

# None open: the last, phase 1's first-day trend, left with phase 1.
CLASSES: dict[str, Callable[[Example, Outcome], bool]] = {}


def known(ex: Example, out: Outcome) -> str:
    """The named class of a difference, or "" (it fails)."""
    return next((name for name, test in CLASSES.items() if test(ex, out)), "")
