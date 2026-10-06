"""What an analysis stage's measuring reads may scan, and which of them start.

A read starts only when its upper bound (scan_estimate.upper_bound: the partitions it
keeps, whole) fits what its budget has left. One whose bound is past what is left, or not
known, is not started, coded (`over_budget`, `unbounded`). Athena's per-query stop is
polled, and a wide parallel scan's count jumps: a stopped query had read 6 to 30 times
its cap by then (2 GB cap, 64.7 GB billed; 2026-10-06). The cap a read that starts is
given (what is left) is a backstop, not the line. What a read is billed, answered or
not, is taken off what is left.
"""

from collections.abc import Callable
from typing import Literal

from knoria_core.analysis.athena import QueryFailed, QueryResult

Held = Literal["over_budget", "unbounded"]


class ReadBudget:
    """One stage's budget, read down by what each of its reads is billed."""

    def __init__(
        self, budget_bytes: int, query_within: Callable[[int], Callable[[str], QueryResult]]
    ) -> None:
        self.left = budget_bytes
        self.query_within = query_within

    def held(self, bound: int | None) -> Held | None:
        """Why a read of upper bound `bound` is not started; None when it fits."""
        if bound is None:
            return "unbounded"
        if self.left <= 0 or bound > self.left:
            return "over_budget"
        return None

    def why(self, bound: int | None) -> str:
        """A read held, in words: its bound against what was left."""
        if bound is None:
            return "upper bound not known: a table it reads has no partition size"
        return f"upper bound {bound} bytes past the {max(self.left, 0)} bytes left"

    def run(self, sql: str) -> QueryResult:
        """`sql` run within what is left, its billed bytes taken off, answered or failed."""
        try:
            result = self.query_within(self.left)(sql)
        except QueryFailed as error:
            self.left -= error.scanned_bytes
            raise
        self.left -= result.scanned_bytes
        return result
