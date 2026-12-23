"""Calls made at once, waited for no longer than the invocation has left."""

import math
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import Future, wait


def in_time[T](
    calls: Iterable[Future[T]], left_s: Callable[[], float]
) -> Iterator[Future[T] | None]:
    """Each of `calls` in its order once it is done, None for one that is not as the time runs
    out: `left_s`, the seconds that may still be waited (none told: as long as it takes)."""
    for call in calls:
        left = left_s()
        wait([call], timeout=None if left == math.inf else max(0.0, left))
        yield call if call.done() else None
