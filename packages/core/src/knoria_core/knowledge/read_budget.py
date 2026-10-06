"""What an analysis stage's measuring reads may scan, read down as each is billed, and how
each read's upper bound stood against what was left when it started.

Athena's per-query stop is polled, and a wide parallel scan's count jumps: a stopped query
had read 6 to 30 times its cap by then (2 GB cap, 64.7 GB billed; 2026-10-06). So a read's
upper bound (scan_estimate.upper_bound: the partitions it keeps, whole) is recorded beside
it, with a note when it was past what was left (`over_bound`) or not known (`unbounded`).
The note holds no read back: the whole-partition bound is far above what a columnar read
scans (24.3 GiB bound, 2.9 GiB scanned; 2026-10-06), and the reads it would hold measure
what answers depend on (scope values, time semantics). A read is held only when nothing
is left; the cap it starts with (what is left) is its stop. What a read is billed,
answered or not, is taken off what is left.
"""

from collections.abc import Callable
from typing import Literal

from knoria_core.analysis.athena import QueryFailed, QueryResult

Note = Literal["over_bound", "unbounded"]


def bound_note(bound: int | None, left: int) -> Note | None:
    """How a read's upper bound stood against what was left: past it, not known, or within."""
    if bound is None:
        return "unbounded"
    return "over_bound" if bound > left else None


class ReadBudget:
    """One stage's budget, read down by what each of its reads is billed."""

    def __init__(
        self, budget_bytes: int, query_within: Callable[[int], Callable[[str], QueryResult]]
    ) -> None:
        self.left = budget_bytes
        self.query_within = query_within

    @property
    def spent(self) -> bool:
        """Nothing is left: a read is not started."""
        return self.left <= 0

    def note(self, bound: int | None) -> Note | None:
        return bound_note(bound, self.left)

    def run(self, sql: str) -> QueryResult:
        """`sql` run within what is left, its billed bytes taken off, answered or failed."""
        try:
            result = self.query_within(self.left)(sql)
        except QueryFailed as error:
            self.left -= error.scanned_bytes
            raise
        self.left -= result.scanned_bytes
        return result
