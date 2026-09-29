"""Run one Athena query in the customer's workgroup and account."""

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

import boto3
from botocore.exceptions import BotoCoreError, ClientError

log = logging.getLogger(__name__)


class QueryFailed(Exception):
    pass


class QueryTruncated(QueryFailed):
    """A query that needs every row of its result (an analysis measurement) got only the
    first max_rows: no answer, rather than a quietly partial one."""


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


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _now() -> float:
    return time.monotonic()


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
    timeout_s: float = 240,
    poll_s: float = 1.0,
    max_scanned_bytes: int | None = None,
    whole: bool = False,
) -> QueryResult:
    """Looked at while it runs as POLL_FIRST_S says, up to every `poll_s`.
    `max_scanned_bytes`: a query that scans more is stopped while it runs (the
    customer's workgroup may set no cutoff of its own). A result of more than `max_rows`
    rows keeps the first of them and says so (truncated); with `whole`, it raises
    QueryTruncated instead."""
    athena = session.client("athena")
    try:
        execution_id = athena.start_query_execution(
            QueryString=sql,
            QueryExecutionContext={"Catalog": target.catalog},
            WorkGroup=target.workgroup,
            ResultConfiguration={"OutputLocation": target.output_location},
        )["QueryExecutionId"]
    except (ClientError, BotoCoreError) as error:
        raise QueryFailed(f"query did not start: {error}") from error

    deadline = _now() + timeout_s
    wait = min(POLL_FIRST_S, poll_s)
    while True:
        try:
            execution = athena.get_query_execution(QueryExecutionId=execution_id)["QueryExecution"]
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") not in _THROTTLED:
                raise QueryFailed(f"query could not be looked at: {error}") from error
            if _now() > deadline:
                athena.stop_query_execution(QueryExecutionId=execution_id)
                raise QueryFailed(f"query timed out after {timeout_s:.0f}s") from error
            wait = min(wait * 2, poll_s)
            _sleep(wait)
            continue
        state = execution["Status"]["State"]
        if state in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            break
        if _now() > deadline:
            athena.stop_query_execution(QueryExecutionId=execution_id)
            raise QueryFailed(f"query timed out after {timeout_s:.0f}s")
        so_far = int(execution.get("Statistics", {}).get("DataScannedInBytes", 0))
        if max_scanned_bytes is not None and so_far > max_scanned_bytes:
            athena.stop_query_execution(QueryExecutionId=execution_id)
            raise QueryFailed(
                f"쿼리가 스캔 상한({max_scanned_bytes / 1024**3:.0f}GB)을 넘어 멈췄습니다. "
                "기간이나 조건을 좁혀 주세요."
            )
        _sleep(wait)
        wait = min(wait * POLL_GROWTH, poll_s)

    scanned = int(execution.get("Statistics", {}).get("DataScannedInBytes", 0))
    if state != "SUCCEEDED":
        reason = execution["Status"].get("StateChangeReason", state)
        raise QueryFailed(reason)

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
        "부분 결과로 재지 않습니다."
    )
