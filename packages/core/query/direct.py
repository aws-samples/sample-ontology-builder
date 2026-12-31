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
import re
from collections.abc import Callable, Sequence
from contextvars import copy_context
from dataclasses import dataclass
from datetime import date
from functools import partial
from typing import Any

import sqlglot
from pydantic import BaseModel, Field, ValidationError
from pydantic.json_schema import SkipJsonSchema

from core.analysis.athena import QueryFailed, QueryResult, ScanStopped
from core.analysis.json_text import fields_shown
from core.analysis.profile import ident
from core.bedrock import (
    EXPLORING_ANSWER_TOKENS,
    LONG_OUTPUT_TOKENS,
    READING_ANSWER_TOKENS,
    tokens_of,
)
from core.knowledge.days import earliest_day, newest_day
from core.knowledge.definitions import catalog_marks
from core.knowledge.identifiers import physical_ids
from core.knowledge.json_columns import field_name, field_names
from core.knowledge.labels import table_labels
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
)
from core.knowledge.row_identity import row_identity_of, withheld
from core.knowledge.semantics import (
    catalog_counts,
    dynamics_shown,
    fills_shown,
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
from core.prompts import text, without
from core.query import blank_figures, empty_items, given_numbers, path_progress, uncounted_unread
from core.query.asked_outputs import (
    OUTPUTS_FIELD,
    UNSHOWN_SAID,
    AskedOutput,
    labelled,
    sent_back,
    unshown,
)
from core.query.asked_outputs import said as unshown_said
from core.query.asked_words import asked as asked_sentence
from core.query.cache_blocks import said_once
from core.query.call_ended import (
    CONTEXT_FULL,
    CUT_OFF,
    MALFORMED,
    NO_CALL,
    REFUSED,
    called,
    calls,
    ended,
    stopped,
)
from core.query.chosen_call import one_call
from core.query.column_schema import unknown_schema
from core.query.context import (
    ContextTooLarge,
    ModelBusy,
    ModelTimeout,
    converse_within,
    estimated_tokens,
    prompt_text,
)
from core.query.data_availability import shown_availability
from core.query.default_filter import DEFAULT_UNAPPLIED, required_conditions, unapplied_defaults
from core.query.direct_order import UnprovedOrder, calculation_hash, prove_order
from core.query.entity_grain import GRAIN_SAID
from core.query.entity_grain import repair as grain_repair
from core.query.entity_grain import unheld as grain_unheld
from core.query.evaluate import NotReadOnly, read_only_tables
from core.query.exact_numbers import exact_numbers, final_rounding, narrowing_ranked_report
from core.query.explore import Explore, Explorer, PremiseUnmet, with_explored_fields
from core.query.explored import Learned, Premise, unmet
from core.query.filtered_ranking import rerank_filtered_report
from core.query.findings import of_column, of_metric, of_table
from core.query.findings import rules as findings_rules
from core.query.firewall import guard_sql, source_columns
from core.query.grounding import catalog_context
from core.query.grounding import check as grounding_check
from core.query.joined_text import in_sql as joined_in
from core.query.knowledge_use import given as knowledge_given
from core.query.lean import WRITINGS, WRITINGS_LEAN, Lean, fresh, with_refused_fields
from core.query.like_named import sql_misread
from core.query.log_base import base_notes
from core.query.notes import Note, note, plain, texts
from core.query.observation_order import writer_system
from core.query.path import (
    UNCHANGED,
    UNDEFINED_FIELD,
    PathAnswer,
    StatedPeriod,
    Undefined,
    types_for,
)
from core.query.previous_answer import (
    Change,
    Late,
    SqlEdit,
    late_conditions,
    previous_answer,
    unkept,
    unkept_message,
    unplaced_message,
    with_edit_fields,
)
from core.query.previous_answer import payload as previous_payload
from core.query.previous_answer import sent_notes as previous_notes
from core.query.prompt_knowledge import description_shown, labels_from
from core.query.proposals import (
    ASK_UNASKED,
    UNASKED_SAID,
    asked_before,
    left_unasked,
    rest_asked,
    unasked_repair,
    unasked_undefined,
)
from core.query.read import answer_read
from core.query.restricting_words import RESTRICTING_FIELD, RESTRICTING_SAID, Restricting
from core.query.restricting_words import sent_back as restricting_back
from core.query.restricting_words import sent_notes as restricting_notes
from core.query.restricting_words import unkept as restricting_unkept
from core.query.result_window import (
    ORDER_UNPROVED,
    ORDER_UNPROVED_MESSAGE,
    SQL_TIME_AXIS_REPAIR,
    TIME_AXIS_UNPROVED,
    ResultWindow,
    TimeAxisUnproved,
    WindowMismatch,
    WindowUnsupported,
    apply_window,
    authored_slice,
    authored_window,
    canonical_sql_hash,
    ordered_window,
    unproved_cut,
)
from core.query.said import SAID_FIELD, Said
from core.query.scan_estimate import estimate
from core.query.shown_values import shown
from core.query.sql_same import unique_sets
from core.query.told_parts import (
    ASK_MAPPING,
    TOLD_UNHELD,
    Told,
    ToldPart,
    column_said,
    formulas_asked,
    in_hand,
    mapping_sent,
    quoted,
    repair,
    unheld,
    unsourced,
)
from core.query.tooluse import decoded
from core.query.trim import FINDINGS, TARGET_TOKENS, TRIM_ORDER, Fitted, fit
from core.query.truth_tests import truth_tests
from core.query.untold_values import UNTOLD_SAID, Given, given, sql_conditions, untold_in
from core.query.untold_values import repair as untold_repair
from core.query.untold_values import sent_notes as untold_notes
from core.query.withheld_defaults import Unreached, held_sql, to_writer
from core.sources.catalog import labels_shown
from core.sqltree import Names, render
from core.untrusted import BLOCK

log = logging.getLogger(__name__)


def system_all() -> str:
    """Every rule the writer may be sent; its lifecycle rule (query/direct/lifecycle: the
    sticky reading and how this path writes entries) and its code sets' are left out of
    knowledge that shows neither, its JSON fields' (query/direct/json-fields) out of
    knowledge whose columns hold none, its definitions' in hand (query/direct/told) out of
    a question answered with none, and the documents' (query/semantics/document-rules) out
    of one whose tables no document says anything of."""
    return text("query/direct/system-all")


def system() -> str:
    """The prompt of knowledge that shows no `dynamics`, code sets or JSON fields, for a
    question with no definition in hand and no document's rule (as before them)."""
    return without(
        "query/direct/system-all",
        "query/direct/lifecycle",
        "query/direct/code-sets",
        "query/direct/json-fields",
        "query/direct/told",
        "query/semantics/document-rules",
    )


def _shows_json_fields(snapshot: KnowledgeSnapshot) -> bool:
    return any(c.json_fields for t in snapshot.tables for c in t.columns)


def system_for(snapshot: KnowledgeSnapshot, question: str = "") -> str:
    """The rules the writer is sent for this knowledge: the lifecycle rule only where a
    column shows `dynamics`, the code sets' only where its catalog lists some, the JSON
    fields' only where a column holds some, the told definitions' only where the question
    is answered with some (told_parts.in_hand), the documents' only where they state some
    of its tables. A rule about what no column shows is one more thing to read wrongly."""
    median = re.search(r"\bmedians?\b|중앙값|中央値", question, re.I)
    rules = without(
        "query/direct/system-all",
        *([] if shows_dynamics(snapshot) else ["query/direct/lifecycle"]),
        *([] if _code_sets(snapshot) else ["query/direct/code-sets"]),
        *([] if _shows_json_fields(snapshot) else ["query/direct/json-fields"]),
        *([] if in_hand(snapshot) else ["query/direct/told"]),
        *([] if snapshot._document_rules else ["query/semantics/document-rules"]),
        *(["query/direct/approx-percentiles"] if median else []),
    )
    return rules.rstrip() + "\n" + text("query/semantics/median") if median else rules


class WrittenSql(BaseModel):
    answerable: bool = Field(description="카탈로그로 답할 수 있으면 true")
    outputs: list[AskedOutput] = Field(default=[], description=OUTPUTS_FIELD)
    # The question's words narrowing its rows, and what keeps them (restricting_words).
    restricting: list[Restricting] = Field(default=[], description=RESTRICTING_FIELD)
    sql: str = Field(default="", description="Trino SELECT 한 문장")
    reason: str = Field(default="", description="가정한 것이나 답할 수 없는 이유 (질문의 언어로)")
    # What its words claim of the SQL, the data or the rows, quoted (said.py): the
    # code holds each to what was measured, never reading the words for it.
    said: list[Said] = Field(default=[], description=SAID_FIELD)
    undefined: list[Undefined] = Field(default=[], description=UNDEFINED_FIELD)
    # The parts of each definition in hand (told) as it applied them, quoted: the code holds
    # each, and every number a definition writes, to the SQL (told_parts.unheld).
    told_parts: list[ToldPart] = Field(
        default=[],
        description="told가 있을 때, 각 정의의 조건·기준값·구간·식의 항·값 대응·보이라고 한 "
        "수치를 하나씩: SQL에 어떻게 적용했는지(또는 적용하지 못한 이유)",
    )
    time_axis: str | None = Field(
        default=None,
        description=(
            "host 기본 최신 시간 window 요청에만 사용: 모든 그룹키를 출력하는 단순 최종 "
            "GROUP BY의 데이터 기반 DATE/TIMESTAMP 축 별칭. HAVING, window 표현식, "
            "SELECT/FROM 서브쿼리가 있으면 null이고 필요한 정렬은 SQL에 작성. "
            "생년월일 같은 날짜 범주나 기간 필터만 있는 경우도 null"
        ),
    )
    # A follow-up's record of the previous answer it edits (previous_answer.SqlEdit): in
    # the tool's schema only when there is one.
    edits_previous: SkipJsonSchema[bool] = False
    changed: SkipJsonSchema[list[Change]] = []
    # What it learned by looking at the data and what its SQL rests on (explored.
    # ExploredFields): in the tool's schema only when its writer may look (explore.py).
    learned: SkipJsonSchema[list[Learned]] = []
    rests_on: SkipJsonSchema[list[Premise]] = []
    # Why it refuses, by kind (lean.RefusedFields): in the tool's schema only when asked.
    refused_for: SkipJsonSchema[str] = ""
    lacks: SkipJsonSchema[list[str]] = []


class DirectError(ValueError):
    """The writer's call gave no SQL: `code`, how it ended (call_ended), and the tokens it
    spent (billed though it answered nothing)."""

    def __init__(self, message: str, code: str = "", tokens: dict[str, int] | None = None) -> None:
        super().__init__(message)
        self.code, self.tokens = code, dict(tokens or {})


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
    if table._month_clock_hidden:
        return {"key": key}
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


def _fields_told(
    snapshot: KnowledgeSnapshot, table: TableKnowledge, column: ColumnKnowledge
) -> dict[str, dict[str, Any]]:
    """What the documents say the values of a JSON column's fields mean, by field, as a
    column's value_labels are shown, with whose they are."""
    return {
        field.name: {
            "value_labels": labels_shown(dict(labels)),
            **labels_from(snapshot, table.id, field_name(column, field)),
        }
        for field in column.json_fields
        if (labels := column._field_labels.get(field.name))
    }


def catalog(
    snapshot: KnowledgeSnapshot,
    *,
    measured: bool = False,
    only: set[str] | None = None,
    findings: bool = False,
) -> dict[str, Any]:
    """What the model writes SQL over: every table it may read, and their rules. `measured`:
    with what the analysis counted of each (its rows, its unique column sets, how much of
    a join meets its other side), which a writer that may look at the data (explore.py)
    would otherwise ask it for. `only`: the entries about these tables alone, their joins
    to any table among them. `findings`: with what the analysis read of each table, column
    and metric (findings.py)."""
    # Every metric's SQL below reads its table's rules: worked out once, not per metric.
    snapshot = with_row_rules(snapshot)
    tables = []
    shown_labels = table_labels(snapshot)  # alike labels told apart (labels.py)
    for table in snapshot.tables:
        if only is not None and table.id not in only:
            continue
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
        fields = field_names(table)  # the spec path's columns: read here by json_fields
        tables.append(
            {
                "table": f"{table.database}.{table.name}",
                "label": shown_labels[table.id],
                "role": table.role,
                **(of_table(table) if findings else {}),
                # What identifies one row, counted unique, and the column sets counted to
                # repeat across rows (knowledge/verify.py): an entity is grouped by its key,
                # never by a column that names several of them.
                **({"key": table.key_columns} if table.key_verified and table.key_columns else {}),
                **({"not_unique": table.counted_not_unique} if table.counted_not_unique else {}),
                **({"unique": table.unique_sets} if measured and table.unique_sets else {}),
                **({"rows": table.rows} if measured and table.rows is not None else {}),
                "newest_data": None
                if table._month_clock_hidden
                else table.latest_partition
                or ({"date": table.newest_date} if table.newest_date else None),
                **shown_availability(snapshot, table.id),
                "columns": [
                    {
                        "name": c.name,
                        "type": c.type,
                        "label": c.label,
                        **(of_column(c) if findings else {}),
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
                        **fills_shown(snapshot, table, c),
                        **({"dynamics": shown} if (shown := dynamics_shown(c)) else {}),
                        **(
                            {
                                "json_fields": fields_shown(
                                    c.name, c.json_fields, told=_fields_told(snapshot, table, c)
                                )
                            }
                            if c.json_fields
                            else {}
                        ),
                    }
                    for c in table.columns
                    # One that does not say who all its rows are, and may not be told what does:
                    # SQL written for this person could only count those rows as one.
                    if c.name not in fields and not withheld(table, c.name)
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
            **({"found": round(j.coverage, 4)} if measured and j.coverage is not None else {}),
            **({"repeated_keys": j.parent_repeats} if measured and j.parent_repeats else {}),
        }
        for j in snapshot.joins
        if j.child_table in by_id
        and j.parent_table in by_id
        and (only is None or j.child_table in only or j.parent_table in only)
        and not any(
            withheld(by_id[j.child_table], c) or withheld(by_id[j.parent_table], p)
            for c, p in j.pairs
        )
    ]
    metrics = []
    # What a metric counts in time, beside those whose label names several things.
    counts = catalog_counts(snapshot)
    defined = catalog_marks(snapshot, lambda m: f"{m.label} ({shown_labels.get(m.table, m.table)})")
    for metric in snapshot.metrics:
        if metric.status != "valid" or (only is not None and metric.table not in only):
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
                **(of_metric(metric) if findings else {}),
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
        **({"document_rules": rules} if (rules := snapshot._document_rules) else {}),
        # A project with no source context is asked as before: its words and meanings.
        "terms": [
            {
                "term": t.term,
                "meaning": t.meaning,
                **({"counted": how} if (how := _how_counted(snapshot, t)) else {}),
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


def _how_counted(snapshot: KnowledgeSnapshot, term: TermKnowledge) -> str:
    """What a document or its owner settled of a subject its average repeats, by the names
    this catalog gives the columns."""
    from core.query.document_pairs import how_counted

    return how_counted(snapshot, term, lambda table, column: f"{table}.{column}")


def described(snapshot: KnowledgeSnapshot, tables: set[str]) -> dict[str, Any]:
    """The catalog's entries of `tables` in full, as an exploring writer opens them: their
    columns and rules, their joins to any table, their metrics, the terms and the code lists
    that are of them."""
    whole = catalog(snapshot, measured=True, only=tables, findings=True)
    codes = {
        c.code_domain for t in snapshot.tables if t.id in tables for c in t.columns if c.code_domain
    }
    of_them = {t.term for t in snapshot.terms if any(r.table in tables for r in t.refers)}
    return {
        "tables": whole["tables"],
        "joins": whole["joins"],
        "metrics": whole["metrics"],
        "code_lists": {k: v for k, v in whole["code_lists"].items() if k in codes},
        "terms": [t for t in whole["terms"] if t["term"] in of_them],
    }


def _code_sets(snapshot: KnowledgeSnapshot) -> dict[str, dict[str, Any]]:
    """Each code set a column of the catalog is of, with the condition that keeps a row to its
    members (the definition table's cond.code_set): {code} the column, {day} the row's own day as a
    DATE. The dictionary is read at its newest partition and by its rules."""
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
        where = [f"s.{ident(s.code_column)} = {{code}}"]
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
                "EXISTS (SELECT 1 FROM "
                f"{ident(dictionary.database)}.{ident(dictionary.name)} AS s WHERE "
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


def fitted_catalog(
    snapshot: KnowledgeSnapshot,
    *,
    question: str = "",
    explorer: Explorer | None = None,
    findings: bool = False,
) -> Fitted:
    """The CATALOG block the model is sent: cut toward the target when past it. `explorer`:
    with what was measured, for a writer that may look at the data. `findings`: with what
    the analysis found of each table, column and metric, the first thing cut."""
    return fit(
        "direct",
        snapshot,
        lambda shown, taken: (
            "CATALOG "
            + json.dumps(
                catalog(
                    shown,
                    measured=explorer is not None,
                    findings=findings and FINDINGS not in taken,
                ),
                ensure_ascii=False,
            )
        ),
        _system(snapshot, question, explorer, findings)
        + BLOCK["text"]
        + json.dumps(
            tool_spec()
            if explorer is None
            else [with_explored_fields(tool_spec()), *explorer.tools()],
            ensure_ascii=False,
        ),
        kinds=(
            *((FINDINGS,) if findings else ()),
            *(k for k in TRIM_ORDER if k != "alike"),
        ),
    )


def _system(
    snapshot: KnowledgeSnapshot, question: str, explorer: Explorer | None, findings: bool = False
) -> str:
    """The writer's rules; after them what the catalog's findings are when it is shown them,
    then how it may look at the data when it may."""
    rules = writer_system(system_for(snapshot, question), question, snapshot)
    more = [
        *((findings_rules(),) if findings else ()),
        *((explorer.rules(),) if explorer is not None else ()),
    ]
    return "\n\n".join([rules.rstrip(), *more]) if more else rules


# SQL that was written and did not answer: the engine failed it, it was stopped at its scan
# cap, or it was never run (no single read-only SELECT over tables the knowledge holds).
RUN_FAILED = "direct.run_failed"
# SQL right only while the data holds something that it does not, or that was not checked.
PREMISE_UNMET = "direct.premise_unmet"
PREMISE_UNMET_MESSAGE = (
    "계산이 기대는 전제를 지금 데이터에서 확인하지 못해 답을 확정하지 못했습니다."
)
# A writer asking to look again after it was told it may not.
LOOKS_SPENT = "direct.looks_spent"
SCAN_STOPPED = "direct.scan_stopped"
NOT_ALLOWED = "direct.not_allowed"
EMPTY_SQL = "[direct.empty_sql] 모델이 답할 수 있다고 하고 SQL을 쓰지 않았습니다."


def write_sql(
    question: str,
    snapshot: KnowledgeSnapshot,
    client: Any,
    model_id: str,
    today: date,
    *,
    history: list[dict[str, str]] | None = None,
    examples: list[dict[str, Any]] | None = None,
    failed: tuple[str, str] | None = None,
    fitted: Fitted | None = None,
    periods: tuple[StatedPeriod, ...] = (),
    explorer: Explorer | None = None,
    lean: bool = False,
    findings: bool = False,
) -> tuple[WrittenSql, dict[str, int]]:
    """`failed`: SQL written before for this question, and why it did not run, or what
    it left out of a definition in hand (told_parts) or of what the question asked to be
    shown (asked_outputs), or what the review doubts of its answer (doubted_back), said as
    it is. `fitted`: the catalog, fitted already
    (fitted_catalog). `periods`: the question's relative periods with the days code found
    (path.StatedPeriod). `explorer`: how it may look at the data first (explore.py), the
    conversation of its earlier writings kept in it; None: it writes at once. `lean`: it
    records why it refuses by kind (lean.RefusedFields), and is told to call its tool, not
    forced to (chosen_call). `findings`: what the analysis found of what the catalog names
    is in it (findings.py)."""
    from core.query.fallback_columns import catalog_matches, requested_score_fields

    fitted = fitted or fitted_catalog(
        snapshot, question=question, explorer=explorer, findings=findings
    )
    system = [{"text": _system(snapshot, question, explorer, findings)}, BLOCK, *fitted.blocks()]
    from core.query.alike_tables import selection_payload
    from core.query.asked_words import reader_payload
    from core.query.partitioned_scope import payload as partitioned_payload
    from core.query.record_source import population_payload

    payload: dict[str, Any] = {
        "today": today.isoformat(),
        "question": question,
        **reader_payload(),
        **selection_payload(snapshot),
        **partitioned_payload(snapshot),
        **population_payload(snapshot),
        **catalog_matches(snapshot, fitted),
        # The answer shown before it, when there is one: what an edit of it starts from.
        **previous_payload("sql"),
    }
    if "previous_answer" in payload and re.search(
        r"\b(?:count|number) of (?:valid |qualifying )?observations?\b", question, re.I
    ):
        payload["observation_population"] = text("query/semantics/observation-population")
    if periods:
        payload["periods"] = [p.payload() for p in periods]
    if told := in_hand(snapshot):
        payload["told"] = [d.payload() for d in told]
    label_choices = list(
        dict.fromkeys(
            clause.strip()
            for reply in in_hand(snapshot, documents=False, earlier=False)
            for clause in re.split(r"(?<=[.!?])\s+|\n+", reply.words)
            if re.match(
                r"\s*(?:please\s+)?label\s+(?:those|these|everything|them|all|each|the)\b",
                clause,
                re.I,
            )
            and quoted(clause)
        )
    )
    if label_choices:
        payload["clarified_output_labels"] = {
            "statements": label_choices,
            "rule": (
                "Use the participant's clarified display labels for the "
                "corresponding categories. An explicit later change to those labels "
                "takes precedence."
            ),
        }
    if examples:
        payload["examples"] = examples
    payload.update(requested_score_fields(question, fitted))
    messages = []
    said = ""
    for turn in history or []:
        messages.append({"role": "user", "content": [{"text": turn["question"]}]})
        messages.append({"role": "assistant", "content": [{"text": turn["summary"]}]})
    messages.append(
        {"role": "user", "content": [{"text": json.dumps(payload, ensure_ascii=False)}]}
    )
    messages = said_once(messages)
    if failed:
        sql, error = failed
        if pair := payload.get("stored_score_fields"):
            error += (
                "\nThe catalog pairs these two fields on the same record: "
                f"{pair['score']} and {pair['classification']}. Keep both in the "
                "corrected report when the person requests the recorded score and its category. "
                "Return the single requested category from that record. Only add a separately "
                "calculated category when the person asked for both. If their requested "
                "classification uses custom thresholds, apply those thresholds."
            )
        # Left out of a definition in hand, or of what the question asked to be shown: said
        # as such.
        said = (
            error.removeprefix(TOLD_UNHELD)
            if error.startswith(
                (
                    TOLD_UNHELD,
                    DOUBTED_SAID,
                    UNSHOWN_SAID,
                    UNASKED_SAID,
                    UNTOLD_SAID,
                    RESTRICTING_SAID,
                    GRAIN_SAID,
                    empty_items.LOST_SAID,
                    blank_figures.BLANK_SAID,
                )
            )
            else f"이 SQL은 실행하지 못했습니다: {error}\n고쳐서 다시 답하세요."
        )
        # Its turn as it answered; never an empty block (Bedrock refuses one).
        messages.append({"role": "assistant", "content": [{"text": sql.strip() or "(빈 SQL)"}]})
        messages.append({"role": "user", "content": [{"text": said}]})
    if explorer is not None:
        if explorer.talk.begun:
            explorer.talk.told(said)
        else:
            explorer.talk.begin(messages)
        return _explored(explorer, client, model_id, system, lean=lean)
    tool = with_edit_fields(tool_spec(), SqlEdit)
    path_progress.doing("direct_write")
    response, spent = one_call(
        partial(converse_within, client, "direct"),
        {
            "modelId": model_id,
            "system": system,
            "messages": messages,
            # No sampling setting: the model refuses `temperature` (phase 3 measures what
            # varies).
            "inferenceConfig": {"maxTokens": READING_ANSWER_TOKENS},
        },
        with_refused_fields(tool) if lean else tool,
        told=lean,
        holds=_in_form,
    )
    try:
        return _written(response), spent
    except DirectError as failure:
        raise DirectError(str(failure), failure.code, spent) from failure


# Of the prompt's tokens (trim.TARGET_TOKENS), what a turn's looks and opened tables leave
# for the turn that asked for them and the SQL told back.
ROOM_KEPT = 10_000
# What a writer that ended its turn without recording an answer is told.
_RECORD = (
    "답이 기록되지 않았습니다. 최종 SQL을 record_sql로 기록하세요. 답할 수 없으면 record_sql에 "
    "answerable=false와 이유를 기록하세요."
)


def _added(spent: dict[str, int], more: dict[str, int]) -> dict[str, int]:
    return {k: spent.get(k, 0) + more.get(k, 0) for k in spent | more}


def _explored(
    explorer: Explorer,
    client: Any,
    model_id: str,
    system: list[dict[str, Any]],
    *,
    lean: bool = False,
) -> tuple[WrittenSql, dict[str, int]]:
    """The SQL of a writer that may look at the data first: each turn it asks to look is
    read and told to it, until it records the SQL. One that records it at once makes the
    one call it always did. A turn cut at its limit is asked again with a higher one, and
    one that recorded nothing, or not in form, is told so once: any other way of ending
    without SQL is said as it is (DirectError), with all it spent."""
    waits = explorer.client is not None
    most = EXPLORING_ANSWER_TOKENS if waits else READING_ANSWER_TOKENS
    record = with_explored_fields(with_edit_fields(tool_spec(), SqlEdit))
    tools = [with_refused_fields(record) if lean else record, *explorer.tools()]
    spent: dict[str, int] = {}
    reminded = closed = False
    while True:
        request = {
            "modelId": model_id,
            "system": system,
            "messages": explorer.talk.messages,
            # Never forced: the model may not be, and the choice to look is its own.
            "toolConfig": {"tools": tools, "toolChoice": {"auto": {}}},
            "inferenceConfig": {"maxTokens": most},
        }
        # What it is told next has room in the prompt, its own turn beside it.
        explorer.room = TARGET_TOKENS - ROOM_KEPT - estimated_tokens(prompt_text(request))
        try:
            path_progress.doing("direct_write", read=explorer.read_count())
            response = _waited(explorer.client or client, client, request)
        except (ContextTooLarge, ModelBusy) as error:
            raise DirectError(str(error), error.code, spent) from error
        spent = _added(spent, tokens_of(response.get("usage", {})))
        if stopped(response):
            # Its turn is not whole: never kept in the conversation, only asked again.
            failure = _unwritten(response)
            longer = waits and most < LONG_OUTPUT_TOKENS and explorer.in_time()
            if failure.code == f"direct.{CUT_OFF}" and longer:
                most = LONG_OUTPUT_TOKENS
                continue
            if failure.code == f"direct.{MALFORMED}" and not reminded:
                reminded = True
                continue
            raise DirectError(str(failure), failure.code, spent)
        explorer.talk.wrote(response["output"]["message"])
        asked = calls(response)
        try:
            if any(call.get("name") == "record_sql" for call in asked) or not asked:
                return _written(response), spent
        except DirectError as failure:
            if reminded:
                raise DirectError(str(failure), failure.code, spent) from failure
            reminded = True
            explorer.talk.told(
                _RECORD
                if failure.code == f"direct.{NO_CALL}"
                else f"{failure}\n형식에 맞게 다시 기록하세요."
            )
            continue
        if not explorer.turn(asked):
            if closed:
                raise DirectError(
                    "모델이 탐색 한도를 넘어 계속 조회만 요청해 SQL을 쓰지 않았습니다.",
                    LOOKS_SPENT,
                    spent,
                )
            closed = True


def _waited(patient: Any, client: Any, request: dict[str, Any]) -> Any:
    """`request` asked of `patient`, a client that waits for one long answer and asks once;
    turned away as busy, of `client`, whose own retries wait for the model. One not
    answered in time is not asked again: it would take as long."""
    try:
        return converse_within(patient, "direct", **request)
    except ModelTimeout:
        raise
    except ModelBusy:
        if patient is client:
            raise
        return converse_within(client, "direct", **request)


def _written(response: dict[str, Any]) -> WrittenSql:
    """The SQL a writer's response records; DirectError, coded by how the call ended, when
    it holds none."""
    call = called(response, "record_sql")
    if call is None:
        raise _unwritten(response)
    try:
        return WrittenSql.model_validate(decoded(call["input"]))
    except ValidationError as error:
        how = ended(response, "record_sql", malformed=True)
        raise DirectError(
            f"SQL 답이 형식에 맞지 않습니다: {error}", f"direct.{how.why}", how.tokens
        ) from error


def _in_form(given: Any) -> bool:
    try:
        return WrittenSql.model_validate(decoded(given)) is not None
    except ValidationError:
        return False


def _unwritten(response: dict[str, Any]) -> DirectError:
    """Why a response records no SQL, by how the call ended: each its own failure, so that
    only the one a second try can mend is tried again."""
    how = ended(response, "record_sql")
    code = f"direct.{how.why}"
    log.warning("%s stop=%s output=%d", code, how.stop, how.tokens["output"])
    if how.why == CUT_OFF:
        return DirectError("모델이 SQL을 다 쓰기 전에 출력 한도에 닿았습니다.", code, how.tokens)
    if how.why == CONTEXT_FULL:
        return DirectError(
            "질문에 싣는 내용이 모델이 읽을 수 있는 길이를 넘어 SQL을 쓰지 못했습니다.",
            code,
            how.tokens,
        )
    if how.why == REFUSED:
        return DirectError("모델 제공자가 이 요청의 SQL 작성을 거절했습니다.", code, how.tokens)
    if how.why == MALFORMED:
        return DirectError("모델의 SQL 답이 읽을 수 없는 형식입니다.", code, how.tokens)
    return DirectError("모델이 SQL을 쓰지 않았습니다.", code, how.tokens)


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


def _output_names(sql: str) -> list[str] | None:
    """The names of the outputs the SQL's outermost SELECT gives (its result's columns);
    None when it does not parse (its run says why)."""
    try:
        return list(sqlglot.parse_one(sql, dialect="trino").named_selects)
    except sqlglot.errors.SqlglotError:
        return None


class Unfiltered(Exception):
    """SQL that leaves a person's default filter out (default_filter.unapplied_defaults):
    what it must add, for the model writing it again."""


def _with_rules(snapshot: KnowledgeSnapshot, sql: str) -> str:
    """`sql` as it runs, the row rules the host adds and its numbers as exact_numbers
    writes them included: what the previous answer's SQL, which ran so, is compared with
    (a rounding it compared is unrounded in it). As written when the rules cannot be added
    (its run says why)."""
    from core.query.recursive_with import recursion_listed
    from core.query.row_policy import protect_row_policies
    from core.query.text_match import insensitive_like

    try:
        listed = insensitive_like(recursion_listed(sql, snapshot))
        return exact_numbers(protect_row_policies(snapshot, listed), snapshot)
    except QueryFailed, NotReadOnly, sqlglot.errors.SqlglotError:
        return sql


def _given(
    snapshot: KnowledgeSnapshot,
    question: str,
    told: list[Told],
    periods: tuple[StatedPeriod, ...],
    history: list[dict[str, str]] | None,
) -> Given:
    """What the writer was given beside the question (write_sql's payload: the family's
    values, the partitions, the answer before it, the periods, the definitions in hand;
    and the conversation's turns): what a value its conditions keep rows by may be said
    by (untold_values). Never the confirmed examples: a value of another question's is
    none this one gave (core.query.worked_examples)."""
    from core.query.alike_tables import selection_payload
    from core.query.partitioned_scope import payload as partitioned_payload

    beside = {
        **selection_payload(snapshot),
        **partitioned_payload(snapshot),
        **previous_payload("sql", for_literals=True),
        **({"periods": [p.payload() for p in periods]} if periods else {}),
        **({"told": [d.payload() for d in told]} if told else {}),
        **({"history": history} if history else {}),
    }
    return given(snapshot, question, [json.dumps(beside, ensure_ascii=False, default=str)])


# What its writer is told of an answer the review would refuse.
DOUBTED_SAID = (
    "이 SQL은 실행됐지만, 그 답을 질문과 대조한 검토는 질문과 다른 것을 계산했다고 봅니다:"
)


def doubted_back(problem: str) -> str:
    """The review's doubt of an answer as the writer of its SQL is told it: the doubt may be
    the review's own mistake, and its writer, who read the catalog, may say so by keeping
    the SQL."""
    return (
        f"{DOUBTED_SAID} {problem.strip()}\n질문, 사용자가 알려 준 답, document_rules에 비추어 "
        "맞는 지적이면 질문이 묻는 계산으로 고쳐 다시 답하세요. 맞지 않으면 같은 SQL을 그대로 "
        "다시 답하세요."
    )


def _same_sql(one: str, other: str) -> bool:
    try:
        return canonical_sql_hash(one) == canonical_sql_hash(other)
    except sqlglot.errors.SqlglotError, WindowMismatch:
        return one.strip() == other.strip()


@dataclass
class _Shown:
    """Of an answer that ran, what its writer was not told yet: that its result does not show
    what was asked in its form, leaves rows out of a sum one item of which they lack
    (empty_items), or shows figures empty in every row (blank_figures). The SQL as it was
    written (never the row rules the host adds), what to tell its writer, and what the answer
    written again says it was sent back for. `blank`: how many figures of the answer that ran
    last are so empty."""

    sql: str = ""
    back: str = ""
    why: tuple[Note, ...] = ()
    blank: int = 0


def answer_directly(
    question: str,
    snapshot: KnowledgeSnapshot,
    *,
    client: Any,
    model_id: str,
    run_sql: Callable[..., QueryResult],
    today: date,
    history: list[dict[str, str]] | None = None,
    examples: list[dict[str, Any]] | None = None,
    periods: tuple[StatedPeriod, ...] = (),
    explore: Explore | None = None,
    lean: Lean | None = None,
    findings: bool = False,
) -> PathAnswer:
    """SQL the model writes, run once and, when it fails, written again once. SQL that
    leaves out a part of a definition in hand (told_parts) or an output the question asks
    for (the writer's own record of them, asked_outputs) is sent back once, both said in
    one turn, before it runs; a result that shows an asked output in another form than
    asked, never sent back yet, is written again once, told which. So is one whose sums leave
    out many rows for want of one item (empty_items), or that shows a figure empty in every
    row (blank_figures): its writer keeps the SQL where that is right. The answer that shows
    more is kept, the rest said (PathAnswer.unshown, its notes). An answer can be asked again
    (PathAnswer._again): its writer, told what the review doubts of it, writes once more,
    held to all the first was, or keeps its SQL (UNCHANGED). `explore`: its writer may look
    at the data before it writes, and open tables its prompt leaves out (explore.py); what
    it looked at is kept with its answer, or with its having none. `lean`: it records why
    it refuses by kind, and SQL the engine fails for a new reason is written a third time
    (lean.py). `findings`: it is told what the analysis found of what its catalog names
    (findings.py)."""
    asked = _Shown()
    # What its SQL rests on is checked through it, a writer that may look or not.
    explorer = Explorer(
        question,
        snapshot,
        run_sql,
        explore or Explore(),
        partial(described, snapshot) if snapshot._linked is not None else None,
    )

    def once(back: tuple[str, str] | None, sent_for: Sequence[Note] = ()) -> PathAnswer:
        return _answer_once(
            question,
            snapshot,
            client=client,
            model_id=model_id,
            run_sql=run_sql,
            today=today,
            history=history,
            examples=examples,
            periods=periods,
            back=back,
            sent_for=sent_for,
            asked=asked,
            explorer=explorer,
            looks=explore is not None,
            lean=lean,
            findings=findings,
        )

    def looked(got: PathAnswer) -> PathAnswer:
        kept = got.explored or explorer.explored()
        return got if kept is None else got.model_copy(update={"explored": kept})

    def written(back: tuple[str, str] | None) -> PathAnswer:
        first = once(back)
        if first.status != "answered" or not asked.sql:
            return looked(first)
        blank = asked.blank
        again = once((asked.sql, asked.back), asked.why)
        spent = _added(first.tokens, again.tokens)
        scanned = first.scanned_bytes + again.scanned_bytes
        better = (
            again.status == "answered"
            and len(again.unshown) <= len(first.unshown)
            and asked.blank <= blank
            and (bool(again.rows) or not first.rows)
        )
        kept = again if better else first
        return looked(kept.model_copy(update={"tokens": spent, "scanned_bytes": scanned}))

    got = written(None)
    if got.status == "answered":
        # Asked in the context it was written in: the records it has to keep, what stops it.
        within, sql = copy_context(), got._authored
        got._again = lambda problem: within.run(written, (sql, doubted_back(problem)))
    return got


def _answer_once(
    question: str,
    snapshot: KnowledgeSnapshot,
    *,
    client: Any,
    model_id: str,
    run_sql: Callable[..., QueryResult],
    today: date,
    history: list[dict[str, str]] | None,
    examples: list[dict[str, Any]] | None,
    periods: tuple[StatedPeriod, ...],
    back: tuple[str, str] | None,
    sent_for: Sequence[Note],
    asked: _Shown,
    explorer: Explorer,
    looks: bool,
    lean: Lean | None = None,
    findings: bool = False,
) -> PathAnswer:
    """answer_directly's SQL, written and run, written again once when it fails, sent
    back once before it runs when it leaves out a told part or an asked output; `back`:
    SQL that ran and what its result did not show as asked, left out or showed empty, said
    first (then nothing is sent back again; `sent_for`: what the answer says of it), or what
    the review doubts of its answer (doubted_back: then it is a first writing again, unless
    its writer keeps the SQL). `asked` hears what a result did not show as asked, left out or
    showed empty, unsent.
    `explorer`: what its SQL rests on is checked through it; `looks`: whether its writer
    may look at the data through it too."""
    from core.query.data_availability import DataUnavailable, ensure_sql_available
    from core.query.fallback_columns import without_recorded_bounds
    from core.query.record_source import (
        UNVERIFIED,
        PopulationUnverified,
        public_message,
        verify_requested_population,
    )
    from core.query.recursive_with import recursion_listed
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
    # A writer that may look at the data is asked with its conversation (explore.py), one
    # told what the analysis found with that in its catalog (findings.py).
    exploring: dict[str, Any] = {"explorer": explorer} if looks else {}
    if findings:
        exploring["findings"] = True
    asked_lean: dict[str, Any] = {"lean": True} if lean is not None else {}
    writings = WRITINGS
    # What the engine said of each SQL that did not run (lean.fresh).
    heard: list[str] = []
    fitted = fitted_catalog(snapshot, question=question, **exploring)
    knowledge_given("direct", fitted)
    semantic = False
    order_body: str | None = None
    axis_body: str | None = None
    scanned_bytes = 0
    told = in_hand(snapshot)
    # An edit of the previous answer (previous_answer.py) is held to what it keeps of it.
    previous = previous_answer()
    rank_words = [question, *(t.words for t in in_hand(snapshot, documents=False, earlier=False))]
    if previous is not None and narrowing_ranked_report(question):
        rank_words.extend(previous.rank_words)
    final_precision = final_rounding(rank_words)
    catalog = {c.name.casefold() for t in snapshot.tables for c in t.columns}
    layout = {
        physical: [c.name for c in t.columns]
        for t in snapshot.tables
        if known.get(physical := f"{t.database}.{t.name}".lower()) == t.id
    }
    # Sent back once for what it left out of a definition in hand (told_parts), of what
    # the question asks to be shown (asked_outputs) or of the previous answer it edits
    # (previous_answer.unkept), and a condition its edit adds after a step ranking the
    # same rows without it (previous_answer.unplaced), an entity's figure counted at another
    # grain (entity_grain), all in one turn: one more writing,
    # the retry for a SQL that does not run kept. Said back already (`back`): not again.
    failed = back
    doubted = back is not None and back[1].startswith(DOUBTED_SAID)
    # Whether its writer may answer what it is told by keeping the SQL.
    may_keep = doubted or (
        back is not None and back[1].startswith((empty_items.LOST_SAID, blank_figures.BLANK_SAID))
    )
    may_send = back is None or doubted
    told_sent = False
    premise_told = False
    # What its first writing was sent back for (untold, restricting, the previous answer):
    # said on the answer it gives, coded; and that the answer before it was doubted, or what
    # else that one was sent back for.
    sent: list[Note] = [note("answer.retried_doubted")] if doubted else [*sent_for]
    # What a value its conditions keep rows by may be said by (untold_values), and the
    # question's restricting words held to them (restricting_words): read once.
    was_given = _given(snapshot, question, told, periods, history)

    def spend(more: dict[str, int]) -> None:
        nonlocal tokens
        tokens = _added(tokens, more)

    # What tells a number no text writes in figures from one a text says in words.
    reads_numbers = given_numbers.reader(client, model_id, snapshot, spend)
    for attempt in range(WRITINGS_LEAN + 1):
        if attempt >= writings + told_sent:
            break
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
                **exploring,
                **asked_lean,
            )
        except PopulationUnverified as error:
            return PathAnswer(
                status="not_answerable",
                message=error.public_message,
                tokens=tokens,
                failure_code=UNVERIFIED,
                scanned_bytes=scanned_bytes,
            )
        except (DirectError, ContextTooLarge, ModelBusy) as error:
            # What it spent before the call that gave no SQL is still what it spent.
            return PathAnswer(
                status="failed",
                message=str(error),
                tokens=_added(tokens, error.tokens) if isinstance(error, DirectError) else tokens,
                failure_code=error.code,
                scanned_bytes=scanned_bytes,
            )
        tokens = {k: tokens.get(k, 0) + v for k, v in used.items()}
        if not written.answerable:
            again = next(
                (
                    u.term
                    for u in written.undefined
                    if u.term.strip() and asked_before(snapshot, u.term, u.kind, u.options)
                ),
                None,
            )
            if again is not None and may_send and not told_sent:
                # The whole question refused for one piece this conversation asked already
                # and could not get: read again for the rest, that figure left out and
                # named with what it needs (proposals; 2026-12-05 ruling).
                told_sent = True
                failed = (
                    written.sql.strip(),
                    TOLD_UNHELD + rest_asked(snapshot, again, ASK_MAPPING),
                )
                failed_axis = written.time_axis
                continue
            return PathAnswer(
                status="not_answerable",
                message=plain(written.reason),
                undefined=written.undefined,
                refused_for=written.refused_for,
                lacks=written.lacks,
                said=written.said,
                tokens=tokens,
                scanned_bytes=scanned_bytes,
            )
        sql = truth_tests(written.sql.strip().rstrip(";"))
        from core.query.fixed_char_list import displayed as display_fixed_char_ids

        sql = authored = display_fixed_char_ids(sql, question, snapshot)
        if may_keep and back is not None and sql and _same_sql(sql, back[0]):
            # Told of it, its writer keeps the SQL: nothing new to run, or to review.
            return PathAnswer(status=UNCHANGED, sql=sql, tokens=tokens, scanned_bytes=scanned_bytes)
        if (
            failed is not None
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
                status="not_answerable",
                message=said,
                said=written.said,
                tokens=tokens,
                scanned_bytes=scanned_bytes,
            )
        if not (may_send and not told_sent) and (
            still := unsourced(told, sql, snapshot, reads_numbers, again=True)
        ):
            # Told already, and still reading a column's values as numbers no one gave:
            # never run so. Asked back, openly, when no path answers (answer._asked_undefined).
            column = column_said(still[0], snapshot)
            return PathAnswer(
                status="not_answerable",
                message=asked_sentence("mapping_unsaid", options="", word=column),
                undefined=[
                    Undefined(
                        term=column,
                        kind="mapping",
                        question=asked_sentence("mapping", options="", word=column),
                    )
                ],
                said=written.said,
                tokens=tokens,
                scanned_bytes=scanned_bytes,
            )
        unasked = left_unasked(snapshot, written.outputs, formulas_asked())
        if not (may_send and not told_sent) and unasked:
            # Told already, and still leaving out a figure no one was asked for: asked
            # back how it is computed, never answered as a part (proposals.left_unasked).
            asking = unasked_undefined(unasked[0])
            return PathAnswer(
                status="not_answerable",
                message=asking.question,
                undefined=[asking],
                said=written.said,
                tokens=tokens,
                scanned_bytes=scanned_bytes,
            )
        if may_send and not told_sent:
            # What it left out of a definition in hand, and each column's values it reads
            # as numbers no one gave (told_parts: with no definition in hand too).
            held = unheld(told, written.told_parts, sql, snapshot, numbers_reader=reads_numbers)
            missing = without_recorded_bounds(
                [u for u in held if u.kind != "declined"], question, fitted, told, sql
            )
            # A document's formula the question names, read as a like-named column instead.
            missing += sql_misread(snapshot, question, sql, told, written.outputs)
            names = _output_names(sql)
            # An output not there, or one its SQL writes in another form than asked (joined
            # text as JSON, by another separator; a JSON value as joined text): before it runs.
            absent = (
                unshown(written.outputs, names, joined=joined_in(sql)) if names is not None else []
            )
            lost: list[str] = []
            late: list[Late] = []
            if previous is not None and written.edits_previous:
                ruled = _with_rules(snapshot, sql)
                lost = unkept(previous, ruled, written.changed, catalog, unique_sets(snapshot))
                # Its numbers as they run (exact_numbers), as the previous answer's ran: a
                # compared rounding it kept is a condition that answer holds already.
                late = late_conditions(previous, exact_numbers(sql, snapshot), layout)
            conditions = sql_conditions(snapshot, sql)
            untold = untold_in(was_given, conditions)
            unread = restricting_unkept(snapshot, was_given, written.restricting, conditions)
            # An entity's figure at another grain, by the measured keys and listed joins.
            grains = grain_unheld(snapshot, sql, written.outputs, told, written.told_parts)
            # The rows a document leaves out of every figure, of which it says nothing.
            uncounted = uncounted_unread.in_sql(snapshot, sql)
            found_so = (missing, absent, unasked, lost, late, untold, unread, grains, uncounted)
            if any(found_so):
                if missing:
                    log.info("direct.told_unheld %d", len(missing))
                if unasked:
                    log.info("direct.left_unasked %d", len(unasked))
                if lost:
                    log.info("direct.previous_unkept %d", len(lost))
                if late:
                    log.info("direct.previous_unplaced %d", len(late))
                if untold or unread:
                    log.info("direct.untold %d restricting=%d", len(untold), len(unread))
                if grains:
                    log.info("direct.grain_unheld %s", ",".join(g.kind for g in grains))
                if uncounted:
                    log.info("direct.rows_left_out_unread %d", len(uncounted))
                said_back = [
                    *([repair(missing)] if missing else []),
                    *([sent_back(absent)] if absent else []),
                    *([unasked_repair(unasked, ASK_UNASKED)] if unasked else []),
                    *([unkept_message(lost)] if lost else []),
                    *([unplaced_message([x.said() for x in late])] if late else []),
                    *([untold_repair(untold, ruled=bool(was_given.rules))] if untold else []),
                    *([restricting_back(unread)] if unread else []),
                    *([grain_repair(grains)] if grains else []),
                    *([uncounted_unread.told(uncounted)] if uncounted else []),
                ]
                sent = [
                    *sent,
                    *(mapping_sent(u) for u in missing if u.kind == "mapping"),
                    *previous_notes(lost, late),
                    *untold_notes(untold),
                    *restricting_notes(unread),
                ]
                told_sent = True
                failed, failed_axis = (sql, "\n\n".join(said_back)), written.time_axis
                continue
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
            if previous is not None and written.edits_previous and not written.changed:
                sql = rerank_filtered_report(sql, previous, question)
            sql = insensitive_like(recursion_listed(sql, snapshot))
            repair_sql = sql
            raw_base = next(known[t.lower()] for t in sorted(tables) if t.lower() in known)
            # Keep syntax/name failures on the existing general SQL retry. An
            # ordering-only repair must not conceal a changed calculation.
            guard_sql(sql, source_columns(snapshot, snapshot.table(raw_base).source_id))
            if order_body is not None and calculation_hash(sql) != order_body:
                raise UnprovedOrder("calculation_changed")
            if axis_body is not None and calculation_hash(sql) != axis_body:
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
            # Compared and ordered unrounded, rounded as decimals, divided as fractions
            # (exact_numbers); after the checks of what the writer wrote, before the
            # window binds the SQL that runs.
            sql = exact_numbers(sql, snapshot, final_precision=final_precision)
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
            # A default filter the person may not read is added to what runs alone: neither its
            # writer nor its reader is shown it (query/withheld_defaults).
            runs = held_sql(snapshot, question, logical, sql)
            value_runs = held_sql(snapshot, question, logical, value_sql)
            # What it is right only while the data keeps is checked before it runs, and both
            # draw on what its looks left of the question's scan. An edit of an answer that
            # rested on something rests on it too, until its writer was told it is so no more.
            premises = [*written.rests_on]
            if previous is not None and written.edits_previous and not premise_told:
                premises += previous.rests_on
            explorer.learned, explorer.held = written.learned, explorer.check(premises)
            if why := unmet(explorer.held):
                premise_told = True
                raise PremiseUnmet(why)
            path_progress.doing("direct_run", read=explorer.read_count())
            queried = run_sql(base, runs, **explorer.options())
            scanned_bytes += queried.scanned_bytes
            if (window is None or window.kind == "authored") and unproved_cut(
                sql, len(queried.rows), authored_sql=repair_sql
            ):
                raise UnprovedOrder(order_problem or "unproved_result_size")
            # A name or label beside a column only where it shows an asked thing.
            found, values = shown(
                snapshot, value_sql, queried, labelled(written.outputs, queried.columns)
            )
            missed = unshown(
                written.outputs,
                found.columns,
                found.types,
                found.rows,
                joined=joined_in(repair_sql),
            )
            # The rows its sums leave out for want of one item (figures it summed apart
            # too), and the numbers it computes that no row has.
            lacking = empty_items.emptied(
                snapshot, value_runs, run_sql, queried.scanned_bytes, grouped=True
            )
            blank = blank_figures.of_sql(snapshot, value_sql, queried)
            unsent = [sent_back(missed)] if missed and not told_sent else []
            because = [*sent]
            for left, code in (
                (empty_items.sent_back(snapshot, lacking, sql=True), "answer.retried_items_empty"),
                (blank_figures.sent_back(blank, sql=True), "answer.retried_figure_blank"),
            ):
                if left:
                    unsent.append(left)
                    because.append(note(code))
            asked.sql, asked.back = (repair_sql, "\n\n".join(unsent)) if unsent else ("", "")
            asked.why, asked.blank = tuple(because), len(blank)
        except DataUnavailable as error:
            return PathAnswer(
                status="not_answerable",
                message=str(error),
                tokens=tokens,
                scanned_bytes=scanned_bytes,
            )
        except PremiseUnmet as error:
            last_error = str(error)
            failure_code = PREMISE_UNMET
        except PopulationUnverified as error:
            last_error = str(error)
            failure_code = UNVERIFIED
            semantic = True
        except Unfiltered as error:
            last_error = str(error)
            failure_code = DEFAULT_UNAPPLIED
        except Unreached as error:
            if error.however:
                return PathAnswer(
                    status="not_answerable",
                    message=note(error.args[0]).text,
                    failure_code=DEFAULT_UNAPPLIED,
                    tokens=tokens,
                    scanned_bytes=scanned_bytes,
                )
            last_error = to_writer(snapshot, logical)
            failure_code = DEFAULT_UNAPPLIED
        except TimeAxisUnproved:
            last_error = f"[{TIME_AXIS_UNPROVED}] {SQL_TIME_AXIS_REPAIR}"
            failure_code = TIME_AXIS_UNPROVED
            semantic = True
            if axis_body is None:
                axis_body = calculation_hash(repair_sql)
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
            failure_code = NOT_ALLOWED
        except QueryFailed as error:
            from core.query.retry_policy import SelectionMismatch, semantic_failure

            last_error = f"실행 실패: {error}"
            scanned_bytes += error.scanned_bytes
            semantic = semantic_failure(error)
            failure_code = (
                error.code
                if isinstance(error, SelectionMismatch)
                else SCAN_STOPPED
                if isinstance(error, ScanStopped)
                else RUN_FAILED
            )
            if lean is not None and failure_code == RUN_FAILED and not semantic:
                before = heard[-1] if heard else ""
                news = fresh(heard, str(error))
                if before and news and writings < WRITINGS_LEAN and lean.in_time():
                    # It fails another way than the SQL before it did: written once more.
                    writings = WRITINGS_LEAN
                    if not looks:
                        last_error += f"\n그 앞에 쓴 SQL은 이렇게 실패했습니다: {before}"
        else:
            pretty = sqlglot.parse_one(sql, dialect="trino").sql(dialect="trino", pretty=True)
            got = PathAnswer(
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
                    # The base its logs used where a definition in hand writes none.
                    *texts(base_notes(told, sql)),
                    # Its groups of no value and the code labels shown beside codes.
                    *texts(values),
                    *empty_items.said(snapshot, lacking),
                    *blank_figures.said(blank),
                    *(texts([note("answer.catalog_linked")]) if fitted.linked else []),
                    *(texts([note("answer.catalog_trimmed")]) if fitted.dropped else []),
                    *sent,
                ],
                outputs=written.outputs,
                unshown=unshown_said(missed),
                said=written.said,
                tokens=tokens,
                scanned_bytes=scanned_bytes,
                told=written.told_parts,
                result_window=window,
                explored=explorer.explored(),
                # It says nothing of rules as a fact (unkept_rules reads names in the SQL).
                read=answer_read(snapshot, sql, None, source_id=snapshot.table(base).source_id),
            )
            got._authored = authored
            got._ran = runs if runs != sql else ""
            return got
        failed = (repair_sql, last_error)
        failed_axis = written.time_axis
    return PathAnswer(
        status="not_answerable"
        if failure_code in {DEFAULT_UNAPPLIED, UNVERIFIED, ORDER_UNPROVED, TIME_AXIS_UNPROVED}
        else "failed",
        sql=failed[0] if failed else "",
        message=public_message()
        if failure_code == UNVERIFIED
        else PREMISE_UNMET_MESSAGE
        if failure_code == PREMISE_UNMET
        else ORDER_UNPROVED_MESSAGE
        if failure_code in {ORDER_UNPROVED, TIME_AXIS_UNPROVED}
        else last_error,
        tokens=tokens,
        failure_code=failure_code,
        scanned_bytes=scanned_bytes,
    )
