"""A table profiled in its warehouse: its partitions read from Glue, its queries run in
Athena (core.analysis.profile's TableProfile and SQL)."""

from collections.abc import Callable, Iterable, Sequence
from functools import partial
from typing import Any

import boto3

from adapters.warehouse.athena import run_query
from adapters.warehouse.size import column_bytes, files_digest, partition_bytes
from core.analysis.athena import AthenaTarget, QueryFailed, QueryResult, outside_the_data
from core.analysis.json_text import (
    JSON_COLUMNS_PER_QUERY,
    JsonField,
    json_candidates,
    json_fields,
    keys_only,
    sampled,
)
from core.analysis.json_values import (
    FIELDS_PER_QUERY,
    field_profiles,
    field_reads,
    profiled_fields,
)
from core.analysis.profile import (
    MAX_QUERIES_PER_TABLE,
    ROWS_KEY,
    SAMPLE_ROWS,
    VALUES_PER_COLUMN,
    ColumnProfile,
    FieldProfile,
    JsonSample,
    PartitionPin,
    ScanMeter,
    TableProfile,
    column_profile_of,
    column_text,
    count_sql,
    few,
    few_valued,
    json_sample_sql,
    log,
    partition_filter,
    pin_of,
    profile_sql,
    profiled_column,
    rare_by_key,
    rare_reads_sql,
    reads_profile_sql,
    sample_percent,
    sample_read_whole,
    with_rare,
    with_rare_values,
)
from core.analysis.size import file_layout
from core.analysis.value_fills import code_columns, fills_sql, partly_filled, with_fills
from core.sources.catalog import Table

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "glue_partitions": ("api", "customer", "worker"),
}

# The few-valued columns read whole in one query: their values (at most FEW_VALUES each)
# within the rows a query returns (run_query's max_rows, 5,000).
RARE_PER_QUERY = 120


def glue_partitions(session: boto3.Session, table: Table) -> list[dict[str, Any]]:
    """Every partition of the table as Glue declares it (its values, its location and the
    parameters the catalog holds), read without scanning data."""
    if not table.partition_keys:
        return []
    pages = (
        session.client("glue")
        .get_paginator("get_partitions")
        .paginate(DatabaseName=table.database, TableName=table.name, ExcludeColumnSchema=True)
    )
    return [p for page in pages for p in page["Partitions"]]


def pin_partition(session: boto3.Session, table: Table) -> PartitionPin | None:
    """The newest temporal partition, read from Glue without scanning data."""
    return pin_of(table, glue_partitions(session, table))


def profile_table(
    session: boto3.Session,
    target: AthenaTarget,
    table: Table,
    meter: ScanMeter,
    *,
    sample_rows: int = SAMPLE_ROWS,
    per_column: int = VALUES_PER_COLUMN,
    query: Callable[..., Any] | None = None,
) -> TableProfile:
    # Every row of a profile's result is a column's value: a cut one fails (and is halved).
    query = query or partial(run_query, whole=True)
    result = TableProfile(database=table.database, table=table.name, status="profiled")
    try:
        partitions = glue_partitions(session, table)
        result.partition = pin_of(table, partitions)
    except Exception as error:
        log.exception("profile_table failed")
        return result.model_copy(
            update={
                "status": "failed",
                "error": f"partitions: {error}",
                "cause": outside_the_data(error),
            }
        )
    result.partition_bytes = partition_bytes(session, table, partitions, result.partition)
    result.storage_format = table.storage_format or None
    groups: list[int] = []
    result.column_bytes, result.column_bytes_unmeasured = column_bytes(
        session, table, partitions, result.partition, result.partition_bytes, groups
    )
    result.file_layout = file_layout(table.storage_format, groups)
    result.files_digest = files_digest(session, table)
    where = partition_filter(table, result.partition)
    run = partial(query, session, target)
    # Each read lost, its cause outside the data ("" for the data's own): the count, and
    # each column left unreadable. A query asked again in halves that answered lost nothing.
    lost: list[str] = []
    if (counting := _count(table, where, result, meter, run, sample_rows)) is not None:
        lost.append(counting)
    all_columns = [*table.columns, *table.partition_keys]
    types = {c.name: c.type for c in all_columns}
    profiled: dict[str, ColumnProfile] = {}
    unreadable: list[str] = []
    last_error = ""

    def attempt(names: list[str]) -> None:
        """Profile `names`, halving on a failed query; past the query allowance, the
        rest are unreadable."""
        nonlocal last_error
        if not names:
            return
        if result.queries >= MAX_QUERIES_PER_TABLE:
            unreadable.extend(names)
            return
        result.queries += 1
        sql = profile_sql(
            table,
            where,
            names,
            sample_rows=sample_rows,
            per_column=per_column,
            percent=result.sample_percent,
        )
        try:
            answer = run(sql)
        except QueryFailed as error:
            meter.consume(error.scanned_bytes)  # billed though it answered nothing
            result.scanned_bytes += error.scanned_bytes
            last_error = str(error)
            if len(names) == 1:
                unreadable.append(names[0])
                lost.append(outside_the_data(error))
                return
            middle = len(names) // 2
            attempt(names[:middle])
            attempt(names[middle:])
            return
        result.scanned_bytes += answer.scanned_bytes
        meter.consume(answer.scanned_bytes)
        for row in answer.rows:
            if row[0] == ROWS_KEY:
                result.sample_rows = max(result.sample_rows, int(row[2] or 0))
                continue
            column = column_profile_of(row, types, per_column)
            profiled[column.name] = column

    names = [c.name for c in all_columns if profiled_column(c)]
    attempt(names)
    # Columns with no non-null value in the sample return no row; record them as empty.
    for name in names:
        if name not in profiled and name not in unreadable:
            profiled[name] = ColumnProfile(
                name=name, type=types[name], non_null=0, distinct=0, values_complete=True, values=[]
            )
    result.columns = [profiled[n] for n in names if n in profiled]
    result = _read_rare(table, where, result, meter, run)
    result = _read_fills(table, where, result, meter, run)
    result = _read_json(table, where, result, meter, run)
    fields = [(c.name, c.json_fields) for c in result.columns]
    result = _read_fields(table, where, result, meter, run, fields, sample_rows, per_column)
    result.unreadable_columns = unreadable
    if unreadable:
        result.status = "partial" if profiled else "failed"
        result.error = last_error
    result.cause = next((c for c in lost if c), "")
    return result


def profile_json_fields(
    table: Table,
    pin: PartitionPin | None,
    columns: Sequence[tuple[str, Sequence[JsonField]]],
    run: Callable[[str], QueryResult],
    meter: ScanMeter,
    *,
    sought: Sequence[str] = (),
    sample_rows: int = SAMPLE_ROWS,
    per_column: int = VALUES_PER_COLUMN,
    per_query: int = FIELDS_PER_QUERY,
    per_sample: int = JSON_COLUMNS_PER_QUERY,
) -> TableProfile:
    """The fields of the table's JSON columns (`columns`: each one's name and fields)
    profiled as profile_table profiles them (_read_fields), and nothing else read: the
    pinned partition counted first, for the sample's share of it. Each query is run by
    `run`, wherever it runs (knowledge from before field profiles, measured again by an
    operator: knoria_ops json-fields), `per_query` fields a query where what one returns
    is bounded more closely than an Athena result is.

    The objects of the JSON columns `sought` are read whole again first, as profile_table
    reads them (`per_sample` columns a query): each one read is a column of the profile,
    its json_fields what they hold now (json_beyond_keys_read), and those of its fields
    whose path steps beyond keys (a list's positions, a text read as JSON) that `columns`
    do not name are profiled with them (knowledge from before such paths)."""
    result = TableProfile(
        database=table.database, table=table.name, status="profiled", partition=pin
    )
    where = partition_filter(table, pin)
    _count(table, where, result, meter, run, sample_rows)
    asked = {name: list(fields) for name, fields in columns}
    if sought:
        found, read_names = _sample_objects(
            table, where, result, meter, run, list(sought), per_sample
        )
        types = {c.name: c.type for c in table.columns}
        read = []
        for name in read_names:
            # A column none of whose sampled values are objects now returns no row.
            fields = json_fields(*found[name]) if name in found else []
            read.append(
                ColumnProfile(
                    name=name,
                    type=types.get(name, "string"),
                    non_null=found[name][0] if name in found else 0,
                    distinct=0,
                    values_complete=False,
                    values=[],
                    json_fields=fields,
                    json_sample=JsonSample.from_read(found[name]) if fields else None,
                    json_beyond_keys_read=True,
                )
            )
            held = {tuple(f.path) for f in asked.get(name, [])}
            beyond = [f for f in fields if not keys_only(f.path) and tuple(f.path) not in held]
            if beyond:
                asked[name] = [*asked.get(name, []), *beyond]
        result.columns = read
    return _read_fields(
        table, where, result, meter, run, list(asked.items()), sample_rows, per_column, per_query
    )


def _count(
    table: Table,
    where: str,
    result: TableProfile,
    meter: ScanMeter,
    run: Callable[[str], QueryResult],
    sample_rows: int,
) -> str | None:
    """The profile knowing the pinned partition's rows, and the share of them its sample
    reads (sample_percent); the cause of a count that failed (outside_the_data), else None."""
    lost = None
    try:
        counted = run(count_sql(table, where))
        meter.consume(counted.scanned_bytes)
        result.scanned_bytes += counted.scanned_bytes
        result.queries += 1
        result.partition_rows = int(counted.rows[0][0] or 0)
    except QueryFailed as error:
        meter.consume(error.scanned_bytes)  # billed though it answered nothing
        result.scanned_bytes += error.scanned_bytes
        result.partition_rows = None  # sample without a percentage; LIMIT still bounds it
        lost = outside_the_data(error)
    result.sample_percent = sample_percent(result.partition_rows, sample_rows)
    return lost


def _read_rare(
    table: Table,
    where: str,
    result: TableProfile,
    meter: ScanMeter,
    run: Callable[[str], QueryResult],
) -> TableProfile:
    """The profile with the values its few-valued columns hold beyond the sample, read
    over the whole pinned partition (core.analysis.profile.few_valued, _read_whole)."""
    columns = few_valued(result)
    asked = [(c, c, column_text(c)) for c in columns]
    rows = _read_whole(table, where, result, meter, run, asked)
    return with_rare(result, rows) if rows else result


def _read_fills(
    table: Table,
    where: str,
    result: TableProfile,
    meter: ScanMeter,
    run: Callable[[str], QueryResult],
) -> TableProfile:
    """The profile with what the rows of each value of its codes leave empty, read over the
    whole pinned partition in one query (core.analysis.value_fills). A read that fails leaves
    it unsaid: what it scanned is still counted."""
    codes = code_columns(result)
    partly = partly_filled(result, codes)
    if not codes or not partly or result.queries >= MAX_QUERIES_PER_TABLE:
        return result
    result.queries += 1
    try:
        answer = run(fills_sql(table, where, codes, partly))
    except QueryFailed as error:
        meter.consume(error.scanned_bytes)
        result.scanned_bytes += error.scanned_bytes
        log.warning(
            "columns empty by code of %s.%s not read: %s", table.database, table.name, error
        )
        return result
    meter.consume(answer.scanned_bytes)
    result.scanned_bytes += answer.scanned_bytes
    return with_fills(result, partly, answer.rows)


def _read_whole(
    table: Table,
    where: str,
    result: TableProfile,
    meter: ScanMeter,
    run: Callable[[str], QueryResult],
    asked: list[tuple[str, str, str]],
) -> list[list[str | None]]:
    """rare_reads_sql's rows of each of `asked` (its key, the column it reads and the SQL
    reading its text), RARE_PER_QUERY a query so a result stays within the rows a query
    returns. A read that fails leaves its values as the sample had them: what it scanned
    is still counted."""
    rows: list[list[str | None]] = []
    for start in range(0, len(asked), RARE_PER_QUERY):
        result.queries += 1
        chunk = asked[start : start + RARE_PER_QUERY]
        selected = list(dict.fromkeys(name for _, name, _ in chunk))
        sql = rare_reads_sql(table, where, selected, [(k, read) for k, _, read in chunk])
        try:
            answer = run(sql)
        except QueryFailed as error:
            meter.consume(error.scanned_bytes)
            result.scanned_bytes += error.scanned_bytes
            log.warning("rare values of %s.%s not read: %s", table.database, table.name, error)
            continue
        meter.consume(answer.scanned_bytes)
        result.scanned_bytes += answer.scanned_bytes
        rows += answer.rows
    return rows


def _read_json(
    table: Table,
    where: str,
    result: TableProfile,
    meter: ScanMeter,
    run: Callable[[str], QueryResult],
) -> TableProfile:
    """The profile with the fields of each text column holding JSON objects (core.analysis.
    json_text), read from a sample of its values whole, JSON_COLUMNS_PER_QUERY columns a
    query. A read that fails leaves those columns as text: what it scanned is counted."""
    profiled = {c.name: c for c in result.columns}
    candidates = json_candidates(table, profiled, result.sample_rows)
    found, _ = _sample_objects(table, where, result, meter, run, candidates, JSON_COLUMNS_PER_QUERY)
    if not found:
        return result
    columns = []
    for column in result.columns:
        fields = json_fields(*found[column.name]) if column.name in found else []
        if fields:
            column = column.model_copy(
                update={
                    "json_fields": fields,
                    "json_sample": JsonSample.from_read(found[column.name]),
                    "json_beyond_keys_read": True,
                }
            )
        columns.append(column)
    return result.model_copy(update={"columns": columns})


def _sample_objects(
    table: Table,
    where: str,
    result: TableProfile,
    meter: ScanMeter,
    run: Callable[[str], QueryResult],
    names: list[str],
    per_query: int,
) -> tuple[dict[str, tuple[int, int, list[str]]], list[str]]:
    """json_sample_sql's answer for the columns `names`, `per_query` a query (json_text.
    sampled), and the columns it read: those of a read that failed are in neither, what
    it scanned counted."""
    found: dict[str, tuple[int, int, list[str]]] = {}
    read: list[str] = []
    for start in range(0, len(names), per_query):
        if result.queries >= MAX_QUERIES_PER_TABLE:
            break
        result.queries += 1
        asked = names[start : start + per_query]
        try:
            answer = run(json_sample_sql(table, where, asked, result.sample_percent))
        except QueryFailed as error:
            meter.consume(error.scanned_bytes)
            result.scanned_bytes += error.scanned_bytes
            log.warning("JSON fields of %s.%s not read: %s", table.database, table.name, error)
            continue
        meter.consume(answer.scanned_bytes)
        result.scanned_bytes += answer.scanned_bytes
        found |= sampled(answer.rows)
        read += asked
    return found, read


def _read_fields(
    table: Table,
    where: str,
    result: TableProfile,
    meter: ScanMeter,
    run: Callable[[str], QueryResult],
    columns: Iterable[tuple[str, Sequence[JsonField]]],
    sample_rows: int,
    per_column: int,
    per_query: int = FIELDS_PER_QUERY,
) -> TableProfile:
    """The profile with each field of `columns` (a JSON column's name and its fields)
    profiled as a column is (core.analysis.json_values): over a sample as the columns
    were, `per_query` fields a query, and a field of few values over the pinned
    partition too (_read_whole). A read that fails leaves its fields unprofiled: what it
    scanned is still counted."""
    asked = profiled_fields(columns)
    keys = list(asked)
    profiled: dict[str, FieldProfile] = {}
    for start in range(0, len(keys), per_query):
        if result.queries >= MAX_QUERIES_PER_TABLE:
            break
        result.queries += 1
        chunk = {k: asked[k] for k in keys[start : start + per_query]}
        selected = list(dict.fromkeys(name for name, _ in chunk.values()))
        sql = reads_profile_sql(
            table,
            where,
            selected,
            field_reads(chunk),
            sample_rows=sample_rows,
            per_column=per_column,
            percent=result.sample_percent,
        )
        try:
            answer = run(sql)
        except QueryFailed as error:
            meter.consume(error.scanned_bytes)
            result.scanned_bytes += error.scanned_bytes
            log.warning(
                "JSON field values of %s.%s not read: %s", table.database, table.name, error
            )
            continue
        meter.consume(answer.scanned_bytes)
        result.scanned_bytes += answer.scanned_bytes
        # The rows the sample read, as the columns' read counts them (sample_read_whole).
        for row in answer.rows:
            if row[0] == ROWS_KEY:
                result.sample_rows = max(result.sample_rows, int(row[2] or 0))
        profiled |= dict(zip(chunk, field_profiles(answer.rows, chunk, per_column), strict=True))
    if not profiled:
        return result
    whole = [] if sample_read_whole(result) else [k for k, p in profiled.items() if few(p)]
    reads = dict(field_reads({k: asked[k] for k in whole}))
    rows = _read_whole(
        table, where, result, meter, run, [(k, asked[k][0], reads[k]) for k in whole]
    )
    rare = rare_by_key(rows)
    fields = [with_rare_values(p, rare.get(k, [])) for k, p in profiled.items()]
    return result.model_copy(update={"json_field_profiles": fields})
