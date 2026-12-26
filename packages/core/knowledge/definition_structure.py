"""A document's definition of a figure as a structure of the catalog, compared with a
metric's (knowledge/document_definitions.py).

Words do not tell two definitions apart: "우선 공급사 표시가 된 공급사" is the metric's
`preferred_vendor_status = true` in other words, and "활성 공급사" adds a condition the
metric does not have. So the document's definition is read once onto the catalog of the
metric's subject (its table and the tables joined to it), by the model, as a structure
in a strict schema: the table whose rows it counts or adds up, the function and column,
the conditions (column, op, value as the catalog holds it), and the rows of another table
it requires within a period. Then it is compared with each metric it may mean, by
structure alone:

- equivalent: one table, function, column and conditions. Nothing to decide.
- different: a condition added or changed, a related row required, another function.
  A confirmed conflict: decided by a person, asked back meanwhile.
- measure: one function and conditions over another column or table (a header's
  subtotal, its lines' totals summed). Both are counted on the data over the same rows
  (measurement); equal, equivalent with that said; else different, by how much.
- pending: the definition does not map whole onto the catalog (a part of it the catalog
  holds no column for). Never decided from words: kept apart, said beside an answer,
  never asked.
- unrelated: of another table, not joined to the metric's: another subject the word
  names too (a marketplace's sellers, the suppliers). No conflict.
"""

import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator
from pydantic.json_schema import SkipJsonSchema

from core.analysis.interpret import Aggregation, Filter, FilterOp
from core.bedrock import SHORT_ANSWER_TOKENS
from core.knowledge.identifiers import physical_ids
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import (
    MODEL,
    ColumnKnowledge,
    Concept,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from core.knowledge.written_formula import Side, arithmetic_of, numbers_of, side_of
from core.literals import exact_literal
from core.prompts import text
from core.query.context import converse_within
from core.sources.catalog import labels_shown
from core.untrusted import BLOCK

# The tables a definition is read against at most: its metrics' and those joined to them.
MOST_TABLES = 12
# Values of a column shown to the model at most (the catalog's own, to write as they are).
MOST_VALUES = 20
# How close two measured figures are to be one (a sum's float error, a cent).
TOLERANCE = 0.005

Outcome = Literal["equivalent", "different", "measure", "pending", "unrelated"]


def system(named: bool = False) -> str:
    """The instructions of a reading: a document's definition, or (`named`) a person's sentence
    defining a concept, read by its own prompt (knowledge/concept-definition)."""
    return text(
        "knowledge/concept-definition/system" if named else "knowledge/definition-structure/system"
    )


class DefinedCondition(BaseModel):
    table: str = Field(description="database.table of the catalog")
    column: str
    op: FilterOp
    value: str | list[str] = Field(description="as the catalog writes it")


class ColumnComparison(BaseModel):
    """A condition of one column against another of the same row, scaled: `column` `op`
    `factor` * `other` (불합격 수량 > 0.05 * 발주 수량)."""

    table: str = Field(description="database.table of both columns")
    column: str
    op: Literal[">", ">=", "<", "<=", "=", "!="]
    factor: float = Field(default=1.0, description="what `other` is multiplied by (5% = 0.05)")
    other: str = Field(description="the other column of the same row")


class CodeLabel(BaseModel):
    """What one code of a column means, as the definition says it (1=승인 대기)."""

    table: str = Field(description="database.table")
    column: str
    value: str = Field(description="the code as the catalog writes it")
    label: str = Field(description="what the document says it means, its words")
    # The other names the document calls it by (강남점: 1호점, 본점): read beside the label
    # by a question's model, never shown as it. Set from the document's entity, not asked
    # of the model (no part of the structuring tool's schema).
    aliases: SkipJsonSchema[list[str]] = Field(default=[], exclude_if=lambda v: not v)


class RelatedRows(BaseModel):
    table: str = Field(description="database.table whose rows must exist (or not: absent)")
    conditions: list[DefinedCondition] = []
    within_days: int | None = Field(
        default=None, description="the period those rows fall in, in days; null: any time"
    )
    time_column: str | None = Field(default=None, description="its column the period is on")
    absent: bool = Field(
        default=False,
        description='true: no such rows may exist for it ("no order in the last 90 days")',
    )


class ReadThrough(BaseModel):
    """Which column a rule says an attribute of some rows is read from ("대여의 지점은 처리한
    직원의 소속 매장"): the rows, and the column of another table (or theirs) it is."""

    rows: str = Field(description="database.table whose rows the rule says it of (the rentals)")
    table: str = Field(description="database.table holding the value it is read from")
    column: str = Field(description="that table's column (the handling staff's store)")
    name: str = Field(
        description="the attribute of those rows in the document's words ('대여의 지점')"
    )


# What a part of a definition is that its structure does not say (LeftOut).
LeftKind = Literal[
    "condition",
    "other_class",
    "computation",
    "absent_value",
    "counted_period",
    "each_of",
    "usual",
    "remark",
]


class LeftOut(BaseModel):
    """A part of a document's definition its structure does not say, and what it is: a
    condition no column says keeps the definition from being read whole; the reason the rows
    matter does not (settled)."""

    words: str = Field(description="the part, copied exactly from the definition")
    what: LeftKind
    of: str = Field(
        default="",
        description=(
            "of counted_period, the column whose number it is; of each_of, the column telling "
            "them apart"
        ),
    )


class StructuredDefinition(BaseModel):
    mapped: bool = Field(description="true only when every part maps onto the catalog")
    unmapped: list[str] = Field(default=[], description="the parts with no column to say them")
    table: str | None = Field(default=None, description="database.table counted or added up")
    aggregation: Aggregation | None = None
    column: str | None = Field(default=None, description="null: rows counted")
    conditions: list[DefinedCondition] = []
    # Whether its rows meet every condition, or one of them is enough: a structure is read
    # as every one of them, so one of the other kind is not whole (settled).
    joined: SkipJsonSchema[Literal["all", "any"]] = Field(
        default="all", exclude_if=lambda v: v == "all"
    )
    # Conditions of a column against another of the same row (a share of it).
    comparisons: list[ColumnComparison] = []
    related_rows: list[RelatedRows] = []
    # What a column's codes mean, where the definition lists them.
    code_labels: list[CodeLabel] = []
    # Of a rule read with no word: the class or assignee it puts its rows in.
    assigns: str = Field(
        default="",
        description="of a rule with no word: the class or assignee it assigns, its words",
    )
    # Of a rule with no word saying which column an attribute of some rows is read from.
    # Additive: empty, a structure is keyed and stored as it was.
    reads: list[ReadThrough] = Field(
        default_factory=list,
        exclude_if=lambda value: not value,
        description=(
            "of a rule with no word saying through which relation an attribute of some "
            "rows is read: for each table whose rows it names, the column it is read from"
        ),
    )
    # The parts of the definition it does not say, each with what it is: of a whole one, those
    # that tell none of its rows apart, for who reads it to know (described). Additive.
    left_out: SkipJsonSchema[list[LeftOut]] = Field(default=[], exclude_if=lambda v: not v)


class RecordedDefinition(StructuredDefinition):
    """A document's definition as the model records it: what the structure says, and each
    part it does not with what that part is. Whether it is whole is no answer of the
    model's: asked for one yes or no, it said no of a definition whose every condition it had
    written, for the reason beside them, and yes or no of one text by turns (2026-12-24:
    29 of 30 readings right, 16 of them kept)."""

    mapped: SkipJsonSchema[bool] = False
    unmapped: SkipJsonSchema[list[str]] = []
    joined: Literal["all", "any"] = Field(
        default="all", description="any: one of the conditions is enough ('A or B')"
    )
    left_out: list[LeftOut] = Field(
        default=[], description="each part of the definition the other fields do not say"
    )


class Comparison(BaseModel):
    """How one metric compares with the document's definition."""

    metric: str
    outcome: Outcome
    # Why, in the person's words (Korean), for the card and the note.
    reason: str = ""
    # Measured over the same rows: the document's figure, then the metric's.
    measured: tuple[float, float] | None = None


def _columns(table: TableKnowledge, described: bool = False) -> list[dict[str, Any]]:
    """`described`: with what the catalog says each holds, and what its codes are called."""
    return [
        {
            "name": c.name,
            "type": c.type,
            **({"label": c.label} if c.label else {}),
            **({"description": c.description} if described and c.description else {}),
            **({"role": c.role} if c.role else {}),
            **({"values": c.values[:MOST_VALUES]} if c.values else {}),
            **(
                {"value_labels": labels_shown({**c.value_labels})}
                if described and c.value_labels
                else {}
            ),
        }
        for c in table.columns
    ]


def catalog_slice(snapshot: KnowledgeSnapshot, metrics: Sequence[MetricKnowledge]) -> list[str]:
    """The tables a definition of these metrics' figure is read against: theirs, then
    those joined to them, MOST_TABLES at most."""
    ids = list(dict.fromkeys(m.table for m in metrics))
    for j in snapshot.joins:
        for a, b in ((j.child_table, j.parent_table), (j.parent_table, j.child_table)):
            if a in ids[: len(metrics)] and b not in ids:
                ids.append(b)
    known = {t.id for t in snapshot.tables}
    return [i for i in ids if i in known][:MOST_TABLES]


def tables_for(snapshot: KnowledgeSnapshot, words: str, most: int = 4) -> list[str]:
    """The tables a definition naming no metric is read against: those the linker ranks
    first for its words (linking.index_for), and those joined to them."""
    from core.query.linking import index_for

    ranked = [t for t, score in index_for(snapshot).rank(words) if score > 0][:most]
    ids = list(ranked)
    for j in snapshot.joins:
        for a, b in ((j.child_table, j.parent_table), (j.parent_table, j.child_table)):
            if a in ranked and b not in ids:
                ids.append(b)
    return ids[:MOST_TABLES]


def tables_holding(snapshot: KnowledgeSnapshot, items: Sequence[str]) -> list[str]:
    """The tables with a column that holds nothing but what a definition lists (마감 상태 is R,
    W, T, S, M or K: a daily state's code), whatever its words: a code table calls a column
    as its readers do, not as the catalog names it. Of two values at least; the column
    holding the most of the list first."""
    listed = {i.strip().casefold() for i in items if i.strip()}
    if len(listed) < 2:
        return []
    held: dict[str, int] = {}
    for table in snapshot.tables:
        for column in table.columns:
            values = {v.casefold() for v in column.values}
            if len(values) > 1 and values <= listed:
                held[table.id] = max(held.get(table.id, 0), len(values))
    return sorted(held, key=lambda t: -held[t])


def described(
    snapshot: KnowledgeSnapshot, definition: StructuredDefinition, *, earlier: bool = False
) -> str:
    """The structure in the catalog's words, for the model writing a question's answer:
    the rows it counts and the conditions on them, a column of another table by that table's
    name. `earlier`: as it was said before that, and before the conditions of the rows of
    another table were (2026-12-24): a term adopted then holds those words."""
    by_id = {t.id: t for t in snapshot.tables}

    def column(table: str, name: str | None) -> str:
        found = (
            next((c for c in by_id[table].columns if c.name == name), None)
            if table in by_id
            else None
        )
        return f"{name}({found.label})" if found is not None and found.label else str(name)

    def limit(c: DefinedCondition, rows: str) -> str:
        name = c.column if earlier or c.table == rows else f"{c.table}.{c.column}"
        return f"{name} {c.op} {c.value if isinstance(c.value, str) else ', '.join(c.value)}"

    def of(related: RelatedRows) -> str:
        said = [] if earlier else [limit(c, related.table) for c in related.conditions]
        if related.within_days:
            said.append(f"최근 {related.within_days}일, {related.time_column}")
        return f"({'; '.join(said)})" if said else ""

    table = definition.table or ""
    parts = [limit(c, table) for c in definition.conditions]
    parts += [
        f"{column(c.table, c.column)} {c.op} {c.factor:g} * {column(c.table, c.other)}"
        for c in definition.comparisons
    ]
    parts += [
        f"{r.table}의 행이 {'없음' if r.absent else '있음'}{of(r)}" for r in definition.related_rows
    ]
    figure = f"수치는 {definition.aggregation}({definition.column or '*'})"
    if definition.aggregation is None and not earlier:
        held = ", ".join(column(t, name) for t, name in places_of(definition))
        figure = f"이 말은 수치가 아니라 컬럼 {held}의 값" if held else "수치는 정하지 않음"
    # What the definition says beside, that a reader could take for one more condition.
    beside = [f"“{p.words}”" for p in definition.left_out if p.what not in ("remark", "each_of")]
    return (
        f"{table}의 행 중 "
        + (" 그리고 ".join(parts) or "모든 행")
        + f"; {figure}"
        + (f"; 조건으로 쓰지 않은 말: {', '.join(beside)}" if beside else "")
    )


def places_of(definition: StructuredDefinition) -> list[tuple[str, str]]:
    """The columns the word of a structure that counts nothing is: the one it reads, else those
    whose values it lists."""
    if definition.table and definition.column:
        return [(definition.table, definition.column)]
    return list(dict.fromkeys((c.table, c.column) for c in definition.code_labels))


def catalog_text(
    snapshot: KnowledgeSnapshot, tables: Sequence[str], called: Mapping[str, str] | None = None
) -> str:
    """The tables as a definition is read onto them. `called`: what each is shown as, by id
    (_called), its columns then with what the catalog says they hold (a number of the past
    year, a total); without it, their ids."""
    by_id = {t.id: t for t in snapshot.tables}
    name = called or {}
    shown = [
        {
            "table": name.get(i, i),
            **({"label": by_id[i].label} if by_id[i].label else {}),
            "columns": _columns(by_id[i], called is not None),
        }
        for i in tables
    ]
    joins = [
        {
            "child": name.get(j.child_table, j.child_table),
            "parent": name.get(j.parent_table, j.parent_table),
            "pairs": j.pairs,
        }
        for j in snapshot.joins
        if j.child_table in tables and j.parent_table in tables
    ]
    return json.dumps({"tables": shown, "joins": joins}, ensure_ascii=False)


def _called(snapshot: KnowledgeSnapshot) -> dict[str, str]:
    """What a document's reading is shown each table as, by id: its name in the source
    (database.table), which a document's own formulas write it by; the id of one that shares
    its name with another."""
    ids = physical_ids(snapshot)
    return {
        t.id: name if ids.get((name := f"{t.database}.{t.name}").lower()) == t.id else t.id
        for t in snapshot.tables
    }


def _by_id(wrote: Any, ids: Mapping[str, str]) -> Any:
    """What a reading recorded, each table it names (`ids`: name -> id, _called) by its id."""
    if isinstance(wrote, list):
        return [_by_id(each, ids) for each in wrote]
    if not isinstance(wrote, dict):
        return wrote
    return {
        k: ids.get(v.lower(), v)
        if k in ("table", "rows") and isinstance(v, str)
        else _by_id(v, ids)
        for k, v in wrote.items()
    }


# The units a relation's value is said in, as codes the engine converts between (a model's
# spelling of a unit is never read: concept_definitions.in_unit).
Unit = Literal[
    "m", "km", "cm", "s", "min", "h", "day", "week", "month", "count", "percent", "currency",
    "other",
]  # fmt: skip
UNITS: frozenset[str] = frozenset(Unit.__args__)  # type: ignore[attr-defined]


def _unit(value: Any) -> Any:
    """A unit not one of the codes is "other": kept, never converted, never a failure."""
    if value is None or value in UNITS:
        return value
    return "other"


class Vague(BaseModel):
    """A value a relation needs that the sentence left unstated ("근처" with no distance)."""

    asks: str = Field(
        description=(
            "the question asking for it, in the sentence's language (근처는 몇 m 이내인가요?)"
        )
    )
    unit: Unit = Field(description="its unit, one of the codes")

    _coded = field_validator("unit", mode="before")(staticmethod(_unit))


class DefinedWord(BaseModel):
    word: str = Field(description="its bare name in the sentence's language")
    kind: Literal["concept", "individual", "relation"] = Field(
        description=(
            "concept: a kind of things (역세권, 소비상권); individual: one named thing "
            "(봄날카페 the brand, 강남역); relation: what puts two things together, named by a "
            "noun or a verb (근처, 거리, 포함, 담당), never a particle or an ending (으로부터, "
            "에서, 의, from)"
        )
    )
    vague: Vague | None = Field(
        default=None,
        description="a relation only: the value it needs that the sentence left unstated",
    )


class DefinedRelates(BaseModel):
    relation: str = Field(description="the relation's word, one of words")
    to: str = Field(
        description="what it relates to: a concept or named thing of words, by its word"
    )
    value: float | None = Field(
        default=None, description="the value the sentence states for it (500 of 500m 이내)"
    )
    unit: Unit | None = Field(default=None, description="its unit, one of the codes")

    _coded = field_validator("unit", mode="before")(staticmethod(_unit))
    bound: Literal["at_most", "at_least", "exactly"] | None = Field(
        default=None,
        description=(
            "how the value bounds it: at_most (이내, 까지, 안, within, up to), at_least (이상, "
            "넘는, 떨어진, more than), exactly; null when the sentence says no value"
        ),
    )


class NamedDefinition(StructuredDefinition):
    """A definition a person wrote of a concept, read with the concept's name: the name is
    the model's to read from the sentence (structured output, the same call), never cut
    from it by its letters."""

    name: str = Field(
        default="",
        description=(
            "the name of the concept the sentence defines, in the sentence's own words and "
            "language, whole (좋은 상권, premium film, プレミアム映画); empty when it names none"
        ),
    )
    words: list[DefinedWord] = Field(
        default=[],
        description=(
            "the other concepts, named things and relations the sentence defines it by that no "
            "column of the catalog says, each as its bare name in the sentence's language, no "
            "particle or verb (역세권, 봄날카페, 근처; not 역세권이면서)"
        ),
    )
    relates: list[DefinedRelates] = Field(
        default=[],
        description=(
            "each relation the sentence puts what it defines in: the relation's word, what it "
            "relates to, and the value the sentence states for it (봄날카페 근처 500m: 근처, "
            "봄날카페, 500, m; 역으로부터 500m 이내: 거리, 역, 500, m). Every relation of words is "
            "in one"
        ),
    )
    # Its own words only here: a reading of a person's sentence keeps no note of the model's.
    unmapped: list[str] = Field(
        default=[],
        description=(
            "the parts with no column to say them, each in the sentence's own words only, no "
            "explanation or note added"
        ),
    )


def tool_spec(named: bool = False) -> dict[str, Any]:
    """The record of a document's definition; `named`, of a person's sentence defining a
    concept, with its name (concept_definitions): a document's record is as it was."""
    schema = (NamedDefinition if named else RecordedDefinition).model_json_schema()
    schema.pop("title", None)
    return {
        "toolSpec": {
            "name": "record_definition",
            "description": (
                "Record the sentence's definition of a concept, and the concept's name, as a "
                "structure of the catalog."
                if named
                else "Record the document's definition as a structure of the catalog."
            ),
            "inputSchema": {"json": schema},
        }
    }


def _recorded(
    client: Any,
    model_id: str,
    shown: str,
    word: str,
    meaning: str,
    *,
    named: bool = False,
    cached: bool = True,
) -> Any | None:
    """What the model records of one definition on the catalog `shown` (one call); None when
    it records nothing."""
    response = converse_within(
        client,
        "definitions",
        modelId=model_id,
        system=[
            {"text": system(named)},
            BLOCK,
            {"text": shown},
            *([{"cachePoint": {"type": "default"}}] if cached else []),
        ],
        messages=[
            {
                "role": "user",
                "content": [
                    {"text": json.dumps({"word": word, "definition": meaning}, ensure_ascii=False)}
                ],
            }
        ],
        toolConfig={
            "tools": [tool_spec(named)],
            "toolChoice": {"tool": {"name": "record_definition"}},
        },
        inferenceConfig={"maxTokens": SHORT_ANSWER_TOKENS},
    )
    blocks = response["output"]["message"]["content"]
    call = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    return None if call is None else call["input"]


def structured(
    client: Any,
    model_id: str,
    snapshot: KnowledgeSnapshot,
    tables: Sequence[str],
    word: str,
    meaning: str,
) -> NamedDefinition | None:
    """A person's sentence defining a concept read onto the catalog of `tables` (one model
    call), held to it (within); None when the model records none. The catalog is kept in the
    prompt cache for the next reading of the same tables (the person drafting it again)."""
    wrote = _recorded(client, model_id, catalog_text(snapshot, tables), word, meaning, named=True)
    if wrote is None:
        return None
    return within(snapshot, tables, NamedDefinition.model_validate(wrote, context=MODEL))


# The catalog a project's definitions are all read on, whole, where it is at most this many
# characters (some 40,000 tokens): written to the prompt cache once, each reading after it
# costs a twentieth of its input, and less than a slice of a few tables sent fresh from the
# fourth on. A larger one is sent as each definition's own tables, not cached: on a large
# install 124 of 125 such slices written to the cache were never read (2026-11-30).
WHOLE_CATALOG = 120_000


def read_definition(
    client: Any,
    model_id: str,
    snapshot: KnowledgeSnapshot,
    tables: Sequence[str],
    word: str,
    meaning: str,
) -> StructuredDefinition | None:
    """A document's definition read onto the catalog, a JSON column's fields as columns of
    their table (knowledge/json_columns.py), and held to it (settled, within); None when the
    model records none. The whole catalog where it is no larger than WHOLE_CATALOG, the same
    text for every definition, so that all but the first read it from the prompt cache; else
    `tables`, those its words come nearest to (none: it is not read. In a small catalog it is
    read all the same: a document's language may be another than the catalog's).

    One that leaves a part out as one that tells none of its rows apart is read again, by a
    reader who does not see the first: it stands where both hold its rows to the same
    conditions (same_rows) and neither calls what is left out one. Where they compute two
    figures of those rows, it is a class with no figure: neither is what the document says."""
    view = with_field_columns(snapshot)
    every, called = [t.id for t in view.tables], _called(view)
    ids = {name.lower(): i for i, name in called.items()}
    shown = catalog_text(view, every, called)
    whole = len(shown) <= WHOLE_CATALOG
    if not whole:
        if not tables:
            return None
        shown = catalog_text(view, tables, called)

    def once() -> StructuredDefinition | None:
        wrote = _recorded(client, model_id, shown, word, meaning, cached=whole)
        if wrote is None:
            return None
        read = RecordedDefinition.model_validate(_by_id(wrote, ids), context=MODEL)
        read = _as_held(view, read)
        return within(view, every if whole else tables, settled(view, word, read))

    first = once()
    if first is None or not first.mapped or not first.left_out or codes_alone(first):
        return first
    if _says_a_column(word, first):
        return first
    second = once()
    if second is not None and second.mapped and same_rows(view, first, second):
        if _another_figure(view, first, second):
            return first.model_copy(update={"aggregation": None, "column": None})
        return first
    lacking = second.unmapped if second is not None else []
    return first.model_copy(
        update={"mapped": False, "unmapped": lacking or [p.words for p in first.left_out]}
    )


def _as_held(snapshot: KnowledgeSnapshot, read: RecordedDefinition) -> RecordedDefinition:
    """`read` with each value written as its column holds it, where the column's values are
    all listed and one alone is of the same letters, small or capital: of a flag kept as
    "true" and "false", a condition of "False" is met by no row, and its name is of no code."""
    held = {(t.id, c.name): c.values for t in snapshot.tables for c in t.columns if c.values}

    def value(table: str, column: str, written: str) -> str:
        values = held.get((table, column), [])
        alike = [v for v in values if v.casefold() == written.casefold()]
        return alike[0] if written not in values and len(alike) == 1 else written

    def each(conditions: Sequence[DefinedCondition]) -> list[DefinedCondition]:
        def of(c: DefinedCondition) -> str | list[str]:
            if isinstance(c.value, str):
                return value(c.table, c.column, c.value)
            return [value(c.table, c.column, v) for v in c.value]

        return [c.model_copy(update={"value": of(c)}) for c in conditions]

    return read.model_copy(
        update={
            "conditions": each(read.conditions),
            "related_rows": [
                r.model_copy(update={"conditions": each(r.conditions)}) for r in read.related_rows
            ],
            "code_labels": [
                c.model_copy(update={"value": value(c.table, c.column, c.value)})
                for c in read.code_labels
            ],
        }
    )


def settled(
    snapshot: KnowledgeSnapshot, word: str, read: RecordedDefinition
) -> StructuredDefinition:
    """What the model recorded of the definition of `word`, as a structure: whole where no
    part it leaves out tells the rows apart, the parts kept beside it either way with what
    each is. What the model calls a part is held to what it wrote (_tells_apart)."""
    read = _sizes_of_its_own(snapshot, _amounts_unnamed(snapshot, read))
    if word.strip():
        # The class a rule of no word puts its rows in. A definition's is the word itself.
        read = read.model_copy(update={"assigns": ""})
    apart = [p.words for p in read.left_out if _tells_apart(snapshot, word, read, p)]
    if one_is_enough(read):
        apart.append("하나만 맞아도 되는 조건들")
    if names_a_size(read):
        apart.append("컬럼 값의 크기에 붙인 이름")
    says = read.table is not None or bool(read.code_labels) or bool(read.reads)
    return StructuredDefinition.model_validate(
        read.model_dump() | {"mapped": says and not apart, "unmapped": apart}
    )


def one_is_enough(read: StructuredDefinition) -> bool:
    """Whether one of its several conditions is enough: a structure holds them as all needed,
    so none is the whole of it."""
    several = len(read.conditions) + len(read.comparisons) + len(read.related_rows) > 1
    return read.joined == "any" and several


def whole_but_for_one(read: StructuredDefinition) -> bool:
    """Whether all that keeps a reading from being the whole of its words is that one of its
    conditions is enough: what they are, and which rows they hold, was read."""
    return one_is_enough(read) and len(read.unmapped) == 1 and not read.mapped


# How a condition limits the size of a number.
_LIMITS = frozenset({"<", "<=", ">", ">=", "between"})


def names_a_size(read: StructuredDefinition) -> bool:
    """Whether the word was read as a column, and its conditions as limits of that very column:
    they say what its sizes are called ("2 to 8 is safe"), never which rows the word means."""
    beside = read.aggregation or read.comparisons or read.related_rows or read.code_labels
    own = [
        (c.table, c.column) == (read.table, read.column) and c.op in _LIMITS
        for c in read.conditions
    ]
    return read.column is not None and not beside and bool(own) and all(own)


def _amounts_unnamed(snapshot: KnowledgeSnapshot, read: RecordedDefinition) -> RecordedDefinition:
    """`read` with what it calls an amount no code's name, but said beside it: "often, as 5
    visits" is said of the amounts about 5 too. A measured number's are names where each its
    column holds has one (a rating of 1 to 5)."""
    named: dict[tuple[str, str], set[str]] = {}
    for c in read.code_labels:
        named.setdefault((c.table, c.column), set()).add(_one(c.value))
    amounts = {
        (t.id, c.name)
        for t in snapshot.tables
        for c in t.columns
        if (t.id, c.name) in named
        and c.role == "measure"
        and not (c.values and {_one(v) for v in c.values} <= named[(t.id, c.name)])
    }
    if not amounts:
        return read
    beside = [c for c in read.code_labels if (c.table, c.column) in amounts]
    return read.model_copy(
        update={
            "code_labels": [c for c in read.code_labels if c not in beside],
            "left_out": [
                *read.left_out,
                *(LeftOut(words=f"{c.value}: {c.label}", what="remark") for c in beside),
            ],
        }
    )


def _sizes_of_its_own(snapshot: KnowledgeSnapshot, read: RecordedDefinition) -> RecordedDefinition:
    """`read`, of a word that is a column of numbers, with what its sizes are called given to no
    code of another column: "15 to 21 is severe" is said of the score. That a level kept beside
    it as Severe follows the score the document does not say (2026-12-26: of 999 rows it did in
    279), so each is a class of the word that this structure does not say."""
    from core.knowledge.sql import is_number
    from core.query.plan.held import written_numbers

    own = (read.table, read.column)
    types = {(t.id, c.name): c.type for t in snapshot.tables for c in t.columns}
    if read.aggregation is not None or not is_number(types.get(own, "")):
        return read
    sizes = [
        c
        for c in read.code_labels
        if (c.table, c.column) != own and written_numbers(c.label) - written_numbers(c.value)
    ]
    if not sizes:
        return read
    classes = [LeftOut(words=c.label, what="other_class") for c in sizes]
    return read.model_copy(
        update={
            "code_labels": [c for c in read.code_labels if c not in sizes],
            "left_out": [*read.left_out, *classes],
        }
    )


def counts_a_part(
    snapshot: KnowledgeSnapshot, word: str, read: StructuredDefinition, formula: str
) -> bool:
    """Whether the structure is a part of the figure of `word` that the document's `formula`
    makes: it counts or adds up, where every side of the formula divides (the rows over the
    line of a share), or multiplies what is counted or added. An amount kept in a column of
    its own ("Revenue = price * nights", on each stay) is the figure, and its sum no part of
    it. A number of rows is weighed by no 0.3. An average is written as a sum over a count,
    and a comparison holds a multiple of its own: neither tells."""
    sides = [side_of(side) for side in arithmetic_of(formula)]
    adds = read.aggregation == "sum"
    if not adds and read.aggregation not in ("count", "count_distinct"):
        return False
    if read.comparisons or not sides:
        return False
    called: list[str] = []
    for table in with_field_columns(snapshot).tables:
        if table.id == read.table:
            called = [n for c in table.columns if c.name == read.column for n in catalog_names(c)]
            called += [] if adds else catalog_names(table)

    def a_part(side: Side) -> bool:
        if side.divides:
            return True
        if side.listed:  # over the last of them, or beside it: a column of the first is a part
            return not adds or any(says(c, name) for c in called for name in side.names)
        weighed = not adds and any(not n.is_integer() for n in numbers_of(formula))
        return side.multiplies and (weighed or _is_one_of(called, side.names, word))

    return all(a_part(side) for side in sides)


def _is_one_of(called: Sequence[str], names: Sequence[str], word: str) -> bool:
    """Whether one of the `names` a formula is written of is what the catalog calls a column
    (`called`), or holds it in a longer name ("sale price" of Price) that is none of the word
    defined ("Total amount" of "unit amount * quantity": the column Amount may be either)."""
    letters = {_letters(c) for c in called}
    return any(
        _letters(name) in letters or any(says(name, c) and not says(word, c) for c in called)
        for name in names
    )


def _letters(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


def lacking(read: StructuredDefinition, *parts: LeftOut) -> StructuredDefinition:
    """A structure read whole that is not the whole of its definition, for the `parts` said
    beside it."""
    return read.model_copy(
        update={
            "mapped": False,
            "unmapped": [*read.unmapped, *(p.words for p in parts)],
            "left_out": [*read.left_out, *parts],
        }
    )


def codes_alone(d: StructuredDefinition) -> bool:
    """Whether it labels a column's codes and counts nothing."""
    return bool(d.code_labels) and not (d.table and d.aggregation)


def _says_a_column(word: str, read: StructuredDefinition) -> bool:
    """Whether the word defined is a column's own name in the source and what is read is that
    column: a condition said of it ("of a cancelled stay, the last one given") is of what it
    holds, and tells no rows apart."""
    held = read.conditions or read.comparisons or read.related_rows or read.reads
    return (
        read.column is not None
        and read.aggregation is None
        and not held
        and word.strip().casefold() == read.column.casefold()
    )


def _tells_apart(
    snapshot: KnowledgeSnapshot, word: str, read: RecordedDefinition, part: LeftOut
) -> bool:
    """Whether rows that meet all that is written may still not be what the definition
    means, for the part left out. Another class or a computation: always; a condition but of
    a column defined by its own name. The rest only where what is written bears out what the
    model says the part is."""
    codes = codes_alone(read)
    if part.what == "remark":
        return False
    if part.what == "condition":
        return not _says_a_column(word, read)
    if part.what == "absent_value":
        # Of a list of codes, the others mean what they mean; of a condition, a row of the
        # value the column does not hold is one the definition asks for.
        return not codes
    if part.what == "usual":
        # What the rows of a value are usually like, where the value is the condition: said
        # of any others, it is what the definition has for a condition.
        return not codes and not _names_a_value(f"{word} {read.assigns}", read, snapshot)
    if part.what == "counted_period":
        return not _counts(snapshot, read, part.of)
    if part.what == "each_of":
        return not _tells_things_apart(snapshot, part.of) or _asks_for_some(snapshot, part)
    return True


def _names_a_value(
    word: str, read: StructuredDefinition, snapshot: KnowledgeSnapshot | None = None
) -> bool:
    """Whether the word names a value that a condition of the structure is ("Sky: Clear":
    sky = Clear), as the column holds it or as `snapshot` calls it (sky = C, C being Clear);
    another of the column's by its longer name ("비회원") is not that one ("회원")."""
    called = {
        (t.id, c.name): _values_called(c)
        for t in (snapshot.tables if snapshot else ())
        for c in t.columns
    }
    for c in read.conditions:
        of = [c.value] if isinstance(c.value, str) else c.value
        if c.op not in ("=", "in") or len(of) != 1:
            continue
        names = called.get((c.table, c.column), {})
        own = {of[0], *names.get(of[0], [])}
        if own & said_among(word, own.union(*names.values())):
            return True
    return False


def _values_called(column: ColumnKnowledge) -> dict[str, list[str]]:
    """Each value a column is known to hold, with what the catalog calls it."""
    named = {
        v: [v, *(n for n in (label.meaning, label.display) if n)]
        for v, label in column.value_labels.items()
    }
    return {v: [v] for v in column.values} | named


# What a bracket adds to a name in the catalog: a unit, a note ("Yearly spend (KRW)").
_ADDED = re.compile(r"\s*[(\[\uff08].*$")


def catalog_names(item: TableKnowledge | ColumnKnowledge | Concept | MetricKnowledge) -> list[str]:
    """What the catalog calls an item, in each language of its knowledge: as written, and
    without what a bracket adds."""
    names = [item.name, item.name.rpartition(".")[2], item.label]
    if not isinstance(item, TableKnowledge):
        names += item.synonyms
    for form in item.i18n.values():
        names += [form.label, *form.synonyms]
    names += [_ADDED.sub("", name) for name in names]
    return [name for name in dict.fromkeys(names) if name.strip()]


def says(text: str, name: str) -> bool:
    """Whether `text` says `name`: not as a part of another Latin word ("No" of "Nominal"),
    but as a plural of it."""
    return bool(name.strip()) and _saying(name).search(text.casefold()) is not None


def _saying(name: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![0-9a-z]){re.escape(name.strip().casefold())}(?:e?s)?(?![0-9a-z])")


def said_among(text: str, names: Iterable[str]) -> set[str]:
    """Those of the `names` of one column's values that `text` says, none where a longer one
    of them is what is written: "비회원" says no "회원", each being a name of its own."""
    written: dict[str, set[str]] = {}
    for name in names:
        written.setdefault(name.strip().casefold(), set()).add(name)
    found, rest = set[str](), text.casefold()
    for name in sorted(written, key=lambda n: (-len(n), n)):
        if says(rest, name):
            found |= written[name]
            rest = _saying(name).sub(" | ", rest)
    return found


def _counts(snapshot: KnowledgeSnapshot, read: StructuredDefinition, column: str) -> bool:
    """Whether `column` is a number the structure reads: what a period is of is counted in
    it already."""
    from core.knowledge.sql import is_number

    reads = {(c.table, c.column) for c in read.conditions}
    if read.table and read.column:
        reads.add((read.table, read.column))
    types = {(t.id, c.name): c.type for t in snapshot.tables for c in t.columns}
    said = f".{column.strip()}"
    return any(said.endswith(f".{c}") and is_number(types.get((t, c), "")) for t, c in reads)


def _tells_things_apart(snapshot: KnowledgeSnapshot, column: str) -> bool:
    """Whether `column` is one a figure is given for each value of: a thing's key, a name, a
    class, a time; never a measured number."""
    return any(c.role != "measure" for c in _columns_said(snapshot, column))


def _columns_said(snapshot: KnowledgeSnapshot, column: str) -> list[ColumnKnowledge]:
    """The columns a part left out names as its own, with their table or without."""
    said = f".{column.strip()}"
    named = [(t, c) for t in snapshot.tables for c in t.columns if said.endswith(f".{c.name}")]
    return [c for t, c in named if said.endswith(f".{t.id}.{c.name}")] or [c for _, c in named]


def _asks_for_some(snapshot: KnowledgeSnapshot, part: LeftOut) -> bool:
    """Whether a part told for each value of a column names some of those it holds and not
    every one ("for rooms facing the Sea"): it asks for those rows, which is a condition. A
    value of one letter, or of digits alone, may be any word of it and tells nothing."""
    for column in _columns_said(snapshot, part.of):
        called = _values_called(column)
        names = {n for of in called.values() for n in of if len(n) > 1 and not n.isdigit()}
        said = said_among(part.words, names)
        if 0 < sum(not said.isdisjoint(of) for of in called.values()) < len(called):
            return True
    return False


def same_rows(
    snapshot: KnowledgeSnapshot, a: StructuredDefinition, b: StructuredDefinition
) -> bool:
    """Whether two readings of one definition hold its rows to the same conditions: one of
    another table's column written as a condition or as a row that must be there, and whose
    rows the class is of where several tables share its key, are each reader's own way of
    saying it, as the words of a label are. So is a word that is one value of a column,
    written as its rows or as the value's name. With no condition, whether they compute the
    same figure."""

    def read(d: StructuredDefinition) -> tuple[Any, ...]:
        beside = [r for r in d.related_rows if r.conditions and not (r.absent or r.within_days)]
        each = [*d.conditions, *(c for r in beside for c in r.conditions)]
        required = [
            (r.table, r.within_days, r.time_column, r.absent, _keys(r.conditions))
            for r in d.related_rows
            if r not in beside
        ]
        compared = [(c.table, c.column, c.op, _one(repr(c.factor)), c.other) for c in d.comparisons]
        named = {(c.table, c.column, _one(c.value)) for c in d.code_labels}
        if len(named) == 1 and not (each or required or compared):
            [label] = d.code_labels[:1]
            each = [
                DefinedCondition(table=label.table, column=label.column, op="=", value=label.value)
            ]
        # The name of a value one of its conditions holds says no other row.
        held = {
            (c.table, c.column, _one(v))
            for c in each
            if c.op in ("=", "in")
            for v in ([c.value] if isinstance(c.value, str) else c.value)
        }
        return (
            _keys(each),
            sorted(map(str, required)),
            sorted(map(str, compared)),
            sorted(named - held),
            sorted((r.rows, r.table, r.column) for r in d.reads),
            bool(d.assigns.strip()),
        )

    ours, theirs = read(a), read(b)
    return ours == theirs and (any(ours[:5]) or _figure(snapshot, a) == _figure(snapshot, b))


def _figure(
    snapshot: KnowledgeSnapshot, d: StructuredDefinition
) -> tuple[str | None, str | None, str | None]:
    """What a structure computes: a count of its table's rows, written either way, is one."""
    if d.table and d.aggregation and _counts_rows(snapshot, d.table, d.aggregation, d.column):
        return d.table, "count", None
    return d.table, d.aggregation, d.column


def _another_figure(
    snapshot: KnowledgeSnapshot, a: StructuredDefinition, b: StructuredDefinition
) -> bool:
    """Whether two readings of the same rows compute two figures of them. One that says no
    figure is of the rows themselves, as a count of them is (the name of a value, of those
    that hold it wherever they are)."""
    ours, theirs = _figure(snapshot, a), _figure(snapshot, b)
    rows = (("count", None), (None, None))
    if ours[1:] in rows and theirs[1:] in rows:
        return ours[0] != theirs[0] and None not in (ours[0], theirs[0])
    return ours != theirs


def _keys(conditions: Sequence[DefinedCondition]) -> list[str]:
    return sorted({str(_condition(c.table, c.column, c.op, c.value)) for c in conditions})


def within[Read: StructuredDefinition](
    snapshot: KnowledgeSnapshot, tables: Sequence[str], found: Read
) -> Read:
    """`found` held to the catalog it was read against: a table or column it does not
    have makes the definition one not mapped (never matched by a guess)."""
    columns = {t.id: {c.name for c in t.columns} for t in snapshot.tables if t.id in tables}
    missing = []

    def has(table: str | None, column: str | None) -> bool:
        return table in columns and (column is None or column in columns[table])

    if found.table is not None and not has(found.table, found.column):
        missing.append(f"{found.table}.{found.column or ''}")
    for c in [*found.conditions, *(c for r in found.related_rows for c in r.conditions)]:
        if not has(c.table, c.column):
            missing.append(f"{c.table}.{c.column}")
    for c in found.comparisons:
        for column in (c.column, c.other):
            if not has(c.table, column):
                missing.append(f"{c.table}.{column}")
    for c in found.code_labels:
        if not has(c.table, c.column):
            missing.append(f"{c.table}.{c.column}")
    for r in found.related_rows:
        if not has(r.table, r.time_column):
            missing.append(f"{r.table}.{r.time_column or ''}")
    for read in found.reads:
        if not has(read.rows, None):
            missing.append(f"{read.rows}.")
        if not has(read.table, read.column):
            missing.append(f"{read.table}.{read.column}")
    if not missing:
        return found
    return found.model_copy(
        update={
            "mapped": False,
            "unmapped": [*found.unmapped, *(f"없는 컬럼 {m}" for m in missing)],
        }
    )


def _one(value: str) -> str:
    """A literal as it means: trimmed, case folded, a number by its exact value ('4.0' is
    4; 1000001 is not 1000002: core.literals)."""
    return exact_literal(value)


def _condition(table: str, column: str, op: str, value: str | list[str]) -> tuple[Any, ...]:
    """A condition as it means: one value of a list is that value, `in`/`not in` of one
    value are `=`/`!=`, a list's order is not its meaning."""
    values = [value] if isinstance(value, str) else list(value)
    if op in ("in", "not in", "=", "!=") and len(values) == 1:
        op = {"in": "=", "not in": "!="}.get(op, op)
        return (table, column, op, _one(values[0]))
    if isinstance(value, str):
        return (table, column, op, _one(value))
    return (table, column, op, tuple(sorted(_one(v) for v in values)))


def structure_key(definition: StructuredDefinition) -> str:
    """The structure as it means, to tell two readings the same: each condition as it
    means (_condition: 50000 and 50000.00 one number, a list's order none), the lists of
    conditions, comparisons, related rows and code labels unordered; the rest as read."""
    body = definition.model_dump(
        mode="json",
        exclude={
            "conditions",
            "comparisons",
            "related_rows",
            "code_labels",
            "unmapped",
            "left_out",
        },
    )
    body["conditions"] = sorted(map(str, _conditions_of(definition)))
    body["comparisons"] = sorted(
        str((c.table, c.column, c.op, _one(repr(c.factor)), c.other))
        for c in definition.comparisons
    )
    # An absent one is told apart; one that exists keys as it did before absent was read.
    body["related_rows"] = sorted(
        str((r.table, r.within_days, r.time_column, sorted(
            str(_condition(c.table, c.column, c.op, c.value)) for c in r.conditions
        ), *(("absent",) if r.absent else ())))
        for r in definition.related_rows
    )  # fmt: skip
    body["code_labels"] = sorted(
        str((c.table, c.column, _one(c.value), c.label)) for c in definition.code_labels
    )
    body["unmapped"] = sorted(definition.unmapped)
    return json.dumps(body, sort_keys=True, ensure_ascii=False)


def _conditions_of(definition: StructuredDefinition) -> set[tuple[Any, ...]]:
    return {_condition(c.table, c.column, c.op, c.value) for c in definition.conditions}


def _metric_conditions(metric: MetricKnowledge) -> set[tuple[Any, ...]]:
    return {_condition(metric.table, f.column, f.op, f.value) for f in metric.filters}


def _said(conditions: set[tuple[Any, ...]]) -> str:
    def value(v: Any) -> str:
        return ", ".join(v) if isinstance(v, tuple) else str(v)

    return ", ".join(f"{c} {op} {value(v)}" for _, c, op, v in sorted(conditions, key=str))


def compare(
    definition: StructuredDefinition,
    metric: MetricKnowledge,
    snapshot: KnowledgeSnapshot | None = None,
) -> Comparison:
    """The metric against the document's definition, by structure (module docstring).
    `snapshot`: whose joins say whether two tables are of one subject (one joined to the
    other); without it, any two are."""
    if not definition.mapped or definition.table is None or definition.aggregation is None:
        parts = ", ".join(definition.unmapped) or "정의를 카탈로그로 옮기지 못함"
        return Comparison(metric=metric.id, outcome="pending", reason=f"비교 보류: {parts}")
    if (
        snapshot is not None
        and definition.table != metric.table
        and not any(
            {j.child_table, j.parent_table} == {definition.table, metric.table}
            for j in snapshot.joins
        )
    ):
        return Comparison(
            metric=metric.id, outcome="unrelated", reason=f"다른 대상: {definition.table}"
        )
    ours, theirs = _conditions_of(definition), _metric_conditions(metric)
    if definition.comparisons:
        said = "; ".join(
            f"{c.column} {c.op} {c.factor:g}*{c.other}" for c in definition.comparisons
        )
        return Comparison(
            metric=metric.id, outcome="different", reason=f"문서는 조건을 더합니다: {said}"
        )
    if definition.related_rows:
        required = "; ".join(
            f"{r.table}의 행"
            + (" 없음" if r.absent else "")
            + (f" (최근 {r.within_days}일, {r.time_column})" if r.within_days else "")
            for r in definition.related_rows
        )
        return Comparison(
            metric=metric.id, outcome="different", reason=f"문서는 조건을 더합니다: {required}"
        )
    if ours != theirs:
        added, dropped = ours - theirs, theirs - ours
        said = []
        if added:
            said.append(f"문서에만 있는 조건: {_said(added)}")
        if dropped:
            said.append(f"지표에만 있는 조건: {_said(dropped)}")
        return Comparison(metric=metric.id, outcome="different", reason=" / ".join(said))
    if (
        snapshot is not None
        and definition.table == metric.table
        and _counts_rows(snapshot, definition.table, definition.aggregation, definition.column)
        and _counts_rows(snapshot, metric.table, metric.aggregation, metric.target_column)
    ):
        # Both count the table's rows under the same conditions: its rows, or the values
        # of a key naming one row each (2026-12-01: 대여 건수, "대여 기록의 수", was held
        # different from count_distinct(rental_id), rental_id the rental table's key).
        return Comparison(metric=metric.id, outcome="equivalent", reason="같은 행 수를 셉니다")
    if definition.aggregation != metric.aggregation:
        return Comparison(
            metric=metric.id,
            outcome="different",
            reason=f"집계가 다릅니다: 문서 {definition.aggregation}, 지표 {metric.aggregation}",
        )
    if (definition.table, definition.column) == (metric.table, metric.target_column):
        return Comparison(metric=metric.id, outcome="equivalent", reason="정의가 같습니다")
    return Comparison(
        metric=metric.id,
        outcome="measure",
        reason=(
            f"같은 조건의 다른 컬럼: 문서 {definition.table}.{definition.column}, "
            f"지표 {metric.table}.{metric.target_column}"
        ),
    )


def _counts_rows(
    snapshot: KnowledgeSnapshot, table_id: str, aggregation: str, column: str | None
) -> bool:
    """Whether the aggregation counts one per row of the table: a count of its rows (no
    column, or its key's), or a count of the distinct values of a one-column key (each
    row's own). A key of several columns, or another column, counts something else."""
    from core.knowledge.sql import own_keys

    table = next((t for t in snapshot.tables if t.id == table_id), None)
    if table is None:
        return False
    keys = {next(iter(k)) for k in own_keys(table) if len(k) == 1}
    if aggregation == "count":
        return column is None or column in keys
    return aggregation == "count_distinct" and column in keys


def rivals(
    snapshot: KnowledgeSnapshot, definition: StructuredDefinition, named: Sequence[str]
) -> list[MetricKnowledge]:
    """The metrics a question saying the word may be answered with besides those it
    names: of the definition's table, its function and its conditions, whatever their
    column (a header's subtotal and its total due). Compared too, so a figure the data
    answers the word with otherwise is not missed, nor one that is its own."""
    if (
        not definition.mapped
        or definition.table is None
        or definition.related_rows
        or definition.comparisons
    ):
        return []
    ours = _conditions_of(definition)
    return [
        m
        for m in snapshot.metrics
        if m.status == "valid"
        and m.id not in named
        and m.table == definition.table
        and m.aggregation == definition.aggregation
        and _metric_conditions(m) == ours
        and m.divide_by is None
    ]


def measurable(definition: StructuredDefinition) -> bool:
    """Whether the definition is counted whole as a metric of its table (as_metric): every
    condition on that table, none of another row or table. One that is not stays pending:
    measured without a condition, it would be another figure."""
    return (
        definition.table is not None
        and all(c.table == definition.table for c in definition.conditions)
        and not definition.comparisons
        and not definition.related_rows
    )


def as_metric(definition: StructuredDefinition, like: MetricKnowledge) -> MetricKnowledge:
    """The document's definition as a metric of the catalog, to be counted as the metric
    `like` is (its time column where it is of the same table)."""
    assert definition.table is not None and definition.aggregation is not None
    return MetricKnowledge(
        id=f"{definition.table}.document_definition",
        name="document_definition",
        label="document definition",
        table=definition.table,
        aggregation=definition.aggregation,
        target_column=definition.column,
        filters=[
            Filter(column=c.column, op=c.op, value=c.value)
            for c in definition.conditions
            if c.table == definition.table
        ],
        time_column=like.time_column if like.table == definition.table else None,
    )


def measured(comparison: Comparison, figures: tuple[float, float] | None) -> Comparison:
    """A comparison to measure as the data answered it: equal figures, equivalent (said
    so); others, different by how much; not measured, pending."""
    if figures is None:
        return comparison.model_copy(
            update={"outcome": "pending", "reason": comparison.reason + " (측정하지 못함)"}
        )
    ours, theirs = figures
    if abs(ours - theirs) <= max(TOLERANCE, 1e-9 * max(abs(ours), abs(theirs))):
        return comparison.model_copy(
            update={
                "outcome": "equivalent",
                "measured": figures,
                "reason": f"데이터로 측정해 같습니다 ({ours:,.2f})",
            }
        )
    return comparison.model_copy(
        update={
            "outcome": "different",
            "measured": figures,
            "reason": f"데이터로 측정해 다릅니다: 문서 {ours:,.2f}, 지표 {theirs:,.2f}",
        }
    )


def measurement(
    snapshot: KnowledgeSnapshot, ours: MetricKnowledge, theirs: MetricKnowledge
) -> tuple[str, Callable[[list[list[Any]]], tuple[float, float] | None]] | None:
    """The plan compiler's SQL counting the document's definition (as_metric) and the
    metric over every row each reads, with their rules, as a question asking both would;
    and how its row reads as the two figures. None when the plan will not count them."""
    from core.query.plan import PlanBug, PlanRefusal, answer_rows, compile_plan
    from core.query.spec import Measure, QuerySpec

    both = snapshot.model_copy(update={"metrics": [*snapshot.metrics, ours]})
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric=ours.id, label="a"), Measure(metric=theirs.id, label="b")],
    )
    try:
        compiled = compile_plan(both, spec)
    except PlanRefusal, PlanBug:
        return None

    def read(rows: list[list[Any]]) -> tuple[float, float] | None:
        own, _ = answer_rows(compiled, rows)
        if len(own) != 1 or None in own[0][-2:] or "" in own[0][-2:]:
            return None
        return float(own[0][-2]), float(own[0][-1])

    return compiled.sql, read
