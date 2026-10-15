"""A question its asker stopped while it was answered.

The asker's stop is recorded on the question (the question store); the answer loop asks
for it between its paths and between its queries, and a query running when it comes is
stopped in Athena (adapters.warehouse.athena.run_query). What is raised then is Cancelled.
"""

from collections.abc import Callable

# Whether the question's asker has stopped it, asked of where the stop is recorded.
Stopped = Callable[[], bool]


class Cancelled(BaseException):
    """The question was stopped: raised through the answer to the runner, which ends the
    question cancelled. A BaseException, as asyncio's CancelledError is: every path's own
    failure is caught and passed on (`except Exception`), and a stop is no failure of a
    path, to be read again or tried by the next one. `scanned_bytes`: what a query it
    stopped had scanned once it ended, billed though it answered nothing (0: none)."""

    def __init__(self, scanned_bytes: int = 0, *, billing_known: bool = False) -> None:
        super().__init__("question.cancelled")
        self.scanned_bytes = scanned_bytes
        self.billing_known = billing_known


def check(stopped: Stopped | None) -> None:
    """Raise Cancelled when the question is stopped."""
    if stopped is not None and stopped():
        raise Cancelled()
