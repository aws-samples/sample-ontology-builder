"""A source's queries and profiles run in its warehouse (Athena, in its account's session):
the QueryFactory and ScopedQuery of application.analysis.analysis."""

import threading
import time
from collections.abc import Callable
from typing import Any

from adapters.warehouse.athena import hand_over, run_query
from adapters.warehouse.profile import profile_table
from adapters.warehouse.source_access import session_for
from application.analysis.analysis import QueryFactory, ScopedQuery, Stop
from application.projects.source_access import target_for
from application.projects.source_store import Source
from application.settings import get_settings
from core.analysis.athena import QUERY_TIMEOUT_S, QueryFailed, QueryResult, RowTaker
from core.analysis.profile import ScanMeter, TableProfile
from core.sources.catalog import Table
from core.stopping import Cancelled


def _within(limit: int | None, asked: int | None) -> int | None:
    return min(c for c in (limit, asked) if c is not None) if limit or asked else None


def profile_source_table(source: Source, table: Table, meter: ScanMeter) -> TableProfile:
    return profile_table(session_for(source), target_for(source, get_settings()), table, meter)


# A source's session (and so its Athena client) is kept this long and shared by every
# query of the source and policy: credentials a session assumes last 900 s or more, and
# making one took about 0.4 s a query.
SESSION_KEPT_S = 600.0
_SESSIONS: dict[tuple[Any, ...], tuple[float, Any]] = {}
_SESSIONS_LOCK = threading.Lock()


def _session(source: Source, policy: str | None) -> Any:
    """session_for's session for the source and policy, kept SESSION_KEPT_S."""
    key = (
        session_for,  # the function asked: a replaced one (a test's) keeps its own
        getattr(source, "project_id", ""),
        getattr(source, "id", ""),
        config.model_dump_json()
        if hasattr(config := getattr(source, "config", None), "model_dump_json")
        else repr(config),
        policy,
    )
    now = time.monotonic()
    with _SESSIONS_LOCK:
        kept = _SESSIONS.get(key)
        if kept is not None and now - kept[0] < SESSION_KEPT_S:
            return kept[1]
    made = session_for(source, policy)
    with _SESSIONS_LOCK:
        _SESSIONS[key] = (now, made)
        for stale in [k for k, (at, _) in _SESSIONS.items() if now - at >= SESSION_KEPT_S]:
            del _SESSIONS[stale]
    return made


def source_query(
    source: Source,
    consume: Callable[[int], None],
    max_scanned_bytes: int | None = None,
    *,
    policy: str | None = None,
    stop: Stop | None = None,
    timeout_s: float | None = None,
    rows: RowTaker | None = None,
) -> Callable[[str], QueryResult]:
    """`policy`: the session policy a scoped person's queries are held to by the engine
    (core.sources.scope_policy). `stop`: the question it runs for (QueryFactory). `rows`: who
    is handed every row of the result as it is read; None: the first 50,000 are held and
    returned."""
    session = _session(source, policy)
    target = target_for(source, get_settings())
    within: dict[str, Any] = {
        "timeout_s": QUERY_TIMEOUT_S if timeout_s is None else timeout_s,
        "max_scanned_bytes": max_scanned_bytes,
        "stopped": stop.requested if stop is not None else None,
    }

    def query(sql: str) -> QueryResult:
        try:
            if rows is None:
                result = run_query(session, target, sql, max_rows=50_000, **within)
            else:
                result = hand_over(session, target, sql, rows, **within)
        except (QueryFailed, Cancelled) as error:
            # Billed though it answered nothing: stopped at its cap, its time or by its
            # asker, or failed.
            consume(error.scanned_bytes)
            raise
        consume(result.scanned_bytes)
        return result

    return query


def in_time(asked: float | None) -> dict[str, float]:
    """A query's own time (source_query's `timeout_s`): what its asker gives it, within
    what any query has; nothing when it gives none."""
    return {} if asked is None else {"timeout_s": min(max(1.0, asked), QUERY_TIMEOUT_S)}


def _handed(rows: RowTaker | None) -> dict[str, RowTaker]:
    """Who a query's rows are handed to (source_query's `rows`); nothing when they are held."""
    return {} if rows is None else {"rows": rows}


def capped_query(max_scanned_bytes: int, rows: RowTaker | None = None) -> QueryFactory:
    """source_query that stops a query scanning past `max_scanned_bytes`: for the SQL
    written at question time (an answer, SQL the model wrote, a measurement). `rows`: who is
    handed its rows (an answer read whole)."""

    def factory(
        source: Source,
        consume: Callable[[int], None],
        asked: int | None = None,
        /,
        *,
        stop: Stop | None = None,
        timeout_s: float | None = None,
    ) -> Callable[[str], QueryResult]:
        return source_query(
            source,
            consume,
            _within(max_scanned_bytes, asked),
            stop=stop,
            **_handed(rows),
            **in_time(timeout_s),
        )

    return factory


def scoped_query(max_scanned_bytes: int, rows: RowTaker | None = None) -> ScopedQuery:
    """capped_query's, held to `policy`."""

    def factory(
        source: Source,
        policy: str,
        asked: int | None = None,
        /,
        *,
        stop: Stop | None = None,
        timeout_s: float | None = None,
    ) -> Callable[[str], QueryResult]:
        return source_query(
            source,
            lambda _: None,
            _within(max_scanned_bytes, asked),
            policy=policy,
            stop=stop,
            **_handed(rows),
            **in_time(timeout_s),
        )

    return factory
