"""Run one Athena query in the customer's workgroup and account."""

import json
import logging
import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from knoria_core.stopping import Cancelled, Stopped

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "run_query": ("api", "customer", "worker"),
    # Reads a stopped query's billed bytes for run_query, in its session.
    "_billed_once_stopped": ("api", "customer", "worker"),
}


log = logging.getLogger(__name__)


# The engine turning a query away for its load, not for the query, as Athena and Trino
# say it: in a failed query's reason, or in a failure's words carried across a Lambda.
_BUSY = re.compile(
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
    if (isinstance(error, QueryFailed) and error.transient) or _BUSY.search(said):
        return "engine.busy"
    return ""


class QueryFailed(Exception):
    """A query with no answer. `transient`: the engine could not take or finish it for
    now (its quota, its capacity, a fault of its own), not for the query, so that asked
    again later it may answer; unless said, read from the words as _BUSY does.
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
    ) -> None:
        super().__init__(message)
        self.transient = bool(_BUSY.search(message)) if transient is None else transient
        self.asked_again = asked_again
        self.scanned_bytes = scanned_bytes


class QueryTruncated(QueryFailed):
    """A query that needs every row of its result (an analysis measurement) got only the
    first max_rows: no answer, rather than a quietly partial one."""


class ScanStopped(QueryFailed):
    """A query stopped while it ran for scanning past its cap: no answer, and what it
    scanned (`scanned_bytes`: what Athena said once the stopped query ended, what is
    billed; it counts on past the stop, and a wide scan's count jumps past its cap)."""

    def __init__(self, message: str, scanned_bytes: int) -> None:
        super().__init__(message, transient=False, scanned_bytes=scanned_bytes)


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
_THROTTLED = {"ThrottlingException", "TooManyRequestsException", "RequestLimitExceeded"}
# A transient failure is asked again this many times in all (retrying), after waits that
# double from a second.
RETRY_TRIES = 3


def _refused_for_now(error: ClientError | BotoCoreError) -> bool:
    """An API call refused by the service's quota or its own fault, or never delivered
    (a connection): not by what was asked."""
    if isinstance(error, BotoCoreError):
        return True
    response = error.response
    code = response.get("Error", {}).get("Code")
    status = response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
    return code in _THROTTLED or code == "InternalServerException" or status >= 500


def _failed_for_now(execution: dict, reason: str) -> bool:
    """A query that failed for the engine, by Athena's own word (AthenaError: retryable,
    or category 1, SYSTEM) or its reason's; one it names the query's own (2, USER) or
    another (3, OTHER) is the query's."""
    error = execution["Status"].get("AthenaError", {})
    return (
        error.get("Retryable") is True
        or error.get("ErrorCategory") == 1
        or bool(_BUSY.search(reason))
    )


def _queued_mostly(execution: dict) -> bool:
    """A query stopped at its time spent more of it waiting for capacity (QUEUED) than
    running: the account's load, not the query, which asked again may run in time."""
    if execution["Status"]["State"] == "QUEUED":
        return True
    statistics = execution.get("Statistics", {})
    queued = int(statistics.get("QueryQueueTimeInMillis", 0))
    return queued > int(statistics.get("EngineExecutionTimeInMillis", 0))


# How long a stopped query is looked at for what it scanned once it ends: Athena goes on
# counting past StopQueryExecution, and what it counts is billed (2026-10-06, a wide ORC
# table: 15.5 GB seen at a 5 GB cap's stop, 66.0 GB once cancelled).
STOPPED_WAIT_S = 30.0


def _billed_once_stopped(athena: Any, execution_id: str, seen: int, poll_s: float) -> int:
    """What a stopped query scanned once it ended (at least what was seen at the stop; if
    it does not end within STOPPED_WAIT_S, the most seen by then)."""
    deadline = _now() + STOPPED_WAIT_S
    wait = min(POLL_FIRST_S, poll_s)
    while True:
        try:
            execution = athena.get_query_execution(QueryExecutionId=execution_id)["QueryExecution"]
        except ClientError:
            execution = None  # throttled or refused: looked at again until the deadline
        if execution is not None:
            scanned = int(execution.get("Statistics", {}).get("DataScannedInBytes", 0))
            seen = max(seen, scanned)
            if execution["Status"]["State"] in {"SUCCEEDED", "FAILED", "CANCELLED"}:
                return seen
        if _now() > deadline:
            log.warning("athena.stop_unconfirmed %s", json.dumps({"query": execution_id}))
            return seen
        _sleep(wait)
        wait = min(wait * POLL_GROWTH, max(poll_s, POLL_FIRST_S))


# How often a running query asks whether its question was stopped (`stopped`, a read of
# the question's record): a stop waits this long at most before the query is stopped.
STOP_LOOK_S = 2.0


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _now() -> float:
    return time.monotonic()


# How long a query may run before it is stopped (run_query): a caller that must end by a
# time of its own (a publish within its invocation) starts none with less left than this.
QUERY_TIMEOUT_S = 240


@dataclass(frozen=True)
class AthenaTarget:
    workgroup: str
    output_location: str
    catalog: str = "AwsDataCatalog"


def run_query(
    session: boto3.Session,
    target: AthenaTarget,
    sql: str,
    *,
    max_rows: int = 5000,
    timeout_s: float = QUERY_TIMEOUT_S,
    poll_s: float = 1.0,
    max_scanned_bytes: int | None = None,
    whole: bool = False,
    stopped: Stopped | None = None,
) -> QueryResult:
    """Looked at while it runs as POLL_FIRST_S says, up to every `poll_s`.
    `max_scanned_bytes`: a query that scans more is stopped while it runs (the
    customer's workgroup may set no cutoff of its own). A result of more than `max_rows`
    rows keeps the first of them and says so (truncated); with `whole`, it raises
    QueryTruncated instead. `stopped`: whether the question it runs for was stopped,
    asked every STOP_LOOK_S while it runs; stopped, the query is stopped in Athena and
    Cancelled raised with what it scanned once it ended (billed)."""
    athena = session.client("athena")
    try:
        execution_id = athena.start_query_execution(
            QueryString=sql,
            QueryExecutionContext={"Catalog": target.catalog},
            WorkGroup=target.workgroup,
            ResultConfiguration={"OutputLocation": target.output_location},
        )["QueryExecutionId"]
    except (ClientError, BotoCoreError) as error:
        raise QueryFailed(
            f"query did not start: {error}", transient=_refused_for_now(error), asked_again=True
        ) from error

    deadline = _now() + timeout_s
    wait = min(POLL_FIRST_S, poll_s)
    looked = _now()
    while True:
        if stopped is not None and _now() - looked >= STOP_LOOK_S:
            looked = _now()
            if stopped():
                athena.stop_query_execution(QueryExecutionId=execution_id)
                raise Cancelled(_billed_once_stopped(athena, execution_id, 0, poll_s))
        try:
            execution = athena.get_query_execution(QueryExecutionId=execution_id)["QueryExecution"]
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") not in _THROTTLED:
                raise QueryFailed(
                    f"query could not be looked at: {error}",
                    transient=_refused_for_now(error),
                    asked_again=True,
                ) from error
            if _now() > deadline:
                # Its time spent turned away by the account's quota: not the query's.
                athena.stop_query_execution(QueryExecutionId=execution_id)
                raise QueryFailed(
                    f"query timed out after {timeout_s:.0f}s",
                    transient=True,
                    asked_again=True,
                    scanned_bytes=_billed_once_stopped(athena, execution_id, 0, poll_s),
                ) from error
            wait = min(wait * 2, poll_s)
            _sleep(wait)
            continue
        state = execution["Status"]["State"]
        if state in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            break
        if _now() > deadline:
            athena.stop_query_execution(QueryExecutionId=execution_id)
            seen = int(execution.get("Statistics", {}).get("DataScannedInBytes", 0))
            raise QueryFailed(
                f"query timed out after {timeout_s:.0f}s",
                transient=_queued_mostly(execution),
                asked_again=True,
                scanned_bytes=_billed_once_stopped(athena, execution_id, seen, poll_s),
            )
        so_far = int(execution.get("Statistics", {}).get("DataScannedInBytes", 0))
        if max_scanned_bytes is not None and so_far > max_scanned_bytes:
            athena.stop_query_execution(QueryExecutionId=execution_id)
            raise ScanStopped(
                f"쿼리가 스캔 상한({max_scanned_bytes / 1024**3:.0f}GB)을 넘어 멈췄습니다. "
                "기간이나 조건을 좁혀 주세요.",
                _billed_once_stopped(athena, execution_id, so_far, poll_s),
            )
        _sleep(wait)
        wait = min(wait * POLL_GROWTH, poll_s)

    scanned = int(execution.get("Statistics", {}).get("DataScannedInBytes", 0))
    if state != "SUCCEEDED":
        reason = execution["Status"].get("StateChangeReason", state)
        raise QueryFailed(
            reason, transient=_failed_for_now(execution, reason), scanned_bytes=scanned
        )

    columns: list[str] = []
    types: tuple[str, ...] = ()
    rows: list[list[str | None]] = []
    pages = athena.get_paginator("get_query_results").paginate(QueryExecutionId=execution_id)
    for number, page in enumerate(pages):
        if number == 0:
            info = page["ResultSet"]["ResultSetMetadata"]["ColumnInfo"]
            columns = [c["Name"] for c in info]
            types = tuple(_type(c) for c in info)
        # For SELECT results the first row of the first page repeats the column names.
        for row in page["ResultSet"]["Rows"][1 if number == 0 else 0 :]:
            if len(rows) >= max_rows:
                return cut(
                    QueryResult(columns, rows, scanned, truncated=True, types=types), sql, whole
                )
            rows.append([cell.get("VarCharValue") for cell in row["Data"]])
    return QueryResult(columns, rows, scanned, types=types)


def _type(info: dict) -> str:
    """A column's type from Athena's metadata: decimal with its precision and scale."""
    kind = str(info.get("Type", "")).lower()
    if kind == "decimal" and "Scale" in info:
        return f"decimal({info.get('Precision', 38)},{info['Scale']})"
    return kind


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
    )
