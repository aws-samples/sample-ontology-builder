"""Memory counterpart of the transactional source revision in the project's table."""

import threading
from collections import defaultdict


class SourceEpoch:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.values: dict[str, int] = defaultdict(int)

    def read(self, project: str) -> int:
        with self.lock:
            return self.values[project]

    def advance(self, project: str) -> None:
        with self.lock:
            self.values[project] += 1
