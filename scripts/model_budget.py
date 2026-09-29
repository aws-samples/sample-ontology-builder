"""A ceiling on what a measurement spends on the model, kept in code, not by estimate.

A bench's model client is wrapped: each call's cost is added from its usage at the proxy
prices (input, cache write, cache read, output), and the call that would pass the
ceiling is not made: BudgetSpent is raised before it, with what was spent. The next
call's cost is bounded by the larger of: its prompt (every token a cache write, half
again for the estimate's error on text unlike a catalog) with its maxTokens, and the
dearest call so far.

Why a ceiling in code: two measurements on 2026-09-29 spent past what was approved (a
prefill probe $5.2 against $3; a linking bench $9.5 against $1-3). The second ran its
first calls in parallel, so each wrote the same cold prefix at once, and a prompt that
changes each question is a new write each call; an estimate that counted reads alone
missed both. So: warm a prefix with one call before calling in parallel (warmed()).
"""

import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from knoria_core.query.context import estimated_tokens, prompt_text

# Dollars a million tokens: the Sonnet-class list prices, as the reports use them.
PRICES = {"input": 3.0, "write": 3.75, "read": 0.30, "output": 15.0}


class BudgetSpent(Exception):
    """The next call would pass the ceiling: not made."""


def cost(usage: dict[str, int]) -> float:
    return (
        usage.get("inputTokens", 0) * PRICES["input"]
        + usage.get("cacheWriteInputTokens", 0) * PRICES["write"]
        + usage.get("cacheReadInputTokens", 0) * PRICES["read"]
        + usage.get("outputTokens", 0) * PRICES["output"]
    ) / 1_000_000


class Budgeted:
    """`client` with a ceiling of `max_usd` on what its converse calls cost."""

    def __init__(self, client: Any, max_usd: float) -> None:
        self.client, self.max_usd = client, max_usd
        self.spent = 0.0
        self.calls = 0
        self.dearest = 0.0
        self._lock = threading.Lock()

    def bound(self, request: dict[str, Any]) -> float:
        """The most the call can cost: its whole prompt written, every answer token."""
        prompt = 1.5 * estimated_tokens(prompt_text(request))
        most = int(request.get("inferenceConfig", {}).get("maxTokens", 4000))
        bound: float = (prompt * PRICES["write"] + most * PRICES["output"]) / 1_000_000
        return max(bound, self.dearest)

    def converse(self, **request: Any) -> Any:
        with self._lock:
            if self.spent + self.bound(request) > self.max_usd:
                raise BudgetSpent(
                    f"stopped before call {self.calls + 1}: ${self.spent:.2f} spent of "
                    f"${self.max_usd:.2f}"
                )
            self.calls += 1
        response = self.client.converse(**request)
        spent = cost(response.get("usage", {}))
        with self._lock:
            self.spent += spent
            self.dearest = max(self.dearest, spent)
        return response


def warmed[T, R](items: Sequence[T], one: Callable[[T], R], workers: int = 4) -> list[R]:
    """`one` over `items`: the first alone (its prompt's prefix written once), the rest
    in parallel (reading it)."""
    if not items:
        return []
    first = one(items[0])
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return [first, *pool.map(one, items[1:])]
