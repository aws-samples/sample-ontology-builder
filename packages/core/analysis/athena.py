"""Run one Athena query in the customer's workgroup and account."""

import logging
import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Protocol

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,


log = logging.getLogger(__name__)


# The engine turning a query away for its load, not for the query, as Athena and Trino
# say it: in a failed query's reason, or in a failure's words carried across a Lambda.
BUSY = re.compile(
    r"TOO_MANY_REQUESTS|Throttl|TooManyRequests|Rate exceeded|SlowDown|QUERY_QUEUE_FULL",
    re.IGNORECASE,
)


# A refusal for who asked, not for the data: a role or a session policy without the grant.
_DENIED = re.compile(
    r"AccessDenied|not authorized to perform|Insufficient permissions|UnauthorizedOperation",
    re.IGNORECASE,
)


def outside_the_data(error: BaseException | str) -> str:
    """Why a read failed when the cause is not the data, coded: "access.denied" (a grant
    missing, the read refused) or "engine.busy" (the engine's load, a throttle); "" for
    the data's own (a malformed file, a type its column does not hold)."""
    said = str(error)
    response = getattr(error, "response", None)
    if isinstance(response, dict):
        said += " " + str(response.get("Error", {}).get("Code", ""))
    if _DENIED.search(said):
        return "access.denied"
    if (isinstance(error, QueryFailed) and error.transient) or BUSY.search(said):
        return "engine.busy"
    return ""


class QueryFailed(Exception):
    """A query with no answer. `transient`: the engine could not take or finish it for
    now (its quota, its capacity, a fault of its own), not for the query, so that asked
    again later it may answer; unless said, read from the words as BUSY does.
    `asked_again`: transient, but not to be asked again now (retrying raises it): the
    SDK already asked the API again (a start or a look refused), or the query already
    had its time (stopped at it). `scanned_bytes`: what it scanned before it failed or was
    stopped, as Athena said once it ended: billed though it answered nothing (0: none, or
    not known)."""

    def __init__(
        self,
        message: str = "",
        *,
        transient: bool | None = None,
        asked_again: bool = False,
        scanned_bytes: int = 0,
        billing_known: bool = False,
    ) -> None:
        super().__init__(message)
        self.transient = bool(BUSY.search(message)) if transient is None else transient
        self.asked_again = asked_again
        self.scanned_bytes = scanned_bytes
        self.billing_known = billing_known


class QueryTruncated(QueryFailed):
    """A query that needs every row of its result (an analysis measurement) got only the
    first max_rows: no answer, rather than a quietly partial one."""


class ScanStopped(QueryFailed):
    """A query stopped while it ran for scanning past its cap: no answer, and what it
    scanned (`scanned_bytes`: what Athena said once the stopped query ended, what is
    billed; it counts on past the stop, and a wide scan's count jumps past its cap)."""

    def __init__(self, message: str, scanned_bytes: int, *, billing_known: bool = False) -> None:
        super().__init__(
            message, transient=False, scanned_bytes=scanned_bytes, billing_known=billing_known
        )


class QueryTimedOut(QueryFailed):
    """A query stopped at its time (run_query's timeout_s): no answer, and what it scanned."""


class RowsRefused(QueryFailed):
    """Whoever is handed a result's rows takes no more of them (RowTaker), and why: no answer,
    though the query ran to its end and is billed."""

    def __init__(self, message: str) -> None:
        super().__init__(message, transient=False)

    def billed(self, scanned_bytes: int, billing_known: bool) -> RowsRefused:
        """The same, with what the query had scanned: whoever refuses its rows cannot know it."""
        self.scanned_bytes, self.billing_known = scanned_bytes, billing_known
        return self


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[list[str | None]]
    scanned_bytes: int
    # More rows were there than max_rows: `rows` is the first of them.
    truncated: bool = False
    # Each column's type as the engine says it (decimal(38,2), bigint, date, varchar);
    # empty when not told (a result built by hand, a store that kept only the values).
    types: tuple[str, ...] = ()
    # Explicit, measured results default to known. Live adapters must distinguish a
    # missing statistic from an engine-reported zero, even when the query succeeded.
    billing_known: bool = True


class RowTaker(Protocol):
    """Who is given the rows of a result one at a time, however many they are, none of them
    held (adapters.warehouse.athena.hand_over). Raises RowsRefused to be given no more."""

    def begin(self, columns: list[str], types: tuple[str, ...]) -> None:
        """The query has ended: the columns of the rows that follow, and their types where the
        engine said them."""

    def take(self, row: list[str | None]) -> None: ...


def handing(query: Callable[[str], QueryResult], rows: RowTaker) -> Callable[[str], QueryResult]:
    """`query`, which holds its rows, handing each of them over as one that does not would. A
    result cut at what it may hold is no whole result (QueryTruncated)."""

    def ask(sql: str) -> QueryResult:
        found = cut(query(sql), sql, True)
        try:
            rows.begin(found.columns, found.types)
            for row in found.rows:
                rows.take(row)
        except RowsRefused as error:
            raise error.billed(found.scanned_bytes, found.billing_known) from None
        return replace(found, rows=[])

    return ask


_TABLES = re.compile(r'FROM\s+"?([\w$]+)"?\."?([\w$]+)"?', re.IGNORECASE)


def tables_of(sql: str) -> list[str]:
    """The tables a query reads, as database.table, for a log line."""
    return sorted({f"{d}.{t}" for d, t in _TABLES.findall(sql)})


# How often a running query is looked at: first after POLL_FIRST_S, then each wait
# POLL_GROWTH times the last, up to the call's poll_s. Most queries end within a second
# (a metric's plan: 0.46 s at the median), which a fixed second made cost a second and
# more. GetQueryExecution's quota is the account's, shared with the customer's own work:
# 500 calls a second (replenishment, burst multiplier 1; Service Quotas, athena, default).
# At most about 20 queries run at once in an account (its concurrent-query limit), so
# polling them all at the fastest, 5 a second, is 100 calls a second, a fifth of it; a
# throttled look waits twice as long before the next, up to poll_s.
POLL_FIRST_S = 0.2
POLL_GROWTH = 1.5
# A transient failure is asked again this many times in all (retrying), after waits that
# double from a second.
RETRY_TRIES = 3


# How long a stopped query is looked at for what it scanned once it ends: Athena goes on
# counting past StopQueryExecution, and what it counts is billed (a wide ORC table: 15.5 GB
# seen at a 5 GB cap's stop, 66.0 GB once cancelled).
STOPPED_WAIT_S = 30.0


# How often a running query asks whether its question was stopped (`stopped`, a read of
# the question's record): a stop waits this long at most before the query is stopped.
STOP_LOOK_S = 2.0


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


# How long a query may run before it is stopped (run_query): a caller that must end by a
# time of its own (a publish within its invocation) starts none with less left than this.
QUERY_TIMEOUT_S = 240


@dataclass(frozen=True)
class AthenaTarget:
    workgroup: str
    output_location: str
    catalog: str = "AwsDataCatalog"


def retrying(query: Callable[[str], QueryResult]) -> Callable[[str], QueryResult]:
    """`query`, asked again after a wait while it fails transient, RETRY_TRIES times in
    all, the last failure raised; one failed for the query itself is raised at once. Each
    wait is cut by up to half at random, so that queries a pool asked together and the
    engine turned away together do not come back together.

    What the SDK asked the API again already (asked_again) is raised at once too: a start
    refused (the SDK's retries sent one ClientRequestToken, filled once per start, so they
    started at most one query), and a look refused, whose query may still be running: a
    new start would run it twice. So is a query stopped at its time, which had it. No
    token of our own is shared across these tries: a started query that failed would be
    handed back, failed, for the same token."""

    def ask(sql: str) -> QueryResult:
        for attempt in range(RETRY_TRIES):
            try:
                return query(sql)
            except QueryFailed as error:
                if not error.transient or error.asked_again or attempt == RETRY_TRIES - 1:
                    raise
                _sleep(2**attempt * random.uniform(0.5, 1.0))
        raise AssertionError("unreachable")

    return ask


def every_row(query: Callable[[str], QueryResult]) -> Callable[[str], QueryResult]:
    """`query` for a measurement that needs every row: a cut result raises QueryTruncated."""
    return lambda sql: cut(query(sql), sql, True)


def cut(result: QueryResult, sql: str, whole: bool) -> QueryResult:
    """A truncated result as it is, or (`whole`) the failure it is."""
    if not result.truncated or not whole:
        return result
    tables = ", ".join(tables_of(sql)) or "?"
    log.error("query result cut at %d rows, refused as partial: %s", len(result.rows), tables)
    raise QueryTruncated(
        f"결과가 {len(result.rows)}행에서 잘려 전부 읽지 못했습니다 ({tables}): "
        "부분 결과로 재지 않습니다.",
        scanned_bytes=result.scanned_bytes,
        billing_known=result.billing_known,
    )
