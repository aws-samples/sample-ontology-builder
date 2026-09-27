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


_TABLES = re.compile(r'FROM\s+"?([\w$]+)"?\."?([\w$]+)"?', re.IGNORECASE)


def tables_of(sql: str) -> list[str]:
    """The tables a query reads, as database.table, for a log line."""
    return sorted({f"{d}.{t}" for d, t in _TABLES.findall(sql)})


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
    """`max_scanned_bytes`: a query that scans more is stopped while it runs (the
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

    deadline = time.monotonic() + timeout_s
    while True:
        execution = athena.get_query_execution(QueryExecutionId=execution_id)["QueryExecution"]
        state = execution["Status"]["State"]
        if state in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            break
        if time.monotonic() > deadline:
            athena.stop_query_execution(QueryExecutionId=execution_id)
            raise QueryFailed(f"query timed out after {timeout_s:.0f}s")
        so_far = int(execution.get("Statistics", {}).get("DataScannedInBytes", 0))
        if max_scanned_bytes is not None and so_far > max_scanned_bytes:
            athena.stop_query_execution(QueryExecutionId=execution_id)
            raise QueryFailed(
                f"쿼리가 스캔 상한({max_scanned_bytes / 1024**3:.0f}GB)을 넘어 멈췄습니다. "
                "기간이나 조건을 좁혀 주세요."
            )
        time.sleep(poll_s)

    scanned = int(execution.get("Statistics", {}).get("DataScannedInBytes", 0))
    if state != "SUCCEEDED":
        reason = execution["Status"].get("StateChangeReason", state)
        raise QueryFailed(reason)

    columns: list[str] = []
    rows: list[list[str | None]] = []
    pages = athena.get_paginator("get_query_results").paginate(QueryExecutionId=execution_id)
    for number, page in enumerate(pages):
        if number == 0:
            columns = [c["Name"] for c in page["ResultSet"]["ResultSetMetadata"]["ColumnInfo"]]
        # For SELECT results the first row of the first page repeats the column names.
        for row in page["ResultSet"]["Rows"][1 if number == 0 else 0 :]:
            if len(rows) >= max_rows:
                return cut(QueryResult(columns, rows, scanned, truncated=True), sql, whole)
            rows.append([cell.get("VarCharValue") for cell in row["Data"]])
    return QueryResult(columns, rows, scanned)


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
