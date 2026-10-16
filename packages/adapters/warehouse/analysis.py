"""A source's queries and profiles run in its warehouse (Athena, in its account's session):
the QueryFactory and ScopedQuery of application.analysis.analysis."""

from collections.abc import Callable

from adapters.warehouse.athena import run_query
from adapters.warehouse.profile import profile_table
from adapters.warehouse.source_access import session_for
from application.analysis.analysis import QueryFactory, ScopedQuery, Stop
from application.projects.source_access import target_for
from application.projects.source_store import Source
from application.settings import get_settings
from core.analysis.athena import QUERY_TIMEOUT_S, QueryFailed, QueryResult
from core.analysis.profile import ScanMeter, TableProfile
from core.sources.catalog import Table
from core.stopping import Cancelled


def _within(limit: int | None, asked: int | None) -> int | None:
    return min(c for c in (limit, asked) if c is not None) if limit or asked else None


def profile_source_table(source: Source, table: Table, meter: ScanMeter) -> TableProfile:
    return profile_table(session_for(source), target_for(source, get_settings()), table, meter)


def source_query(
    source: Source,
    consume: Callable[[int], None],
    max_scanned_bytes: int | None = None,
    *,
    policy: str | None = None,
    stop: Stop | None = None,
    timeout_s: float = QUERY_TIMEOUT_S,
) -> Callable[[str], QueryResult]:
    """`policy`: the session policy a scoped person's queries are held to by the engine
    (core.sources.scope_policy). `stop`: the question it runs for (QueryFactory)."""
    session = session_for(source, policy)
    target = target_for(source, get_settings())

    def query(sql: str) -> QueryResult:
        try:
            result = run_query(
                session,
                target,
                sql,
                max_rows=50_000,
                timeout_s=timeout_s,
                max_scanned_bytes=max_scanned_bytes,
                stopped=stop.requested if stop is not None else None,
            )
        except (QueryFailed, Cancelled) as error:
            # Billed though it answered nothing: stopped at its cap, its time or by its
            # asker, or failed.
            consume(error.scanned_bytes)
            raise
        consume(result.scanned_bytes)
        return result

    return query


def capped_query(max_scanned_bytes: int) -> QueryFactory:
    """source_query that stops a query scanning past `max_scanned_bytes`: for the SQL
    written at question time (an answer, SQL the model wrote, a measurement)."""

    def factory(
        source: Source,
        consume: Callable[[int], None],
        asked: int | None = None,
        /,
        *,
        stop: Stop | None = None,
    ) -> Callable[[str], QueryResult]:
        return source_query(source, consume, _within(max_scanned_bytes, asked), stop=stop)

    return factory


def scoped_query(max_scanned_bytes: int) -> ScopedQuery:
    """capped_query's, held to `policy`."""

    def factory(
        source: Source, policy: str, asked: int | None = None, /, *, stop: Stop | None = None
    ) -> Callable[[str], QueryResult]:
        return source_query(
            source, lambda _: None, _within(max_scanned_bytes, asked), policy=policy, stop=stop
        )

    return factory
