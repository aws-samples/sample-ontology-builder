"""A query run in Athena, polled to its end, stopped at its cap or its time
(core.analysis.athena's QueryResult and QueryFailed)."""

import json
import threading
import time
import weakref
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from core.analysis.athena import (
    BUSY,
    POLL_FIRST_S,
    POLL_GROWTH,
    QUERY_TIMEOUT_S,
    STOP_LOOK_S,
    STOPPED_WAIT_S,
    AthenaTarget,
    QueryFailed,
    QueryResult,
    ScanStopped,
    cut,
    log,
)
from core.literals import plain_number
from core.query.execution_trace import annotate, traced
from core.stopping import Cancelled, Stopped

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "run_query": ("api", "customer", "worker"),
    "_billed_once_stopped": ("api", "customer", "worker"),
}

_THROTTLED = {"ThrottlingException", "TooManyRequestsException", "RequestLimitExceeded"}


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
        or bool(BUSY.search(reason))
    )


def _queued_mostly(execution: dict) -> bool:
    """A query stopped at its time spent more of it waiting for capacity (QUEUED) than
    running: the account's load, not the query, which asked again may run in time."""
    if execution["Status"]["State"] == "QUEUED":
        return True
    statistics = execution.get("Statistics", {})
    queued = int(statistics.get("QueryQueueTimeInMillis", 0))
    return queued > int(statistics.get("EngineExecutionTimeInMillis", 0))


def _billed_once_stopped(
    athena: Any, execution_id: str, seen: int, poll_s: float
) -> tuple[int, bool]:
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
                return seen, "DataScannedInBytes" in execution.get("Statistics", {})
        if _now() > deadline:
            log.warning("athena.stop_unconfirmed %s", json.dumps({"query": execution_id}))
            return seen, False
        _sleep(wait)
        wait = min(wait * POLL_GROWTH, max(poll_s, POLL_FIRST_S))


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _now() -> float:
    return time.monotonic()


# One Athena client a session, made once: clients are thread-safe, and making one for every
# query cost a share of its time (2026-10-23 review S, F).
_CLIENTS: weakref.WeakKeyDictionary[boto3.Session, Any] = weakref.WeakKeyDictionary()
_CLIENTS_LOCK = threading.Lock()


def athena_client(session: boto3.Session) -> Any:
    """The session's Athena client, made the first time it is asked for."""
    with _CLIENTS_LOCK:
        try:
            found = _CLIENTS.get(session)
        except TypeError:  # a session no weak reference can name (a test's stand-in)
            return session.client("athena")
        if found is None:
            found = session.client("athena")
            _CLIENTS[session] = found
        return found


@traced("sql.engine")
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
    athena = athena_client(session)
    submitted = time.monotonic()
    try:
        execution_id = athena.start_query_execution(
            QueryString=sql,
            QueryExecutionContext={"Catalog": target.catalog},
            WorkGroup=target.workgroup,
            ResultConfiguration={"OutputLocation": target.output_location},
        )["QueryExecutionId"]
        annotate(
            execution_id=execution_id,
            submit_ms=round((time.monotonic() - submitted) * 1000, 3),
        )
    except (ClientError, BotoCoreError) as error:
        raise QueryFailed(
            f"query did not start: {error}",
            transient=_refused_for_now(error),
            asked_again=True,
            billing_known=isinstance(error, ClientError) and not _refused_for_now(error),
        ) from error

    deadline = _now() + timeout_s
    wait = min(POLL_FIRST_S, poll_s)
    looked = _now()
    while True:
        if stopped is not None and _now() - looked >= STOP_LOOK_S:
            looked = _now()
            if stopped():
                athena.stop_query_execution(QueryExecutionId=execution_id)
                billed, known = _billed_once_stopped(athena, execution_id, 0, poll_s)
                raise Cancelled(billed, billing_known=known)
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
                billed, known = _billed_once_stopped(athena, execution_id, 0, poll_s)
                raise QueryFailed(
                    f"query timed out after {timeout_s:.0f}s",
                    transient=True,
                    asked_again=True,
                    scanned_bytes=billed,
                    billing_known=known,
                ) from error
            wait = min(wait * 2, poll_s)
            _sleep(wait)
            continue
        state = execution["Status"]["State"]
        annotate(
            execution_status=state,
            engine_statistics={
                key: execution.get("Statistics", {}).get(key)
                for key in (
                    "EngineExecutionTimeInMillis",
                    "QueryQueueTimeInMillis",
                    "QueryPlanningTimeInMillis",
                    "ServiceProcessingTimeInMillis",
                    "TotalExecutionTimeInMillis",
                    "DataScannedInBytes",
                )
            },
        )
        if state in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            break
        if _now() > deadline:
            athena.stop_query_execution(QueryExecutionId=execution_id)
            seen = int(execution.get("Statistics", {}).get("DataScannedInBytes", 0))
            billed, known = _billed_once_stopped(athena, execution_id, seen, poll_s)
            raise QueryFailed(
                f"query timed out after {timeout_s:.0f}s",
                transient=_queued_mostly(execution),
                asked_again=True,
                scanned_bytes=billed,
                billing_known=known,
            )
        so_far = int(execution.get("Statistics", {}).get("DataScannedInBytes", 0))
        if max_scanned_bytes is not None and so_far > max_scanned_bytes:
            athena.stop_query_execution(QueryExecutionId=execution_id)
            billed, known = _billed_once_stopped(athena, execution_id, so_far, poll_s)
            raise ScanStopped(
                f"쿼리가 스캔 상한({max_scanned_bytes / 1024**3:.0f}GB)을 넘어 멈췄습니다. "
                "기간이나 조건을 좁혀 주세요.",
                billed,
                billing_known=known,
            )
        _sleep(wait)
        wait = min(wait * POLL_GROWTH, poll_s)

    scanned = int(execution.get("Statistics", {}).get("DataScannedInBytes", 0))
    billing_known = "DataScannedInBytes" in execution.get("Statistics", {})
    if state != "SUCCEEDED":
        reason = execution["Status"].get("StateChangeReason", state)
        raise QueryFailed(
            reason,
            transient=_failed_for_now(execution, reason),
            scanned_bytes=scanned,
            billing_known=billing_known,
        )

    columns: list[str] = []
    types: tuple[str, ...] = ()
    rows: list[list[str | None]] = []
    floats: list[int] = []
    pages = athena.get_paginator("get_query_results").paginate(QueryExecutionId=execution_id)
    for number, page in enumerate(pages):
        if number == 0:
            info = page["ResultSet"]["ResultSetMetadata"]["ColumnInfo"]
            columns = [c["Name"] for c in info]
            types = tuple(_type(c) for c in info)
            floats = [i for i, kind in enumerate(types) if kind in _FLOATS]
        # For SELECT results the first row of the first page repeats the column names.
        for row in page["ResultSet"]["Rows"][1 if number == 0 else 0 :]:
            if len(rows) >= max_rows:
                return cut(
                    QueryResult(
                        columns,
                        rows,
                        scanned,
                        truncated=True,
                        types=types,
                        billing_known=billing_known,
                    ),
                    sql,
                    whole,
                )
            values = [cell.get("VarCharValue") for cell in row["Data"]]
            for i in floats:
                values[i] = plain_number(values[i])
            rows.append(values)
    return QueryResult(columns, rows, scanned, types=types, billing_known=billing_known)


# The engine's float types: written with an exponent past seven digits, read plain
# (core.literals.plain_number). Text that looks so (a code "1E5") is left as it is.
_FLOATS = {"double", "real", "float"}


def _type(info: dict) -> str:
    """A column's type from Athena's metadata: decimal with its precision and scale."""
    kind = str(info.get("Type", "")).lower()
    if kind == "decimal" and "Scale" in info:
        return f"decimal({info.get('Precision', 38)},{info['Scale']})"
    return kind
