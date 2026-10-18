"""Bounded, lossless page bytes; concurrent pages share one serialization."""

from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import Future
from threading import RLock


class KnowledgeReadCache:
    def __init__(self, budget: int = 32_000_000) -> None:
        self.budget = budget
        self.size = 0
        self.values: OrderedDict[str, bytes] = OrderedDict()
        self.pending: dict[str, Future[bytes]] = {}
        self.lock = RLock()

    def get(self, key: str, build: Callable[[], bytes]) -> bytes:
        with self.lock:
            if key in self.values:
                self.values.move_to_end(key)
                return self.values[key]
            waiting = self.pending.get(key)
            if waiting is None:
                waiting = Future()
                self.pending[key] = waiting
                owner = True
            else:
                owner = False
        if not owner:
            return waiting.result()
        try:
            result = build()
            with self.lock:
                if len(result) <= self.budget:
                    self.values[key] = result
                    self.size += len(result)
                    while self.size > self.budget:
                        self.size -= len(self.values.popitem(last=False)[1])
                waiting.set_result(result)
            return result
        except BaseException as error:
            waiting.set_exception(error)
            raise
        finally:
            with self.lock:
                self.pending.pop(key, None)
