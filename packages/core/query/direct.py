"""The last path for a question: the model writes the SQL itself.

Taken only when the QuerySpec cannot say the question and Ontop could not answer it.
The model sees the same knowledge (and only what its person may see): the tables and
their columns, the joins with their keys, each metric as the SQL that computes it,
each table's rules no figure breaks (the rows left out), and each dated table's days, a
snapshot's included (its newest day is the default its prompt states). What it writes
runs through the same firewall as every other path; it is marked as written by the
model, not compiled from a spec, and a table's rule the SQL seems to leave out is said.
"""

import json
import logging
from collections.abc import Callable
from datetime import date
from typing import Any

import sqlglot
from pydantic import BaseModel, Field, ValidationError

from core.analysis.athena import QueryFailed, QueryResult
from core.bedrock import READING_ANSWER_TOKENS, tokens_of
from core.knowledge.days import earliest_day, newest_day
from core.knowledge.definitions import catalog_marks
from core.knowledge.identifiers import physical_ids
from core.knowledge.labels import table_labels
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.knowledge.row_identity import row_identity_of
from core.knowledge.semantics import (
    PER_BUCKET,
    READING,
    STICKY,
    catalog_counts,
    dynamics_shown,
    shows_dynamics,
)
from core.knowledge.sql import (
    DenominatorMissing,
    JoinDayMismatch,
    RuleOnly,
    column_type,
    coverage,
    date_form,
    exclusions,
    inherited_exclusion_conditions,
    metric_sql,
    newest_partition,
    row_rules,
    typed,
    with_row_rules,
)
from core.query.column_schema import unknown_schema
from core.query.context import converse_within
from core.query.data_availability import shown_availability
from core.query.default_filter import DEFAULT_UNAPPLIED, required_conditions, unapplied_defaults
from core.query.direct_order import UnprovedOrder, calculation_hash, prove_order
from core.query.evaluate import NotReadOnly, read_only_tables
from core.query.firewall import guard_sql, source_columns
from core.query.grounding import catalog_context
from core.query.grounding import check as grounding_check
from core.query.notes import Note, note, plain, texts
from core.query.path import PathAnswer, StatedPeriod, types_for
from core.query.prompt_knowledge import description_shown
from core.query.read import answer_read
from core.query.result_window import (
    ORDER_UNPROVED,
    ORDER_UNPROVED_MESSAGE,
    TIME_AXIS_REPAIR,
    TIME_AXIS_UNPROVED,
    ResultWindow,
    TimeAxisUnproved,
    WindowUnsupported,
    apply_window,
    authored_slice,
    authored_window,
    canonical_sql_hash,
    ordered_window,
    unproved_cut,
)
from core.query.scan_estimate import estimate
from core.query.shown_values import shown
from core.query.tooluse import decoded
from core.query.trim import TRIM_ORDER, Fitted, fit
from core.sources.catalog import labels_shown
from core.sqltree import Names, render
from core.untrusted import BLOCK

log = logging.getLogger(__name__)

SYSTEM_ALL = f"""You write one Trino (Athena) SELECT that answers a business question.
Answer only through the `record_sql` tool.

You get a catalog: tables (database.table) with their columns and types, the joins
between them with their keys, metrics with the SQL that computes each, code lists, and
for some tables `rules` every query on them must keep.

Rules:
- Read only the catalog's tables and columns, named exactly, with database.table.
- A table's `rules` hold in every query that reads it: put each in that table's WHERE
  (or its join's ON), with the table's alias in place of the bare column.
- A published metric means what its SQL says: compute it the same way (its aggregate,
  its filters). A ratio metric divides its two figures after aggregating.
{READING}
{STICKY}
  On such a column, entries are the rows holding it whose entity's row of the day before
  does not hold it: NOT EXISTS on that row, read on the day before's partition.
{PER_BUCKET}
- Join only on the listed keys. A join to a table with one row per key (N:1) does not
  multiply the rows; any other join can: aggregate each side first, then join.
- A period running past a table's newest day (its `partition` newest) is answered for the
  days the data holds, never refused for the days it lacks: the answer says which days
  its values are of.
- `periods`, when given, are the question's relative periods with their days, found
  from the question's calendar reference day: filter those days as written, never read
  those words again. Any other relative date: resolve it against `today`, the question's
  calendar reference day, never the newest date of a table. Do not substitute older days
  when the requested period has no data.
- A table with a `partition` is split into dated partitions on its `key`. A period on
  a date of its rows filters that date, and reads the same days on `key`: never its
  newest partition alone. With no period, a trend (by day, week, month) reads every
  partition, and any other figure the newest partition of the table it counts: say so
  in `reason`.
- A snapshot (role snapshot) holds each entity's state once in every partition. With no
  period its figure reads its newest partition alone, said in `reason`; a stated day
  or a period reads those partitions. Its states are never added up across partitions:
  across days it is read per day, or on the one day asked.
- A period of a calendar the data or the project defines, not the civil one (회계연도,
  회계 분기; fiscal year, FY2013; 会計年度, 2013年度), is read from the data: its column (a
  fiscal year or quarter of a date table), or an example's or a rule's definition. Never
  from a convention you know (a well-known dataset's, an industry's): with none in the
  catalog, set answerable=false and say in Korean which definition is missing.
- A median or percentile is approx_percentile(x, 1, p, 0.0001): Athena's default
  accuracy drifts between runs.
- Name every output column in Korean for a reader (AS "국가", AS "매출").
- If the question explicitly requests an order, top/bottom N, or an offset, write that
  ORDER BY and its requested LIMIT/OFFSET.
- Otherwise, for a simple GROUP BY that outputs every group key, omit ORDER BY: the
  host orders the first aggregate output descending, then all group keys ascending.
- `time_axis` requests the host's default time window, only for a simple final
  GROUP BY exposing every group key, without HAVING, window expressions, or
  subqueries in SELECT/FROM. Set it to the exact temporal group output alias when
  the question asks for a sequence over time (daily, monthly, a trend; 일별, 추이; 日別, 推移).
  The output must be a DATE/TIMESTAMP from a data column: native, CAST(text AS DATE),
  date_parse(text, literal format), or date_trunc of such a value.
  Otherwise use null: no host time window is requested. This includes date categories
  such as date of birth, and complex time series (running totals, nested queries,
  HAVING). Keep those computations and write their ordering in SQL itself; do not
  remove features to fit time_axis. A period filter alone does not request a time axis.
  For a supported simple time series with no explicitly requested order or slice,
  set time_axis and omit ORDER BY/display LIMIT: the host keeps the newest rows and
  displays them chronologically. Do not replace this with ascending ORDER BY/LIMIT.
- For row lists or more complex queries, write a deterministic ORDER BY matching the
  question, including meaningful tie-break keys.
- Do not add LIMIT merely for display: the host applies the display cap. Write
  LIMIT/OFFSET only when the question explicitly asks for that selection.
- A column with `who` holds a placeholder on some rows, where another column says who the
  row is: counting, grouping or joining its people reads CASE WHEN col = 'placeholder'
  THEN 'other|' || other ELSE col END, never the column alone (its placeholder would be
  one person).
- A column listed in a code set's `columns` is kept to the set's members (a question
  naming the set by its `name`) by its `member_sql`, {{code}} the column and {{day}} the
  row's own day as a DATE (its dated partition, else its date); not a member: NOT that,
  or the column IS NULL. Never list codes instead: membership changes by day.
- `examples`, when given, are questions of this project answered and confirmed before,
  with their SQL: follow them where the question is alike.
- If the catalog cannot answer the question, set answerable=false and say why in Korean.
"""
# The path's lifecycle rule: STICKY and how this path writes entries.
LIFECYCLE = (
    STICKY
    + """
  On such a column, entries are the rows holding it whose entity's row of the day before
  does not hold it: NOT EXISTS on that row, read on the day before's partition.
"""
)
# The code sets' rule, as the prompt has it (its braces written once).
CODE_SETS = """- A column listed in a code set's `columns` is kept to the set's members (a question
  naming the set by its `name`) by its `member_sql`, {code} the column and {day} the
  row's own day as a DATE (its dated partition, else its date); not a member: NOT that,
  or the column IS NULL. Never list codes instead: membership changes by day.
"""
# The prompt of knowledge that shows neither `dynamics` nor code sets (as before them).
SYSTEM = SYSTEM_ALL.replace(LIFECYCLE, "", 1).replace(CODE_SETS, "", 1)


def system_for(snapshot: KnowledgeSnapshot) -> str:
    """The rules the writer is sent for this knowledge: the lifecycle rule only where a
    column shows `dynamics`, the code sets' only where its catalog lists some. A rule
    about what no column shows is one more thing to read wrongly."""
    text = SYSTEM_ALL
    if not shows_dynamics(snapshot):
        text = text.replace(LIFECYCLE, "", 1)
    if not _code_sets(snapshot):
        text = text.replace(CODE_SETS, "", 1)
    return text


class WrittenSql(BaseModel):
    answerable: bool = Field(description="카탈로그로 답할 수 있으면 true")
    sql: str = Field(default="", description="Trino SELECT 한 문장")
    reason: str = Field(default="", description="가정한 것이나 답할 수 없는 이유 (한국어)")
    time_axis: str | None = Field(
        default=None,
        description=(
            "host 기본 최신 시간 window 요청에만 사용: 모든 그룹키를 출력하는 단순 최종 "
            "GROUP BY의 데이터 기반 DATE/TIMESTAMP 축 별칭. HAVING, window 표현식, "
            "SELECT/FROM 서브쿼리가 있으면 null이고 필요한 정렬은 SQL에 작성. "
            "생년월일 같은 날짜 범주나 기간 필터만 있는 경우도 null"
        ),
    )


class DirectError(ValueError):
    pass


def _partition(table: TableKnowledge) -> dict[str, Any] | None:
    """The key a table is split into dated partitions on, for a period (or a stated day)
    to read the same days on; a snapshot's too, its days each a state. None for a table
    not so split. A snapshot's newest day is the default the prompt states, never a rule:
    as a rule it kept every question of an earlier day from being answered.

    The measured distance of each date from it (partition_lag) is not given: told a
    distance of [0, 0], the model read it as the newest partition in 8 of 12 answers (0
    of 12 with the key alone), so the compiler alone widens by it."""
    if not table.temporal_partition_keys:
        return None
    key = table.temporal_partition_keys[0]
    # The partitions it holds, first to newest, as measured: without them the model read a
    # table whose key showed one day as holding that day alone, and declined the period.
    held = {
        name: day
        for name, day in (
            ("first", table.earliest_partition.get(key)),
            ("newest", table.latest_partition.get(key)),
        )
        if day
    }
    return {"key": key, **held}


def catalog(snapshot: KnowledgeSnapshot) -> dict[str, Any]:
    """What the model writes SQL over: every table it may read, and their rules."""
    # Every metric's SQL below reads its table's rules: worked out once, not per metric.
    snapshot = with_row_rules(snapshot)
    tables = []
    shown_labels = table_labels(snapshot)  # alike labels told apart (labels.py)
    for table in snapshot.tables:
        if row_rules(snapshot, table).hidden:
            # Its rule reads what this person may not see: SQL written for them could
            # not leave those rows out, so the table is not offered.
            continue
        try:
            kept = [
                *exclusions(snapshot, table, "t"),
                *inherited_exclusion_conditions(snapshot, table, "t", Names()),
            ]
        except JoinDayMismatch as error:
            # A rule reaching its rows through a join whose days are not written alike
            # cannot be written: SQL over the table could not leave those rows out. Said
            # with its code, so a table missing from the catalog is explained and counted.
            log.warning("%s table=%s join=%s", error.code, table.id, error.join.id)
            continue
        rules = [render(r) for r in kept]
        tables.append(
            {
                "table": f"{table.database}.{table.name}",
                "label": shown_labels[table.id],
                "role": table.role,
                "newest_data": table.latest_partition
                or ({"date": table.newest_date} if table.newest_date else None),
                **shown_availability(snapshot, table.id),
                "columns": [
                    {
                        "name": c.name,
                        "type": c.type,
                        "label": c.label,
                        **description_shown(snapshot, table, c),
                        **({"code_list": c.code_domain} if c.code_domain else {}),
                        **(
                            {"value_labels": labels_shown(c.value_labels)} if c.value_labels else {}
                        ),
                        **(
                            {"who": f"{c.name}, or {r.instead} where {c.name} = '{r.marker}'"}
                            if (r := row_identity_of(table, c.name))
                            else {}
                        ),
                        **(
                            {"values": c.values[:12]}
                            if c.values and not c.code_domain and not c.partition_key
                            else {}
                        ),
                        **({"dynamics": shown} if (shown := dynamics_shown(c)) else {}),
                    }
                    for c in table.columns
                ],
                **({"partition": partition} if (partition := _partition(table)) else {}),
                # Written for an alias `t` of this table.
                **({"rules": rules} if rules else {}),
            }
        )
    by_id = {t.id: t for t in snapshot.tables}

    def named(table_id: str) -> str:
        found = by_id[table_id]
        return f"{found.database}.{found.name}"

    joins = [
        {
            "from": named(j.child_table),
            "to": named(j.parent_table),
            "on": [f"{c} = {p}" for c, p in j.pairs],
            "cardinality": j.cardinality,
        }
        for j in snapshot.joins
        if j.child_table in by_id and j.parent_table in by_id
    ]
    metrics = []
    # What a metric counts in time, beside those whose label names several things.
    counts = catalog_counts(snapshot)
    defined = catalog_marks(snapshot, lambda m: f"{m.label} ({shown_labels.get(m.table, m.table)})")
    for metric in snapshot.metrics:
        if metric.status != "valid":
            continue
        try:
            sql = metric_sql(snapshot, metric)
        except (DenominatorMissing, RuleOnly) as error:
            # Its SQL would be its numerator alone, or 0 by construction: not offered, said
            # with its code so that a metric missing from the catalog is explained and
            # counted.
            log.warning("%s metric=%s", error.code, metric.id)
            continue
        except (KeyError, ValueError) as error:
            log.warning(
                "direct.metric_unwritten metric=%s error=%s", metric.id, type(error).__name__
            )
            continue
        metrics.append(
            {
                "label": metric.label,
                "synonyms": metric.synonyms,
                "sql": sql,
                **({"counts": counts[metric.id]} if metric.id in counts else {}),
                **defined.get(metric.id, {}),
            }
        )
    return {
        **catalog_context(snapshot),
        "tables": tables,
        "joins": joins,
        "metrics": metrics,
        "code_lists": {d.id: d.values for d in snapshot.code_domains if d.values},
        **({"code_sets": sets} if (sets := _code_sets(snapshot)) else {}),
        # A project with no source context is asked as before: its words and meanings.
        "terms": [
            {
                "term": t.term,
                "meaning": t.meaning,
                **(
                    {
                        "synonyms": t.synonyms,
                        "refers": [r.model_dump(exclude_defaults=True) for r in t.refers],
                    }
                    if snapshot.source_context
                    else {}
                ),
            }
            for t in snapshot.terms
        ],
    }


def _code_sets(snapshot: KnowledgeSnapshot) -> dict[str, dict[str, Any]]:
    """Each code set a column of the catalog is of, with the condition that keeps a row
    to its members (정의 표 cond.code_set): {code} the column, {day} the row's own day as
    a DATE. The dictionary is read at its newest partition and by its rules."""
    by_id = {t.id: t for t in snapshot.tables}
    found: dict[str, dict[str, Any]] = {}
    for s in snapshot.code_sets:
        dictionary = by_id.get(s.table)
        if dictionary is None or not s.columns:
            continue
        try:
            kept = [
                *exclusions(snapshot, dictionary, "s"),
                *inherited_exclusion_conditions(snapshot, dictionary, "s", Names()),
            ]
        except JoinDayMismatch:
            continue  # its rules cannot be written: the set is not offered
        where = [f's."{s.code_column}" = {{code}}']
        where += [render(e) for e in newest_partition(dictionary, "s")]
        where += [
            render(
                sqlglot.exp.EQ(
                    this=sqlglot.exp.column(c, "s", quoted=True),
                    expression=typed(column_type(dictionary, c), v),
                )
            )
            for c, v in s.key
        ]
        where += [render(r) for r in kept]
        if s.valid is not None:
            first, last = (_day_sql(dictionary, c) for c in s.valid)
            where += [f"{first} <= {{day}}", f"{last} >= {{day}}"]
        found[s.id] = {
            "name": s.name,
            "columns": s.columns,
            "member_sql": (
                f"EXISTS (SELECT 1 FROM {dictionary.database}.{dictionary.name} AS s WHERE "
                + " AND ".join(where)
                + ")"
            ),
        }
    return found


def _day_sql(table: TableKnowledge, name: str) -> str:
    """The dictionary column `s.name` as a DATE, however it writes days."""
    ref = f's."{name}"'
    kind = column_type(table, name).lower()
    if kind.startswith("date"):
        return ref
    if kind.startswith("timestamp"):
        return f"CAST({ref} AS DATE)"
    column = next(c for c in table.columns if c.name == name)
    iso = f"TRY(DATE(SUBSTR(CAST({ref} AS VARCHAR), 1, 10)))"
    compact = f"TRY(CAST(DATE_PARSE(SUBSTR(CAST({ref} AS VARCHAR), 1, 8), '%Y%m%d') AS DATE))"
    form = date_form(table, column)
    if form in ("iso_date", "iso_time"):
        return iso
    if form in ("compact_date", "compact_time"):
        return compact
    return f"COALESCE({iso}, {compact})"


def tool_spec() -> dict[str, Any]:
    schema = WrittenSql.model_json_schema()
    schema.pop("title", None)
    return {
        "toolSpec": {
            "name": "record_sql",
            "description": "Record the SQL: answerable, sql and reason at the top level.",
            "inputSchema": {"json": schema},
        }
    }


def fitted_catalog(snapshot: KnowledgeSnapshot) -> Fitted:
    """The CATALOG block the model is sent: cut toward the target when past it."""
    return fit(
        "direct",
        snapshot,
        lambda shown, taken: "CATALOG " + json.dumps(catalog(shown), ensure_ascii=False),
        system_for(snapshot) + BLOCK["text"] + json.dumps(tool_spec(), ensure_ascii=False),
        kinds=tuple(k for k in TRIM_ORDER if k != "alike"),
    )


EMPTY_SQL = "[direct.empty_sql] 모델이 답할 수 있다고 하고 SQL을 쓰지 않았습니다."


def write_sql(
    question: str,
    snapshot: KnowledgeSnapshot,
    client: Any,
    model_id: str,
    today: date,
    *,
    history: list[dict[str, str]] | None = None,
    examples: list[dict[str, str]] | None = None,
    failed: tuple[str, str] | None = None,
    fitted: Fitted | None = None,
    periods: tuple[StatedPeriod, ...] = (),
) -> tuple[WrittenSql, dict[str, int]]:
    """`failed`: SQL written before for this question, and why it did not run.
    `fitted`: the catalog, fitted already (fitted_catalog). `periods`: the question's
    relative periods with the days code found (path.StatedPeriod)."""
    system = [
        {"text": system_for(snapshot)},
        BLOCK,
        *(fitted or fitted_catalog(snapshot)).blocks(),
    ]
    from core.query.alike_tables import selection_payload
    from core.query.partitioned_scope import payload as partitioned_payload
    from core.query.record_source import population_payload

    payload: dict[str, Any] = {
        "today": today.isoformat(),
        "question": question,
        **selection_payload(snapshot),
        **partitioned_payload(snapshot),
        **population_payload(snapshot),
    }
    if periods:
        payload["periods"] = [p.payload() for p in periods]
    if examples:
        payload["examples"] = examples
    messages = []
    for turn in history or []:
        messages.append({"role": "user", "content": [{"text": turn["question"]}]})
        messages.append({"role": "assistant", "content": [{"text": turn["summary"]}]})
    messages.append(
        {"role": "user", "content": [{"text": json.dumps(payload, ensure_ascii=False)}]}
    )
    if failed:
        sql, error = failed
        # Its turn as it answered; never an empty block (Bedrock refuses one).
        messages.append({"role": "assistant", "content": [{"text": sql.strip() or "(빈 SQL)"}]})
        messages.append(
            {
                "role": "user",
                "content": [
                    {"text": f"이 SQL은 실행하지 못했습니다: {error}\n고쳐서 다시 답하세요."}
                ],
            }
        )
    response = converse_within(
        client,
        "direct",
        modelId=model_id,
        system=system,
        messages=messages,
        toolConfig={"tools": [tool_spec()], "toolChoice": {"tool": {"name": "record_sql"}}},
        # No sampling setting: the model refuses `temperature` (phase 3 measures what varies).
        inferenceConfig={"maxTokens": READING_ANSWER_TOKENS},
    )
    usage = response.get("usage", {})
    tokens = tokens_of(usage)
    blocks = response["output"]["message"]["content"]
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    if tool is None:
        raise DirectError("모델이 SQL을 쓰지 않았습니다.")
    try:
        return WrittenSql.model_validate(decoded(tool["input"])), tokens
    except ValidationError as error:
        raise DirectError(f"SQL 답이 형식에 맞지 않습니다: {error}") from error


def covered_said(snapshot: KnowledgeSnapshot, sql: str) -> list[Note]:
    """What the data holds of the days the SQL asks of each dated-partition table, said as
    the other paths say it (knowledge.sql.coverage): only up to its newest day, or none
    yet. The days are the query's own key bounds (scan_estimate, the one reader of them)."""
    by_id = {t.id: t for t in snapshot.tables}
    said: list[Note] = []
    for read in estimate(snapshot, sql).reads:
        table = by_id.get(read.table)
        if table is None or not read.by_days or read.start is None or read.end is None:
            continue
        covered = coverage(read.start, read.end, newest_day(table), earliest_day(table))
        if covered is not None and (n := note(covered[0], **covered[1])) not in said:
            said.append(n)
    return said


def unkept_rules(snapshot: KnowledgeSnapshot, sql: str, tables: set[str]) -> list[str]:
    """Tables the SQL reads whose rule it seems to leave out: the rule's column is nowhere
    in it. A hint for the reader, not a proof either way."""
    lowered = sql.lower()
    said = []
    for table in snapshot.tables:
        if f"{table.database}.{table.name}" not in tables:
            continue
        for column in table.columns:
            if column.excludes_rows_when is not None and column.name.lower() not in lowered:
                said.append(
                    f"{table.label or table.name}의 규칙({column.label or column.name} = "
                    f"{column.excludes_rows_when}인 행 제외)이 SQL에 보이지 않습니다."
                )
    return said


class Unfiltered(Exception):
    """SQL that leaves a person's default filter out (default_filter.unapplied_defaults):
    what it must add, for the model writing it again."""


def answer_directly(
    question: str,
    snapshot: KnowledgeSnapshot,
    *,
    client: Any,
    model_id: str,
    run_sql: Callable[[str, str], QueryResult],
    today: date,
    history: list[dict[str, str]] | None = None,
    examples: list[dict[str, str]] | None = None,
    periods: tuple[StatedPeriod, ...] = (),
) -> PathAnswer:
    """SQL the model writes, run once and, when it fails, written again once."""
    from core.query.data_availability import DataUnavailable, ensure_sql_available
    from core.query.record_source import (
        UNVERIFIED,
        PopulationUnverified,
        public_message,
        verify_requested_population,
    )
    from core.query.row_policy import protect_row_policies
    from core.query.text_match import insensitive_like

    known = physical_ids(snapshot)
    if missing := grounding_check(snapshot, question):
        return PathAnswer(status="not_answerable", message=f"[{missing.code}] {missing.message}")
    tokens: dict[str, int] = {}
    failed: tuple[str, str] | None = None
    failed_axis: str | None = None
    last_error = ""
    failure_code = ""
    fitted = fitted_catalog(snapshot)
    semantic = False
    order_body: str | None = None
    axis_sql_hash: str | None = None
    scanned_bytes = 0
    for _ in range(2):
        try:
            written, used = write_sql(
                question,
                snapshot,
                client,
                model_id,
                today,
                history=history,
                examples=examples,
                failed=failed,
                fitted=fitted,
                periods=periods,
            )
        except PopulationUnverified as error:
            return PathAnswer(
                status="not_answerable",
                message=error.public_message,
                tokens=tokens,
                failure_code=UNVERIFIED,
                scanned_bytes=scanned_bytes,
            )
        except DirectError as error:
            return PathAnswer(
                status="failed", message=str(error), tokens=tokens, scanned_bytes=scanned_bytes
            )
        tokens = {k: tokens.get(k, 0) + v for k, v in used.items()}
        if not written.answerable:
            return PathAnswer(
                status="not_answerable",
                message=plain(written.reason),
                tokens=tokens,
                scanned_bytes=scanned_bytes,
            )
        sql = written.sql.strip().rstrip(";")
        from core.query.execution_policy import policy

        if (
            policy().flow
            and failed is not None
            and sql == failed[0]
            and written.time_axis == failed_axis
            and semantic
        ):
            break
        if not sql:
            # Said answerable with no SQL (a compound question it could not write as one):
            # not written again over nothing, which the model refuses as an empty block.
            said = plain(written.reason) or EMPTY_SQL
            return PathAnswer(
                status="not_answerable", message=said, tokens=tokens, scanned_bytes=scanned_bytes
            )
        failure_code = ""
        window: ResultWindow | None = None
        # Retry only the writer's SQL. Host-enforced row policies must neither be
        # disclosed to the writer nor change the ordering-repair identity.
        repair_sql = sql
        try:
            tables = read_only_tables(sql)
            if any(t.lower() not in known for t in tables):
                raise StopIteration("Unknown or ambiguous physical table")
            # A text's containment whatever its letters' case, as the compiler reads it.
            sql = insensitive_like(sql)
            repair_sql = sql
            raw_base = next(known[t.lower()] for t in sorted(tables) if t.lower() in known)
            # Keep syntax/name failures on the existing general SQL retry. An
            # ordering-only repair must not conceal a changed calculation.
            guard_sql(sql, source_columns(snapshot, snapshot.table(raw_base).source_id))
            if order_body is not None and calculation_hash(sql) != order_body:
                raise UnprovedOrder("calculation_changed")
            if axis_sql_hash is not None and canonical_sql_hash(sql) != axis_sql_hash:
                raise TimeAxisUnproved("axis_repair_changed_sql")
            order_problem = ""
            try:
                order = prove_order(sql, snapshot, time_axis=written.time_axis)
            except UnprovedOrder as error:
                order, order_problem = None, str(error)
            sql = protect_row_policies(snapshot, sql)
            verify_requested_population(snapshot, sql)
            tables = read_only_tables(sql)
            logical = {known[t.lower()] for t in tables}
            if missing := grounding_check(snapshot, question, logical):
                return PathAnswer(
                    status="not_answerable",
                    message=f"[{missing.code}] {missing.message}",
                    tokens=tokens,
                    scanned_bytes=scanned_bytes,
                )
            # Every attempt must hold the default. A second unfiltered reading is
            # refused before execution rather than returned with a warning.
            if missed := unapplied_defaults(snapshot, question, logical, sql):
                raise Unfiltered(required_conditions(snapshot, missed))
            base = next(known[t.lower()] for t in sorted(tables) if t.lower() in known)
            # The display transform reads the original GROUP BY lineage. A latest
            # window wraps that query, without changing its output values.
            value_sql = sql
            if order is not None:
                try:
                    ordered = apply_window(sql, order)
                    sql, window = ordered.sql, ordered.window
                except WindowUnsupported as error:
                    if written.time_axis is not None:
                        raise TimeAxisUnproved("time_axis_window_unavailable") from error
                    order_problem = str(error)
            elif authored_slice(repair_sql):
                preserved = authored_window(sql)
                sql, window = preserved.sql, preserved.window
            elif sqlglot.parse_one(sql, dialect="trino").args.get("order") is not None:
                preserved = ordered_window(sql)
                sql, window = preserved.sql, preserved.window
            ensure_sql_available(snapshot, sql, snapshot.table(base).source_id)
            queried = run_sql(base, sql)
            scanned_bytes += queried.scanned_bytes
            if (window is None or window.kind == "authored") and unproved_cut(
                sql, len(queried.rows), authored_sql=repair_sql
            ):
                raise UnprovedOrder(order_problem or "unproved_result_size")
            found, values = shown(snapshot, value_sql, queried)
        except DataUnavailable as error:
            return PathAnswer(
                status="not_answerable",
                message=str(error),
                tokens=tokens,
                scanned_bytes=scanned_bytes,
            )
        except PopulationUnverified as error:
            last_error = str(error)
            failure_code = UNVERIFIED
            semantic = True
        except Unfiltered as error:
            last_error = str(error)
            failure_code = DEFAULT_UNAPPLIED
        except TimeAxisUnproved:
            last_error = f"[{TIME_AXIS_UNPROVED}] {TIME_AXIS_REPAIR}"
            failure_code = TIME_AXIS_UNPROVED
            semantic = True
            if axis_sql_hash is None:
                axis_sql_hash = canonical_sql_hash(repair_sql)
        except UnprovedOrder as error:
            last_error = (
                f"[{ORDER_UNPROVED}] The result reaches the display cap without a proved "
                f"order ({error}). Add an explicit deterministic top-level ORDER BY. "
                "Keep SELECT, FROM, JOIN, WHERE, GROUP BY, HAVING, LIMIT and OFFSET "
                "unchanged; do not change the calculation or its selected population."
            )
            failure_code = ORDER_UNPROVED
            semantic = True
            if order_body is None:
                order_body = calculation_hash(repair_sql)
        except (NotReadOnly, StopIteration) as error:
            last_error = f"읽기 전용 SELECT 한 문장이 아니거나 아는 테이블이 없습니다: {error}"
        except QueryFailed as error:
            from core.query.retry_policy import SelectionMismatch, semantic_failure

            last_error = f"실행 실패: {error}"
            scanned_bytes += error.scanned_bytes
            semantic = semantic_failure(error)
            failure_code = error.code if isinstance(error, SelectionMismatch) else ""
        else:
            pretty = sqlglot.parse_one(sql, dialect="trino").sql(dialect="trino", pretty=True)
            return PathAnswer(
                status="answered",
                sql=pretty,
                columns=found.columns,
                column_types=types_for(found.columns, found.types),
                column_schema=unknown_schema(len(found.columns)),
                rows=found.rows,
                notes=[
                    *([plain(written.reason)] if plain(written.reason) else []),
                    *unkept_rules(snapshot, sql, tables),
                    *texts(covered_said(snapshot, sql)),
                    # Its groups of no value and the code labels shown beside codes.
                    *texts(values),
                    *(texts([note("answer.catalog_linked")]) if fitted.linked else []),
                    *(texts([note("answer.catalog_trimmed")]) if fitted.dropped else []),
                ],
                tokens=tokens,
                scanned_bytes=scanned_bytes,
                result_window=window,
                # It says nothing of rules as a fact (unkept_rules reads names in the SQL).
                read=answer_read(snapshot, sql, None, source_id=snapshot.table(base).source_id),
            )
        failed = (repair_sql, last_error)
        failed_axis = written.time_axis
    return PathAnswer(
        status="not_answerable"
        if failure_code in {DEFAULT_UNAPPLIED, UNVERIFIED, ORDER_UNPROVED, TIME_AXIS_UNPROVED}
        else "failed",
        sql=failed[0] if failed else "",
        message=public_message()
        if failure_code == UNVERIFIED
        else ORDER_UNPROVED_MESSAGE
        if failure_code in {ORDER_UNPROVED, TIME_AXIS_UNPROVED}
        else last_error,
        tokens=tokens,
        failure_code=failure_code,
        scanned_bytes=scanned_bytes,
    )
