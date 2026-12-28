"""Interpret each table with an LLM, then check the answer against the evidence.

The model sees one table (catalog, profile, measured relationships, the tables it
joins) and answers through a tool whose schema is `TableInterpretation`. It
proposes meaning; the code decides what stands:

- every column it names must exist in the table;
- sum and avg need a numeric target; a time column must be temporal;
- a filter literal on a fully profiled column must be a value actually observed, and so
  must a value it reads as an operation's outcome; a value it reads the source's meaning
  of must be one the source description assigns;
- anything it cannot support stays `unknown` rather than taking a default;
- a metric whose meaning is wrong though its SQL runs (a rate mixing the operations it
  read, a condition dropped, a use its descriptions forbid, quoted from them:
  metric_validity) is a problem too.

Problems are reported as issues on the result, never silently repaired.
"""

import json
import logging
import re
from collections.abc import Callable, Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from core.analysis.held_names import named_things
from core.analysis.json_text import JSON_RARE_VALUES, JSON_SAMPLE_ROWS, JSON_VALUES_PER_COLUMN
from core.analysis.keys_held import HeldKeys
from core.analysis.link_relationships import Relationship
from core.analysis.metric_validity import counted_apart, mixed_operations, quoted
from core.analysis.own_rows import as_told
from core.analysis.profile import MAX_VALUE_LENGTH, ColumnProfile, TableProfile, no_value_marker
from core.analysis.unseen import unseen_values
from core.bedrock import LONG_OUTPUT_TOKENS
from core.languages import LANGUAGE_NAMES
from core.prompts import text
from core.sources.catalog import Table, labels_shown
from core.sources.value_definitions import definitions
from core.sources.value_semantics import Meaning
from core.untrusted import BLOCK

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "bedrock_invoke": ("api", "worker"),
}


log = logging.getLogger(__name__)

TableRole = Literal["event", "snapshot", "dimension", "dictionary", "other"]
ColumnRole = Literal["identifier", "code", "dimension", "measure", "time", "attribute", "other"]
# What a time column's moment is: when the thing the row records happened (an order, a
# signup, a creation), the last time the row's entity was active (overwritten as it is
# seen again), or when the row itself was written, changed or loaded (no business date).
TimeSense = Literal["occurred", "last_activity", "record_keeping"]
Aggregation = Literal[
    "sum", "count", "count_distinct", "avg", "min", "max", "median", "p90", "p95", "p99"
]
FilterOp = Literal[
    "=",
    "!=",
    "in",
    "not in",
    ">",
    ">=",
    "<",
    "<=",
    "between",
    "like",
    "not like",
    "is null",
    "is not null",
]


class Outcomes(BaseModel):
    """One operation's outcome values on a column: which values mark its success and which
    its failure, as the model read the values and their labels."""

    operation: str = Field(
        default="",
        description="결과가 나오는 동작의 짧은 한국어 이름. 동작이 하나뿐이면 비워도 된다",
    )
    success: list[str] = Field(default=[], description="그 동작의 성공을 나타내는 값")
    failure: list[str] = Field(
        default=[], description="그 동작의 실패를 나타내는 값(실패 사유별 값도 여기에)"
    )


class EmptyMeaning(BaseModel):
    """What the rows where a column is empty are, as the evidence says: their name, and the
    name of their count."""

    rows: str = Field(
        description="그 컬럼이 비어 있는 행들을 부르는 짧은 한국어 이름(예: 취소된 항공편)"
    )
    count_label: str = Field(description="그 행 수를 부르는 한국어 지표 이름(예: 취소된 항공편 수)")


class SourceValue(BaseModel):
    """A value the column's source description assigns a meaning, and the kind of that
    meaning as the model read the assignment."""

    value: str = Field(description="출처 설명이 뜻을 적어 둔 값, 적힌 그대로")
    meaning: Meaning = Field(
        description="valid_code=정상 코드(행이 가진 값), missing=값 없음·결측, "
        "not_collected=수집하지 않음, not_applicable=해당 없음, unknown=판단할 수 없음"
    )


class ColumnMeaning(BaseModel):
    column: str
    label: str = Field(description="짧은 한국어 이름")
    description: str = Field(description="한국어 설명. 근거가 없는 추측은 쓰지 않는다")
    role: ColumnRole
    name_of: str | None = Field(
        default=None,
        description="이 컬럼의 값이 개체 하나를 부르는 이름(이름·제목)일 때만: 그 같은 개체를 "
        "가리키는 이 테이블의 식별자 컬럼. 행이 가리키는 다른 대상(행의 담당자, 행이 속한 "
        "조직·장소 등)의 이름은 이 행의 개체 이름이 아니므로 null",
    )
    synonyms: list[str] = Field(default=[], description="사용자가 이 컬럼을 부를 만한 다른 말")
    unit: str | None = Field(
        default=None, description="값의 단위. 출처 설명이나 값이 말해 줄 때만, 모르면 null"
    )
    excludes_rows_when: str | None = Field(
        default=None,
        description="이 컬럼의 뜻이 '공식 집계에서 뺄 행을 표시한다'일 때만, 빼야 하는 행이 "
        "갖는 값(프로필에 보인 값 그대로). 행을 나누는 일반 구분값은 해당하지 않는다",
    )
    exclusion_scope: Literal["entity", "row"] | None = Field(
        default=None,
        description="excludes_rows_when을 줄 때만: 그 표시가 무엇에 대한 것인지. "
        "entity=행이 가리키는 대상(계정·개체)에 붙은 표시라 그 대상을 가리키는 다른 테이블의 "
        "행도 뺀다, row=이 행 자체의 상태라 이 행만 뺀다",
    )
    exclusion_scope_reason: str | None = Field(
        default=None, description="exclusion_scope를 그렇게 본 근거, 한국어 한 문장"
    )
    outcomes: list[Outcomes] = Field(
        default=[],
        description="이 컬럼의 값 중 어떤 동작의 성공이나 실패를 나타내는 값이 있을 때만: 동작마다 "
        "그 성공 값과 실패 값(프로필이나 value_labels에 보인 값 그대로). 대기·취소처럼 둘 다 "
        "아닌 값은 넣지 않는다. 한 컬럼이 여러 동작의 결과를 담으면 동작마다 따로 적는다",
    )
    empty_means: EmptyMeaning | None = Field(
        default=None,
        description="이 컬럼이 비어 있는(NULL) 행이 무엇인지 출처 설명이나 값이 분명히 말할 때만"
        "(예: dep_time이 없으면 취소된 항공편). 추측이거나 확인되지 않았으면 null",
    )
    source_values: list[SourceValue] = Field(
        default=[],
        description="출처 설명(source_description)이 '값: 뜻'처럼 값마다 뜻을 적어 둔 경우만: "
        "그 값마다 뜻의 종류. 설명에 적힌 값만 쓴다",
    )
    coordinate: Literal["latitude", "longitude"] | None = Field(
        default=None,
        description="이 컬럼이 행의 위치를 도(degree) 단위 위도나 경도로 담을 때만. 아니면 null",
    )
    time_sense: TimeSense | None = Field(
        default=None,
        description="role이 time인 컬럼만: 그 시각이 무엇인지. occurred=행이 기록하는 일이 "
        "일어난 때(주문·결제·가입·생성), last_activity=행의 대상이 마지막으로 활동·접속·통신한 "
        "때(다시 활동하면 덮어씀), record_keeping=행을 적재·수정·동기화한 관리 시각(업무 날짜가 "
        "아님). 근거가 없으면 null",
    )


class Filter(BaseModel):
    column: str
    op: FilterOp
    value: str | list[str]


# One condition however it is spelled: an equality is a list of one value.
_AS_LIST = {"=": "in", "!=": "not in"}


def condition_key(condition: Filter) -> tuple[str, str, tuple[str, ...]]:
    """A condition as compared with another: `= 'on'` and `in ['on']` alike, a list's values
    as a set (name_collisions, family_metrics), unary conditions without an operand.
    Values as written, never normalised:
    on a text column "4.0" is not "4", nor "On" "on", and a float's formatting would make
    1000001 1000002 (core.literals)."""
    if condition.op in {"is null", "is not null"}:
        return (condition.column, condition.op, ())
    values = condition.value if isinstance(condition.value, list) else [condition.value]
    op = _AS_LIST.get(condition.op, condition.op)
    listed = op in {"in", "not in"}
    said = [str(v) for v in values]
    return (condition.column, op, tuple(sorted(set(said)) if listed else said))


class Metric(BaseModel):
    name: str = Field(description="영문 snake_case 식별자")
    label: str = Field(description="한국어 이름")
    description: str
    synonyms: list[str] = []
    aggregation: Aggregation
    target_column: str | None = Field(
        default=None, description="count(*)면 null. 그 외에는 집계 대상 컬럼"
    )
    filters: list[Filter] = Field(
        default=[],
        description="이 지표에 항상 적용해야 하는 조건. 근거가 없으면 비워 두고 unknowns에 적는다",
    )
    time_column: str | None = Field(
        default=None,
        description="기간 조건을 걸 업무 시간 컬럼. "
        "관리·수정·적재 시각은 기본값으로 쓰지 않고, 모르면 null",
    )
    divide_by: str | None = Field(
        default=None,
        description="비율 지표일 때 분모가 되는 이 테이블의 다른 지표 name. "
        "대상 하나당 값은 합계 지표를 대상 수(count_distinct) 지표로 나눈다",
    )
    denominator_scope: Literal["all_rows"] | None = Field(
        default=None,
        description="행을 세는 지표일 때만: 출처 설명이 값이 비어 있는 행까지 모든 행을 센다고 "
        "말하면 all_rows(비율의 분모가 될 때 그 행도 센다). 말하지 않으면 null. '전체 기간'처럼 "
        "기간을 말한 것은 아니다",
    )
    unknowns: list[str] = Field(
        default=[], description="확정하지 못한 점(포함 범위, 적용해야 할지 모르는 조건 등)"
    )
    unexpressed_conditions: list[str] = Field(
        default=[],
        description="이 지표의 뜻에 필요한데 filters로 쓸 수 없는 조건(컬럼끼리의 비교, 날짜 "
        "차이 등). 조건을 빼서 계산할 수 있게 만들지 말고 여기에 적는다: 그런 지표는 "
        "유효한 지표로 게시되지 않는다",
    )
    forbidden_by: str | None = Field(
        default=None,
        description="이 지표가 읽는 컬럼의 설명(출처 설명이나 이 답의 description)이나 이 "
        "지표의 unknowns가 이 지표의 용도를 금지하면, 그 금지 문장을 그대로 인용한다. 그런 "
        "지표는 유효한 지표로 게시되지 않는다. 금지가 없거나 이 지표의 용도가 아니면 null",
    )


class Concept(BaseModel):
    name: str = Field(description="영문 snake_case, 개념의 일반 명사 단수형")
    label: str = Field(description="한국어 이름")
    identifier_columns: list[str] = Field(
        description="이 테이블에서 이 개념의 한 개체를 가리키는 컬럼"
    )
    synonyms: list[str] = []


class TableInterpretation(BaseModel):
    label: str = Field(default="", description="짧은 한국어 이름")
    description: str = Field(description="이 테이블이 담는 것, 한국어 1~3문장")
    role: TableRole = Field(
        description="event=사건마다 한 행, snapshot=기준일마다 상태, dimension=참조 대상, "
        "dictionary=코드와 이름 사전"
    )
    grain: str = Field(description="한 행이 무엇인지, 한국어 한 구절")
    grain_columns: list[str] = Field(description="한 행을 식별하는 컬럼 조합")
    concepts: list[Concept]
    columns: list[ColumnMeaning]
    metrics: list[Metric] = Field(
        default=[], description="이 테이블로 계산할 수 있는 대표 지표. 3~12개. 억지로 만들지 않는다"
    )


class Issue(BaseModel):
    where: str
    problem: str


class InterpretationResult(BaseModel):
    database: str
    table: str
    status: Literal["interpreted", "failed"]
    interpretation: TableInterpretation | None = None
    issues: list[Issue] = []
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    error: str = ""


def system() -> str:
    return text("analysis/interpret/system")


# The base language a project's knowledge is written in, as the prompt and the tool's
# schema name it (core.knowledge.model.LANGUAGE_NAMES). Korean's prompt is the file's own.
_NAMED = LANGUAGE_NAMES


def system_for(language: str) -> str:
    """The rules for an analysis writing its words in `language`."""
    english, _ = _NAMED[language]
    return (
        system()
        .replace("descriptions in Korean.", f"descriptions in {english}.")
        .replace("2-5 Korean\n  synonyms", f"2-5 {english}\n  synonyms")
    )


# Each path is kept whole and fits one listed value. The cap bounds all JSON columns
# together, so a table with many long or deeply nested objects still fits the prompt.
_TABLE_PATH_LIMIT = 60


def _value_summary(
    profile: ColumnProfile, limit: int, remaining_paths: int = _TABLE_PATH_LIMIT
) -> dict[str, Any]:
    values = [v.value for v in profile.values[:limit]]
    summary: dict[str, Any] = {
        "non_null": profile.non_null,
        "distinct": profile.distinct,
        "all_values_seen": profile.values_complete,
        "frequent_values": values,
    }
    if profile.rare:
        # Values the whole partition holds that its sample missed (a flag's rare value).
        summary["rare_values"] = [v.value for v in profile.rare[:limit]]
    marker = no_value_marker(profile)
    if marker and profile.non_null:
        summary["unusual_value"] = {
            "value": marker.value,
            "count": marker.count,
            "share": round(marker.count / profile.non_null, 3),
            "meaning_status": "unresolved",
        }
    if profile.json_fields:
        # The scalar profile counts only short values. A count of zero is common for
        # nonempty JSON objects; their independent sample read measured these paths.
        fields: list[dict[str, str | int]] = []
        for field in profile.json_fields:
            if len(fields) >= min(limit, remaining_paths):
                break
            path = field.name
            if len(path) <= MAX_VALUE_LENGTH:
                fields.append({"path": path, "kind": field.kind, "objects_seen": field.seen})
        omitted = len(profile.json_fields) - len(fields)
        return {
            "values_up_to_characters": MAX_VALUE_LENGTH,
            "short_values": summary,
            "json_sample": {
                "row_limit": JSON_SAMPLE_ROWS,
                "full_values_limit": JSON_VALUES_PER_COLUMN + JSON_RARE_VALUES,
                "field_counts_within": "full values examined for paths",
                **(profile.json_sample.model_dump() if profile.json_sample else {}),
            },
            "observed_json_fields": fields,
            **({"omitted_json_fields": omitted} if omitted else {}),
        }
    return summary


def evidence(
    table: Table,
    profile: TableProfile,
    relationships: list[Relationship],
    neighbours: dict[str, Table],
    held: Sequence[HeldKeys] = (),
) -> dict[str, Any]:
    """What the model is allowed to know about the table, as compact JSON. `held`: its columns
    read to be named for the things of another table whose keys they hold (held_names), and those
    for other rows of its own (own_rows), each with how to say so."""
    profiles = {c.name: c for c in profile.columns}
    columns = []
    remaining_paths = _TABLE_PATH_LIMIT
    for column in [*table.columns, *table.partition_keys]:
        item: dict[str, Any] = {"name": column.name, "type": column.type}
        if column.description:
            item["source_description"] = column.description
        if column.value_labels:
            # What each value means, as the source's code table says: the values a
            # metric may filter on, whether or not the sample holds them.
            item["value_labels"] = labels_shown(column.value_labels)
        if column in table.partition_keys:
            item["partition_key"] = True
        if column.name in profiles:
            item["profile"] = summary = _value_summary(profiles[column.name], 12, remaining_paths)
            remaining_paths -= len(summary.get("observed_json_fields", []))
        elif column.name in profile.unreadable_columns:
            item["profile"] = "unreadable"
        columns.append(item)
    table_id = f"{table.database}.{table.name}"
    joins = []
    for rel in relationships:
        if rel.status != "join" or table_id not in (rel.child_table, rel.parent_table):
            continue
        joins.append(
            {
                "from": rel.child_table,
                "to": rel.parent_table,
                "on": [f"{p.child} = {p.parent}" for p in rel.pairs],
                "parent_conditions": [f"{c.column} = {c.value}" for c in rel.parent_conditions],
                "cardinality": rel.cardinality,
                "child_rows_matched": round(rel.measurement.child_containment, 3)
                if rel.measurement
                else None,
            }
        )
    related = {
        name: {
            "description": other.description,
            "columns": [
                {"name": c.name, "description": c.description}
                for c in [*other.columns, *other.partition_keys]
            ][:60],
        }
        for name, other in neighbours.items()
    }
    return {
        "table": table_id,
        "source_description": table.description,
        "partition": profile.partition.model_dump() if profile.partition else None,
        "rows_in_partition": profile.partition_rows,
        "columns": columns,
        "measured_joins": joins,
        "related_tables": related,
        **(
            {
                "keys_held": {
                    "how_to_read": text("analysis/interpret/keys-held"),
                    "columns": [h.model_dump() for h in others],
                }
            }
            if (others := [h for h in held if not h.alike])
            else {}
        ),
        **(
            {
                "own_rows": {
                    "how_to_read": text("analysis/interpret/own-rows"),
                    "columns": [{"column": h.column} | as_told(h) for h in own],
                }
            }
            if (own := [h for h in held if h.alike])
            else {}
        ),
    }


def tool_spec(language: str = "ko") -> dict[str, Any]:
    schema = TableInterpretation.model_json_schema()
    if language != "ko":
        # Each field's language, said in the schema's own words (한국어 -> 영어, 일본어).
        said = json.dumps(schema, ensure_ascii=False).replace("한국어", _NAMED[language][1])
        schema = json.loads(said)
    # A top-level title invites the model to nest its answer under that name.
    schema.pop("title", None)
    # The table's name is asked for, always: its default is for interpretations stored
    # before it was (read as unnamed), not an answer the model may leave out.
    schema["required"] = [*schema.get("required", []), "label"]
    return {
        "toolSpec": {
            "name": "record_table",
            "description": "Record the interpretation of the table. The input is the "
            "interpretation itself, with description, role, grain, columns and metrics "
            "at the top level.",
            "inputSchema": {"json": schema},
        }
    }


_NUMERIC = re.compile(r"^(tinyint|smallint|int|integer|bigint|float|real|double|decimal)")
_TEMPORAL_TYPE = re.compile(r"^(date|timestamp)")
_TEMPORAL_VALUE = re.compile(r"^\d{4}-?\d{2}-?\d{2}")
# The problem a metric whose time column holds no time shows (check), and a re-check on
# a later analysis's profile gives again or takes away (knowledge/verify.verify_changed).
TIME_COLUMN_PROBLEM = "시간 컬럼이 아님: "


def holds_time(column_type: str, observed: ColumnProfile | None) -> bool:
    """A time column: of a date or timestamp type, or whose profiled values are dates
    (a string partition key, a timestamp written as text)."""
    return bool(
        _TEMPORAL_TYPE.match(column_type.lower())
        or (
            observed is not None
            and observed.values
            and all(_TEMPORAL_VALUE.match(v.value) for v in observed.values[:20])
        )
    )


def profiled_values(profiles: dict[str, ColumnProfile], column: str) -> set[str] | None:
    """A column's values as profiled, when every one is listed (unseen.unseen_values)."""
    seen = profiles.get(column)
    if seen is None or not seen.values_complete:
        return None
    return {v.value for v in seen.listed()}


def listed_values(table: Table, profiles: dict[str, ColumnProfile], column: str) -> set[str] | None:
    """A column's values when every one is known: as profiled, with the values its source
    code table defines (value_labels), which a sample of the newest partition may miss."""
    seen = profiled_values(profiles, column)
    if seen is None:
        return None
    declared = next(
        (c.value_labels for c in [*table.columns, *table.partition_keys] if c.name == column),
        {},
    )
    return seen | set(declared)


def check(result: TableInterpretation, table: Table, profile: TableProfile) -> list[Issue]:
    columns = {c.name: c for c in [*table.columns, *table.partition_keys]}
    profiles = {c.name: c for c in profile.columns}
    issues: list[Issue] = []

    def known(where: str, name: str | None) -> bool:
        if name is not None and name not in columns:
            issues.append(Issue(where=where, problem=f"없는 컬럼 {name!r}"))
            return False
        return True

    for name in result.grain_columns:
        known("grain_columns", name)
    for concept in result.concepts:
        for name in concept.identifier_columns:
            known(f"concept {concept.name}", name)
    for meaning in result.columns:
        known("columns", meaning.column)
        issues += _outcome_problems(meaning, table, profiles)
        if meaning.column in columns:
            described = columns[meaning.column].description or ""
            issues += [
                Issue(
                    where=f"column {meaning.column}",
                    problem=f"출처 설명이 뜻을 적지 않은 값 {s.value!r}",
                )
                for s in meaning.source_values
                if not definitions(described, s.value)
            ]
        known(f"column {meaning.column}", meaning.name_of)
        if meaning.exclusion_scope is not None and meaning.excludes_rows_when is None:
            issues.append(
                Issue(where=f"column {meaning.column}", problem="제외 값 없이 제외 범위만 있음")
            )
    senses = {m.column: m.time_sense for m in result.columns}
    for metric in result.metrics:
        where = f"metric {metric.name}"
        if known(where, metric.target_column) and metric.target_column:
            if metric.aggregation in {"sum", "avg"} and not _NUMERIC.match(
                columns[metric.target_column].type.lower()
            ):
                issues.append(Issue(where=where, problem=f"{metric.aggregation}은 숫자 컬럼에만"))
        elif metric.target_column is None and metric.aggregation != "count":
            issues.append(Issue(where=where, problem="대상 컬럼 없이 count 외 집계"))
        names = {m.name for m in result.metrics}
        if metric.divide_by is not None and (
            metric.divide_by not in names or metric.divide_by == metric.name
        ):
            issues.append(Issue(where=where, problem=f"분모 지표가 없음: {metric.divide_by}"))
        if known(where, metric.time_column) and metric.time_column:
            column = columns[metric.time_column]
            if not holds_time(column.type, profiles.get(metric.time_column)):
                issues.append(
                    Issue(where=where, problem=f"{TIME_COLUMN_PROBLEM}{metric.time_column}")
                )
            elif senses.get(metric.time_column) == "record_keeping" and not (
                metric.target_column == metric.time_column and metric.aggregation in {"min", "max"}
            ):
                issues.append(
                    Issue(
                        where=where,
                        problem="Audit timestamp is not an implicit business date: "
                        + metric.time_column,
                    )
                )
        named = [c for c in metric.filters if known(where, c.column)]
        issues += [
            Issue(where=where, problem=problem)
            for problem in unseen_values(
                named, lambda column: listed_values(table, profiles, column)
            )
        ]
        issues += [
            Issue(where=where, problem=p)
            for p in _meaning_problems(metric, result, table, profiles)
        ]
    return issues


def _outcome_problems(
    meaning: ColumnMeaning, table: Table, profiles: dict[str, ColumnProfile]
) -> list[Issue]:
    """An outcome value the column does not hold (when its values are all known), or one
    said of two operations or as both a success and a failure."""
    where = f"column {meaning.column}"
    said = [v for o in meaning.outcomes for v in (*o.success, *o.failure)]
    issues = [
        Issue(where=where, problem=f"결과 값이 둘 이상에 적힘: {v}")
        for v in sorted({v for v in said if said.count(v) > 1})
    ]
    listed = listed_values(table, profiles, meaning.column)
    if listed is not None:
        issues += [
            Issue(where=where, problem=f"{meaning.column}에 없는 결과 값 {v!r}")
            for v in dict.fromkeys(said)
            if v not in listed
        ]
    return issues


# Problems of a metric whose meaning is wrong though its SQL would run (metric_validity).
MIXED_OPERATIONS = "서로 다른 동작의 결과를 한 지표에 섞음"
UNEXPRESSED_CONDITION = "표현하지 못한 조건이 빠짐"
FORBIDDEN_USE = "설명이 금지한 용도에 씀"
FORBIDDEN_USE_UNQUOTED = "금지 문장이 설명에 없음"
COUNTED_APART = "분자와 분모가 다른 대상을 셈"


def _meaning_problems(
    metric: Metric,
    result: TableInterpretation,
    table: Table,
    profiles: dict[str, ColumnProfile],
) -> list[str]:
    problems = []
    over = next((m for m in result.metrics if m.name == metric.divide_by), None)
    sides = [metric, *([over] if over is not None and over is not metric else [])]
    by_name = {c.name: c for c in [*table.columns, *table.partition_keys]}
    read = {c.column: c.outcomes for c in result.columns}
    for name in sorted({f.column for m in sides for f in m.filters} & set(by_name)):
        found = read.get(name, [])
        filtered = [
            str(v)
            for m in sides
            for f in m.filters
            if f.column == name and f.op in {"=", "in"}
            for v in (f.value if isinstance(f.value, list) else [f.value])
        ]
        if mixed := mixed_operations(filtered, found):
            problems.append(f"{MIXED_OPERATIONS}: {name} ({', '.join(mixed)})")
    if over is not None and over is not metric:
        entity = [set(c.identifier_columns) for c in result.concepts]
        apart = counted_apart(
            (metric.aggregation, metric.target_column),
            (over.aggregation, over.target_column),
            result.grain_columns,
            lambda a, b: any({a, b} <= ids for ids in entity),
            metric.filters,
            over.filters,
        )
        if apart:
            problems.append(f"{COUNTED_APART}: {apart[0]} / {apart[1]}")
    if metric.unexpressed_conditions:
        problems.append(f"{UNEXPRESSED_CONDITION}: {metric.unexpressed_conditions[0]}"[:300])
    read = {metric.target_column, metric.time_column, *(f.column for f in metric.filters)}
    described = {m.column: m.description for m in result.columns}
    texts = [
        *(
            t
            for c in sorted(n for n in read if n)
            for t in (by_name[c].description if c in by_name else "", described.get(c, ""))
        ),
        *metric.unknowns,
    ]
    if metric.forbidden_by is not None:
        # The model's quote of the warning, held to the texts it says it is from: a quote
        # none of them holds is a problem too, never a warning taken on its word alone.
        said = quoted(metric.forbidden_by, texts)
        problems.append(
            f"{FORBIDDEN_USE}: {said}"[:300]
            if said is not None
            else f"{FORBIDDEN_USE_UNQUOTED}: {metric.forbidden_by}"[:300]
        )
    return problems


Invoke = Callable[[dict[str, Any]], dict[str, Any]]


def bedrock_invoke(client: Any, model_id: str, language: str = "ko") -> Invoke:
    """The model asked to interpret a table, its words written in `language` (the project's
    base language)."""

    def invoke(payload: dict[str, Any]) -> dict[str, Any]:
        return client.converse(
            modelId=model_id,
            system=[{"text": system_for(language)}, BLOCK],
            messages=[
                {"role": "user", "content": [{"text": json.dumps(payload, ensure_ascii=False)}]}
            ],
            toolConfig={
                "tools": [tool_spec(language)],
                "toolChoice": {"tool": {"name": "record_table"}},
            },
            inferenceConfig={"maxTokens": LONG_OUTPUT_TOKENS},
        )

    return invoke


def interpret(
    table: Table,
    profile: TableProfile,
    relationships: list[Relationship],
    neighbours: dict[str, Table],
    invoke: Invoke,
    model_id: str,
    held: Sequence[HeldKeys] = (),
) -> InterpretationResult:
    """One model call; a failed or malformed answer is asked for once more, with why."""
    prompt = evidence(table, profile, relationships, neighbours, held)
    first = _attempt(table, profile, prompt, invoke, model_id)
    if first.status == "interpreted":
        return first
    again = prompt | {"previous_answer_was_not_used": first.error[:500]}
    second = _attempt(table, profile, again, invoke, model_id)
    return second.model_copy(
        update={
            "input_tokens": first.input_tokens + second.input_tokens,
            "output_tokens": first.output_tokens + second.output_tokens,
            "issues": [
                Issue(where="answer", problem=f"retried after: {first.error}"[:300]),
                *second.issues,
            ],
        }
    )


def interpret_table(
    table: Table,
    profile: TableProfile,
    relationships: list[Relationship],
    neighbours: dict[str, Table],
    client: Any,
    model_id: str,
    *,
    language: str = "ko",
    held: Sequence[HeldKeys] = (),
) -> InterpretationResult:
    """A table as the product interprets it, its words written in `language`: of the columns
    `held` that hold another table's keys, those named for its things are read first
    (held_names.named_things) and said to be so; the rest are not spoken of."""
    named = named_things(table, profile, held, client, model_id)
    invoke = bedrock_invoke(client, model_id, language)
    made = interpret(table, profile, relationships, neighbours, invoke, model_id, named.held)
    return made.model_copy(
        update={
            "input_tokens": made.input_tokens + named.tokens.get("input", 0),
            "output_tokens": made.output_tokens + named.tokens.get("output", 0),
        }
    )


def _attempt(
    table: Table, profile: TableProfile, prompt: Any, invoke: Invoke, model_id: str
) -> InterpretationResult:
    result = InterpretationResult(
        database=table.database, table=table.name, status="failed", model=model_id
    )
    try:
        response = invoke(prompt)
    except Exception as error:
        log.exception("_attempt failed")
        return result.model_copy(update={"error": f"model call failed: {error}"[:1000]})
    usage = response.get("usage", {})
    result.input_tokens = usage.get("inputTokens", 0)
    result.output_tokens = usage.get("outputTokens", 0)
    if response.get("stopReason") == "max_tokens":
        return result.model_copy(update={"error": "model output was cut off (max tokens)"})
    blocks = response["output"]["message"]["content"]
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    if tool is None:
        return result.model_copy(update={"error": "model did not answer with the tool"})
    answer = tool["input"]
    notes: list[Issue] = []
    if isinstance(answer, dict) and len(answer) == 1:
        [(wrapper, inner)] = answer.items()
        if isinstance(inner, dict) and "columns" in inner:
            answer = inner
            notes.append(Issue(where="answer", problem=f"answer was nested under {wrapper!r}"))
    try:
        interpretation = TableInterpretation.model_validate(answer)
    except ValidationError as error:
        return result.model_copy(update={"error": f"invalid answer: {error}"[:1000]})
    return result.model_copy(
        update={
            "status": "interpreted",
            "interpretation": interpretation,
            "issues": notes + check(interpretation, table, profile),
        }
    )
