"""What a collection import's documents have cost on the model so far: one counter an
import, added to as each call returns (an atomic add, so lanes reading at once never
lose one), read as each document's turn begins to hold the import to its budget
(Collections.over_budget)."""

import threading
from typing import Protocol


class ImportSpend(Protocol):
    def add(self, project: str, import_id: str, usd: float) -> None: ...
    def get(self, project: str, import_id: str) -> float: ...


class InMemoryImportSpend:
    def __init__(self) -> None:
        self.spent: dict[tuple[str, str], float] = {}
        self.lock = threading.Lock()

    def add(self, project: str, import_id: str, usd: float) -> None:
        with self.lock:
            key = (project, import_id)
            self.spent[key] = self.spent.get(key, 0.0) + usd

    def get(self, project: str, import_id: str) -> float:
        with self.lock:
            return self.spent.get((project, import_id), 0.0)
