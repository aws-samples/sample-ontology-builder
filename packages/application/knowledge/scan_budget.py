"""Reserve known input bounds before parallel reads; release unused bytes on completion."""

import threading


class ScanBudget:
    def __init__(self, limit: int):
        self.limit = limit
        self.used = 0
        self.reserved = 0
        self.stopped = False
        self._changed = threading.Condition()

    def reserve(self, upper: int) -> int:
        if upper < 0:
            raise ValueError("Scan input bound cannot be negative")
        with self._changed:
            while not self.stopped and self.used + self.reserved + upper > self.limit:
                if self.used + upper > self.limit or self.reserved == 0:
                    raise ValueError("Insufficient budget for the known input bound")
                self._changed.wait(timeout=1)
            if self.stopped:
                raise ValueError("Verification stopped after an incomplete or failed read")
            self.reserved += upper
            return upper

    def finish(self, upper: int, actual: int | None, *, known: bool = True) -> None:
        with self._changed:
            self.reserved -= upper
            # Mark unknown billing before releasing waiters, retaining any observed
            # lower bound without treating it as the completed query's final cost.
            if actual is None or not known:
                self.stopped = True
            if actual is not None:
                self.used += actual
                if actual < 0 or actual > upper or self.used > self.limit:
                    self.stopped = True
            self._changed.notify_all()

    def reserve_read(self, input_bytes: int, ceiling: int) -> int:
        """Reserve scan allowance above input size, within the query and total limits.

        Object length is an admission floor, not an exact Athena metering ceiling.
        """
        minimum = max(1, input_bytes)
        if input_bytes < 0 or ceiling < minimum:
            raise ValueError("The physical input does not fit the query ceiling")
        with self._changed:
            while True:
                if self.stopped:
                    raise ValueError("Verification stopped after an incomplete or failed read")
                remaining = self.limit - self.used
                if remaining < minimum:
                    raise ValueError("Insufficient budget for the known input bound")
                available = remaining - self.reserved
                if available >= minimum:
                    allowance = min(ceiling, available)
                    self.reserved += allowance
                    return allowance
                self._changed.wait(timeout=1)

    def stop(self) -> None:
        with self._changed:
            self.stopped = True
            self._changed.notify_all()
