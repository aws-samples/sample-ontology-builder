"""A ceiling on what a measurement spends on the model, kept in code, not by estimate.

A bench's model client is wrapped: each call's cost is added from its usage at the proxy
prices (input, cache write, cache read, output), and the call that would pass the
ceiling is not made: BudgetSpent is raised before it, with what was spent. A call made
holds its bound against the ceiling until it returns (then its cost), so calls in
parallel cannot pass it together, whatever the workers (2026-10-04: $4.69 against $1.80
on six cold writes a side at once, the bound of each counted only on return). The next
call's cost is bounded from its prompt: the part before its cache point read (a prefix
this client sent within the cache's five minutes) or written (one it did not), the rest
at the input price, a fifth again for the estimate's error, and every answer token.

Why a ceiling in code: two measurements on 2026-09-29 spent past what was approved (a
prefill probe $5.2 against $3; a linking bench $9.5 against $1-3). The second ran its
first calls in parallel, so each wrote the same cold prefix at once, and a prompt that
changes each question is a new write each call; an estimate that counted reads alone
missed both. So: warm a prefix with one call before calling in parallel (warmed()).
"""

import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

from core.query.context import estimated_tokens, prompt_text

if TYPE_CHECKING:
    from core.bedrock import Price

# How long a written prefix is read from the cache (Bedrock's default).
CACHE_S = 300


class BudgetSpent(Exception):
    """The next call would pass the ceiling: not made."""


def priced(model_id: str) -> Price:
    """`model_id`'s price; a model without one is refused: no ceiling could hold."""
    # Dollars a million tokens: the one table, by model (core.bedrock.PRICES). Read when
    # a call is priced, not when this is imported: prompt-ab's base worker imports this
    # file over the base's core, which may predate the table by model.
    from core.bedrock import price_of

    price = price_of(model_id)
    if price is None:
        raise BudgetSpent(f"{model_id}: no price in core.bedrock.PRICES, so no ceiling holds")
    return price


def cost(usage: dict[str, int], model_id: str) -> float:
    from core.bedrock import tokens_of, usd

    priced(model_id)
    return usd(tokens_of(usage), model_id) or 0.0


class Budgeted:
    """`client` with a ceiling of `max_usd` on what its converse calls cost."""

    def __init__(self, client: Any, max_usd: float, *, conservative: bool = False) -> None:
        self.client, self.max_usd = client, max_usd
        self.conservative, self.unknown = conservative, 0.0
        self.spent = 0.0
        # The bounds of the calls made and not yet returned: counted against the ceiling
        # until each is settled to its cost, so calls in parallel cannot pass it together.
        self.held = 0.0
        self.calls = 0
        # Each prefix sent (the request up to its cache point), by when.
        self.sent: dict[int, float] = {}
        self._lock = threading.Lock()

    def bound(self, request: dict[str, Any]) -> float:
        """The most the call can cost (at its model's price)."""
        price = priced(request.get("modelId", ""))
        if self.conservative:
            # Cache hits are not guaranteed. Bound unknown tokenization by UTF-8
            # bytes and never spend an unknown failed response again.
            blocks = [*request.get("system", []), *request.get("toolConfig", {}).get("tools", [])]
            long = any(block.get("cachePoint", {}).get("ttl") == "1h" for block in blocks)
            input_price = max(price.input, 2 * price.input if long else price.write)
            return (
                (len(prompt_text(request).encode()) + 1024) * input_price
                + int(request.get("inferenceConfig", {}).get("maxTokens", 4000)) * price.output
            ) / 1_000_000
        system = request.get("system", [])
        cut = next((i for i, b in enumerate(system) if "cachePoint" in b), len(system))
        prefix = prompt_text({**request, "system": system[:cut], "messages": []})
        rest = prompt_text({"system": system[cut:], "messages": request.get("messages", [])})
        warm = time.monotonic() - self.sent.get(hash(prefix), -1e9) < CACHE_S
        cached = estimated_tokens(prefix) * (price.read if warm else price.write)
        most = int(request.get("inferenceConfig", {}).get("maxTokens", 4000))
        bound: float = (
            1.2 * (cached + estimated_tokens(rest) * price.input) + most * price.output
        ) / 1_000_000
        return bound

    def _sent(self, request: dict[str, Any]) -> None:
        system = request.get("system", [])
        cut = next((i for i, b in enumerate(system) if "cachePoint" in b), len(system))
        prefix = prompt_text({**request, "system": system[:cut], "messages": []})
        self.sent[hash(prefix)] = time.monotonic()

    def converse(self, **request: Any) -> Any:
        with self._lock:
            most = self.bound(request)
            if self.spent + self.held + self.unknown + most > self.max_usd:
                raise BudgetSpent(
                    f"stopped before call {self.calls + 1}: ${self.spent:.2f} spent of "
                    f"${self.max_usd:.2f}"
                    + (f", ${self.held:.2f} held by calls not returned" if self.held else "")
                )
            self.held += most
            self.calls += 1
        try:
            response = self.client.converse(**request)
        except BaseException:
            with self._lock:
                self.held -= most  # a call that failed is charged nothing here
                if self.conservative:
                    self.unknown += most
            raise
        if self.conservative and not response.get("usage"):
            with self._lock:
                self.held -= most
                self.unknown += most
            return response
        spent = cost(response.get("usage", {}), request.get("modelId", ""))
        with self._lock:
            self.held -= most
            self.spent += spent
            self._sent(request)
        return response


def warmed[T, R](items: Sequence[T], one: Callable[[T], R], workers: int = 4) -> list[R]:
    """`one` over `items`: the first alone (its prompt's prefix written once), the rest
    in parallel (reading it)."""
    if not items:
        return []
    first = one(items[0])
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return [first, *pool.map(one, items[1:])]
