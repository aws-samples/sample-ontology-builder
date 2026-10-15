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

    def finish(self, upper: int, actual: int | None) -> None:
        with self._changed:
            self.reserved -= upper
            if actual is None:
                self.stopped = True
            else:
                self.used += actual
                if actual < 0 or actual > upper or self.used > self.limit:
                    self.stopped = True
            self._changed.notify_all()

    def stop(self) -> None:
        with self._changed:
            self.stopped = True
            self._changed.notify_all()
