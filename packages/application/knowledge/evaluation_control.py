"""A private evaluation's time, cancellation and aggregate warehouse budget."""

import json
import math
import threading
import time
from collections.abc import Callable
from typing import Any

from application.analysis.analysis import QueryFactory, ScopedQuery, Stop
from application.artifacts import ArtifactStore
from application.knowledge.evaluation_models import EvaluationRun
from application.knowledge.evaluation_store import EvaluationRepository
from application.projects.source_store import Source
from core.analysis.athena import QueryFailed, QueryResult
from core.bedrock import price_of, tokens_of, usd
from core.query.execution_trace import waited_ms
from core.stopping import Cancelled
from core.stopping import check as check_stopped

WRITE_SECONDS = 30
MODEL_SECONDS = 80
RUNS_AS = {"EvaluationControl": ("api", "worker")}


def _within_time(timeout_s: float | None) -> dict[str, float]:
    """A query's own time, told its factory only when it has one."""
    return {} if timeout_s is None else {"timeout_s": timeout_s}


class PauseEvaluation(Cancelled):
    """A checkpoint boundary, not a failed reference case."""


class StopEvaluation(Cancelled):
    """Cancellation, a deleted project or a lost lease."""


class BudgetExhausted(Cancelled):
    """No further warehouse query may begin."""


class PrivateArtifacts:
    """Read operational inputs; keep the newest-data measurement in this execution."""

    def __init__(self, source: ArtifactStore) -> None:
        self.source = source
        self.local: dict[str, str] = {}

    @property
    def newest_frozen(self) -> bool:
        return bool(getattr(self.source, "newest_frozen", False))

    @property
    def measurement_day(self) -> Any:
        return getattr(self.source, "measurement_day", None)

    def get_json(self, key: str) -> str:
        return self.local[key] if key in self.local else self.source.get_json(key)

    def put_json(self, key: str, body: str) -> None:
        # The newest-data measurement, and a private question's timings (execution_trace).
        if (
            not key.endswith("/newest.json")
            and "/traces/" not in key
            and "/calculations/" not in key
        ):
            raise RuntimeError("평가는 운영 산출물을 저장하지 않습니다.")
        self.local[key] = body

    def delete(self, key: str) -> None:
        raise RuntimeError("평가는 운영 산출물을 삭제하지 않습니다.")


class EvaluationControl:
    def __init__(
        self,
        store: EvaluationRepository,
        run: EvaluationRun,
        remaining_s: Callable[[], float],
        project_open: Callable[[str], bool],
    ) -> None:
        self.store, self.run, self.remaining_s = store, run, remaining_s
        self.project_open = project_open
        self._lock = threading.RLock()
        # The scan budget's reservations settle under the lock; a query waiting for room
        # is woken by each one settled.
        self._settled = threading.Condition(self._lock)
        self._checked_at = -1.0
        self._stopped = False
        # Set by the invocation's own thread (pause): every later check hands on.
        self._paused = False
        # Whether a query was refused for the run's spent budget: a refusal an answer's
        # own run caught (an agent's data question ends cancelled) still ends the run.
        self.exhausted = False
        self.stop = Stop(run.project_id, run.id, self.stopped)
        self.diagnostic_cleanup: Callable[[str], object] | None = None

    def reserve_model(self, request: dict[str, Any]) -> tuple[int, str, bool]:
        model = request.get("modelId", "")
        price = price_of(model)
        if price is None:
            if self.run.max_model_micros is not None:
                self.exhausted = True
                raise BudgetExhausted()
            return 0, model, False
        blocks = [
            *request.get("system", []),
            *request.get("toolConfig", {}).get("tools", []),
            *(b for message in request.get("messages", []) for b in message.get("content", [])),
        ]
        long_cache = any(b.get("cachePoint", {}).get("ttl") == "1h" for b in blocks)
        bound = math.ceil(
            len(json.dumps(request, ensure_ascii=False, default=str).encode())
            * max(price.write, 2 * price.input)
            + int(request.get("inferenceConfig", {}).get("maxTokens", 8000)) * price.output
        )
        with self._lock:
            self.check(MODEL_SECONDS)
            used = (
                self.run.model_spent_micros
                + self.run.model_reserved_micros
                + self.run.model_unknown_micros
            )
            if self.run.max_model_micros is not None and used + bound > self.run.max_model_micros:
                self.exhausted = True
                raise BudgetExhausted()
            self.run.model_reserved_micros += bound
            self.store.budget(self.run)
        return bound, model, long_cache

    def finish_model(self, ticket: tuple[int, str, bool], response: Any | None) -> None:
        bound, model, long_cache = ticket
        usage = response.get("usage") if isinstance(response, dict) else None
        cost = usd(tokens_of(usage), model) if usage else None
        price = price_of(model)
        if cost is not None and price is not None and long_cache:
            long_tokens = (
                sum(
                    part.get("inputTokens", 0)
                    for part in usage["cacheDetails"]
                    if part.get("ttl") == "1h"
                )
                if "cacheDetails" in usage
                else usage.get("cacheWriteInputTokens", 0)
            )
            cost += long_tokens * max(0, 2 * price.input - price.write) / 1_000_000
        with self._lock:
            self.run.model_reserved_micros -= bound
            if cost is None:
                self.run.model_unknown_micros += bound
            else:
                self.run.model_spent_micros += math.ceil(cost * 1_000_000)
            self.store.budget(self.run)

    def pause(self) -> None:
        """Hand the run on at every answer's next check: its invocation ends, its state
        written (the wave's deadline or memory guard, evaluation_runner)."""
        self._paused = True

    def check(self, minimum_s: float = 0) -> None:
        # Provider calls use a bounded client. Start none that cannot leave a write margin.
        if self._paused or self.remaining_s() <= WRITE_SECONDS + minimum_s:
            raise PauseEvaluation()
        now = time.monotonic()
        if now - self._checked_at >= 0.5:
            self._stopped = not self.project_open(self.run.project_id) or self.store.stopped(
                self.run
            )
            self._checked_at = now
        if self._stopped:
            raise StopEvaluation()

    def stopped(self) -> bool:
        try:
            self.check()
            return False
        except Cancelled:
            return True

    def client(self, factory: Callable[[], Any]) -> Callable[[], Any]:
        control = self

        class Client:
            def __getattr__(self, name: str) -> Any:
                return getattr(factory(), name)

            def converse(self, **kwargs: Any) -> Any:
                check_stopped(None)  # a path its answer did not wait for asks nothing more
                control.check(MODEL_SECONDS)
                value = factory().converse(**kwargs)
                control.check()
                return value

        return lambda: Client()

    def _query(
        self,
        build: Callable[[int, Stop], Callable[[str], QueryResult]],
        sql: str,
        asked: int | None,
    ) -> QueryResult:
        # A model may plan queries in parallel. The lock is held only to reserve a
        # query's cap and to settle what it scanned, never while it runs: the caps of the
        # queries running together never exceed what the run has left, and a query waits
        # for those running to settle rather than start with less than it would get
        # after them.
        waited = time.monotonic()
        with self._settled:
            while True:
                self.check()
                left = self.run.max_scan_bytes - self.run.scanned_bytes - self.run.unknown_bytes
                if left <= 0:
                    self.exhausted = True
                    raise BudgetExhausted()
                wanted = min(left, asked) if asked is not None else left
                query_cap = self.run.runtime.get("scan_limit_bytes")
                if isinstance(query_cap, int) and query_cap > 0:
                    wanted = min(wanted, query_cap)
                free = left - self.run.reserved_bytes
                if free >= wanted or self.run.reserved_bytes == 0:
                    cap = min(wanted, free)
                    break
                self._settled.wait(timeout=1.0)
            self.run.reserved_bytes += cap
            self.store.budget(self.run)
        waited_ms(round((time.monotonic() - waited) * 1000, 3))

        def settle(scanned: int | None) -> None:
            with self._settled:
                if scanned is None:
                    # No final meter: retain the reservation as unknown expenditure.
                    self.run.unknown_bytes += cap
                else:
                    self.run.scanned_bytes += scanned
                self.run.reserved_bytes -= cap
                self.store.budget(self.run)
                self._settled.notify_all()

        try:
            result = build(cap, self.stop)(sql)
        except (QueryFailed, Cancelled) as error:
            settle(error.scanned_bytes)
            self.check()
            raise
        except Exception:
            settle(None)
            raise
        settle(result.scanned_bytes)
        self.check()
        return result

    def factory(self, original: QueryFactory) -> QueryFactory:
        def factory(
            source: Source,
            consume: Callable[[int], None],
            asked: int | None = None,
            /,
            *,
            stop: Stop | None = None,
            timeout_s: float | None = None,
        ) -> Callable[[str], QueryResult]:
            within = _within_time(timeout_s)
            return lambda sql: self._query(
                lambda cap, control: original(source, consume, cap, stop=control, **within),
                sql,
                asked,
            )

        return factory

    def scoped(self, original: ScopedQuery | None) -> ScopedQuery | None:
        if original is None:
            return None

        def factory(
            source: Source,
            policy: str,
            asked: int | None = None,
            /,
            *,
            stop: Stop | None = None,
            timeout_s: float | None = None,
        ) -> Callable[[str], QueryResult]:
            within = _within_time(timeout_s)
            return lambda sql: self._query(
                lambda cap, control: original(source, policy, cap, stop=control, **within),
                sql,
                asked,
            )

        return factory
