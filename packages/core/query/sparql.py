"""The Ontop path: a question becomes SPARQL over the published mapping; Ontop writes SQL.

This is the comparison to the QuerySpec compiler. The model sees the same knowledge,
only as RDF: a class per table, a property per column and per measured join, and
the same metric definitions so both paths share the business rules.

What the model writes is checked, not trusted: the rules are the mapping's (its rows
views), a figure whose name an unmapped table's metric has too is passed on, and a value
compared with a column must be written as the column holds them (`literal_mismatches`).
The last is a check and a send-back rather than a normalized column because no stored
form is safe for every literal the model writes: a time normalized to 2026-07-01T13:00
fails an upper bound written with a space, one kept with a space fails a lower bound
written with a T (the first day of a month left out), and a typed xsd:dateTime property
makes every untyped string literal a type error, which empties the period without a
word. So a value not written as the column's is sent back once with how the column
writes it, and the answer is refused if it comes back so again.
"""

import json
import re
import threading
from collections.abc import Iterable, Iterator
from datetime import date
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field
from rdflib import RDF, Literal, URIRef, Variable
from rdflib.namespace import XSD
from rdflib.plugins.sparql import prepareQuery
from rdflib.plugins.sparql.parserutils import CompValue
from rdflib.term import Identifier

from core.bedrock import READING_ANSWER_TOKENS, tokens_of
from core.knowledge.counted import counted_entity
from core.knowledge.definitions import catalog_marks
from core.knowledge.labels import table_labels
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.ontop_rows import TableAsk, mapped_joins, mapped_tables, via_joins
from core.knowledge.rdf import column_property, join_property, table_class
from core.knowledge.semantics import (
    COVERED,
    PER_BUCKET,
    READING,
    STICKY,
    catalog_counts,
    dynamics_shown,
    shows_dynamics,
)
from core.knowledge.sql import date_form, entity_rules, is_time, row_rules
from core.query.context import converse_within
from core.query.data_availability import shown_availability
from core.query.grounding import catalog_context
from core.query.notes import Note, note, texts
from core.query.path import StatedPeriod
from core.query.prompt_knowledge import description_shown
from core.query.trim import TRIM_ORDER, Fitted, fit
from core.untrusted import BLOCK

if TYPE_CHECKING:
    from core.query.spec import QuerySpec

# How a thing a table's rows repeat is counted: the SPARQL path's alone. Direct was told
# it too and measured worse for it (2026-10-02, gold-r7 N=2: it joined the code dictionary
# and grouped by the code's name on 3 of 4 runs of two by-type questions, base 0 of 4),
# and no row miscount of Direct's was ever measured.
COUNTED = """- A count of rows counts the table's rows. A count of something its rows repeat (an
  order written as several lines counts orders by its order id) is COUNT(DISTINCT that
  id), as the metric counting it does: never the rows."""

# The rule of a person's default filter: sent only to knowledge that marks one (a project
# with none is sent the prompt as it was). prompt-ab 2026-10-28 on a synthetic default:
# held in 20/22 SPARQL reading its table (base 0/22; the two others broke down by it).
DEFAULTED = """- A term marked `default_filter` is the asker's own scope: a question naming no other
  value of its property (nor all of them) reads only the rows its `refers` hold. Every
  row of its class the query reads is held to those values in the main pattern
  (FILTER(?v = "value") or IN), required: never left out, nor under OPTIONAL, UNION or ||.
"""
SYSTEM_ALL = f"""You translate a business question into one SPARQL 1.1 SELECT query over a
virtual knowledge graph of a data warehouse. Answer only through the `record_sparql` tool.

You get a vocabulary: for each table its class IRI, its columns as property IRIs (with
Korean labels and, for a few, their values), its joins to other tables as property IRIs,
and metric definitions (aggregation, column, filters) that say what business terms mean.

Rules:
- `terms` are this project's own words, defined by its users: read the question with
  them first (a term's `refers` name the property and value it means).
{DEFAULTED}- Use the IRIs exactly as given, in full <...> form, and no PREFIX declarations (the
  IRIs contain "/", which prefixed names cannot). Every row of a table is an instance
  of its class; `?row <column property> ?value` reads a column.
- Values are written as each column's `type` says: a `number` unquoted (?flag = 1, not
  "1"), an `xsd:date` typed ("2026-07-01"^^xsd:date), `text` quoted. A `text date`
  column holds its days as text: compare it with a plain quoted string written as its
  example writes days ("2026-07-01", never typed with ^^xsd:date). A day alone bounds a
  time only with >= and <.
- A metric named in the question is computed as its definition says: same aggregation,
  column and filters. A count of rows is COUNT(?row).
{COUNTED}
{READING}
{STICKY}
  On such a column, entries are the rows holding it whose entity has no row of the day
  before holding it: FILTER NOT EXISTS on that row, its day written as the partition writes days.
{PER_BUCKET}
- Tables with a `partition` column hold every day up to `newest`, the latest one.
  Event tables: a period filters the event's time column and the partition. Snapshot
  tables hold one row per entity per day: without a period, read the `newest` day.
- A join property reaches the parent's row of the same day, or of the parent's newest
  day: do not filter the parent's day.
- Periods: `periods`, when given, are the question's relative periods with their days,
  found from the question's calendar reference day: filter those days as written, never
  read those words again. Any other relative date: resolve it against `today`, the
  question's calendar reference day, never the newest data date. Do not substitute older
  days when the requested period has no data.
{COVERED}
- Rows no figure counts (the knowledge's exclusion rules) are not in the graph: never
  filter them out yourself.
- A ratio (one figure per another) is one expression over two aggregates, divided as
  they are: never multiplied by 1.0 or cast first.
- Group by a computed value as GROUP BY (expression AS ?name), and SELECT ?name. Every
  variable the SELECT reads outside an aggregate is a GROUP BY key; with aggregates and
  no key, the SELECT reads aggregates alone.
- A breakdown is one row per group, never the groups' figures side by side in one row.
  A number split into ranges is labelled "< a", "a~b" and "≥ c" (the question's edges),
  a missing value its own group; a split by whether rows exist elsewhere is "있음" and
  "없음".
  No metric for what is asked is no reason to refuse: aggregate the column directly.
- When one table answers the question as asked (a total over every value of a column
  the question does not narrow), answer from it and state the assumption in `reason`.
- Group, order and limit as the question asks. Return codes, not names, unless the
  question asks for names: then read them through the join's `reads`.
- For a simple GROUP BY selecting all directly bound scalar group variables and plain
  aggregates (including COUNT(DISTINCT ?id)), omit ORDER BY and display-only LIMIT
  unless the question explicitly requests order, top/bottom N or an offset.
  With time_axis=null, the host orders the first selected aggregate descending,
  then every group key ascending, including dates used as categories. With
  time_axis, the host uses the chronological window described below.
  Keep computed groups, arithmetic over aggregates, HAVING, subselects and their own
  ordering; never simplify a calculation to obtain this default.
- `time_axis` requests the host's default time window, only for a simple GROUP BY
  exposing every group key, directly bound to a native DATE/TIMESTAMP property.
  Set it when the question asks for a sequence over time (daily, monthly, a trend;
  일별, 추이; 日別, 推移), naming the exact projected group variable without `?`.
  Use null when no host window is requested: date categories such as date of birth,
  computed/string date groups (STR, SUBSTR, CONCAT, YEAR/MONTH labels), subselects,
  HAVING or complex time series. Preserve those computations and write their ORDER BY
  in SPARQL itself; do not remove features to fit time_axis.
  A date type or a period filter alone does not request a temporal axis.
  For a supported native-date simple time series with no explicit order/top/bottom/
  offset request, set time_axis and omit ORDER BY/display LIMIT. The host keeps the
  newest rows and displays them chronologically; never substitute an ascending slice.
- `unmapped` tables have no rows in the graph. A question counting their rows or
  computing one of their metrics is not answerable here: set answerable=false and name
  the table. Never answer it from another table instead. But a join `to_unmapped`
  reaches the columns it `reads` of that table for the rows joined (a name for a code):
  a question asking for those names is answerable through it; group or filter by them,
  never count or aggregate them.
- If the vocabulary cannot answer the question, set answerable=false and say why in Korean.
"""
# The path's lifecycle rule: STICKY and how this path writes entries.
LIFECYCLE = (
    STICKY
    + """
  On such a column, entries are the rows holding it whose entity has no row of the day
  before holding it: FILTER NOT EXISTS on that row, its day written as the partition writes days.
"""
)
# The prompt of a project whose knowledge shows no `dynamics`: without the lifecycle rule.
SYSTEM = SYSTEM_ALL.replace(LIFECYCLE, "", 1).replace(DEFAULTED, "", 1)


def system_for(snapshot: KnowledgeSnapshot) -> str:
    """The rules the writer is sent for this knowledge: the lifecycle rule only where a
    column shows `dynamics`, the default filter's only where a term is marked one."""
    sent = SYSTEM_ALL if shows_dynamics(snapshot) else SYSTEM_ALL.replace(LIFECYCLE, "", 1)
    if not any(t.default_filter for t in snapshot.terms):
        sent = sent.replace(DEFAULTED, "", 1)
    return sent


class SparqlAnswer(BaseModel):
    # Its reason before its verdict: written first, the verdict is the reason's (put
    # first, `answerable` was false in answers whose reason went on to answer, SPARQL and
    # all).
    reason: str = Field(default="", description="답할 수 없거나 가정한 것이 있으면 한국어로")
    # Said on the field it is written by: the measured contradiction was a reason that
    # answered under answerable=false, a period the data held in part.
    answerable: bool = Field(
        description=(
            "sparql이 질문에 답하면 true입니다(데이터가 기간의 일부만 덮어도 true). 답할 수 "
            "없을 때만 false이고, 그때 sparql은 비웁니다"
        )
    )
    sparql: str = Field(default="", description="SPARQL 1.1 SELECT 하나")
    time_axis: str | None = Field(
        default=None,
        description=(
            "host 기본 최신 시간 window 요청에만 사용: native DATE/TIMESTAMP 속성에 "
            "직접 연결되고 모든 그룹키를 출력하는 단순 GROUP BY의 정확한 출력 변수(? 제외). "
            "계산/문자열 그룹, subselect, HAVING, 복잡한 시계열은 null이고 SPARQL에서 정렬. "
            "날짜 범주나 기간 필터만 있는 경우도 null"
        ),
    )


def _named(snapshot: KnowledgeSnapshot) -> set[tuple[str, str]]:
    """(table, column) of every column a metric or a term shown names: the model needs
    its property whatever the column's role."""
    named: set[tuple[str, str]] = set()
    for m in snapshot.metrics:
        if m.status == "valid":
            used = [m.target_column, m.time_column, *(f.column for f in m.filters)]
            named |= {(m.table, c) for c in used if c}
    named |= {(r.table, r.column) for t in snapshot.terms for r in t.refers if r.table and r.column}
    return named


def _value_type(table: TableKnowledge, column: ColumnKnowledge) -> str:
    """How a value of the column is written in SPARQL: a number, a DATE (typed), or text;
    a text date with an example of how it writes its days, where that was measured."""
    kind = column.type.lower()
    if kind.startswith(_NUMERIC_TYPES):
        return "number"
    if kind.startswith("date"):
        return "xsd:date"
    if kind.startswith("timestamp"):
        return "xsd:dateTime"
    form = date_form(table, column)
    if form and form != "iso_or_compact":
        return f"text date like {_example(table, column)!r}"
    return "text"


def vocabulary(snapshot: KnowledgeSnapshot) -> dict[str, Any]:
    """What the mapping holds, as the model reads it: the tables mapped (a table whose
    rows no counted key names is not, knowledge/ontop_rows.py), their joins to each other,
    the metrics and terms over them. The rows the rules leave out are out of the mapping
    already, whoever asks: a rule the person may not see is applied, and not named."""
    offered = {t.id for t in mapped_tables(snapshot)}
    named = _named(snapshot)
    tables = []
    shown_labels = table_labels(snapshot)  # alike labels told apart (labels.py)
    for table in snapshot.tables:
        if table.id not in offered:
            continue
        joins = [
            {
                "property": str(join_property(snapshot, j.id)),
                "to": str(table_class(snapshot, j.parent_table)),
            }
            for j in mapped_joins(snapshot)
            if j.child_table == table.id
        ]
        # Into a table the mapping cannot hold: what the join reads of it, for the rows
        # joined, never a class to count.
        joins += [
            {
                "property": str(join_property(snapshot, j.id)),
                "to_unmapped": shown_labels.get(j.parent_table, j.parent_table),
                "reads": [
                    {
                        "property": str(column_property(snapshot, j.parent_table, c.name)),
                        "label": c.label,
                        "type": _value_type(snapshot.table(j.parent_table), c),
                    }
                    for c in snapshot.table(j.parent_table).columns
                    if c.role != "other"
                ],
            }
            for j in via_joins(snapshot)
            if j.child_table == table.id
        ]
        tables.append(
            {
                "table": table.id,
                "class": str(table_class(snapshot, table.id)),
                "label": shown_labels[table.id],
                "role": table.role,
                **shown_availability(snapshot, table.id),
                **(
                    {"partition": table.temporal_partition_keys[0], "newest": latest}
                    if table.temporal_partition_keys
                    and (latest := table.latest_partition.get(table.temporal_partition_keys[0]))
                    else {}
                ),
                "columns": [
                    {
                        "property": str(column_property(snapshot, table.id, c.name)),
                        "label": c.label,
                        "type": _value_type(table, c),
                        **description_shown(snapshot, table, c),
                        **({"values": c.values} if c.values else {}),
                        **({"dynamics": shown} if (shown := dynamics_shown(c)) else {}),
                    }
                    for c in table.columns
                    if c.role != "other" or (table.id, c.name) in named
                ],
                **({"joins": joins} if joins else {}),
            }
        )
    # What a metric counts in time, beside those whose label names several things.
    counts = catalog_counts(snapshot)
    defined = catalog_marks(snapshot, lambda m: f"{m.label} ({m.table})")
    metrics = [
        {
            "label": m.label,
            "synonyms": m.synonyms,
            "table": m.table,
            "aggregation": m.aggregation,
            "column": m.target_column,
            "filters": [f"{f.column} {f.op} {f.value}" for f in m.filters],
            **({"counts": counts[m.id]} if m.id in counts else {}),
            **defined.get(m.id, {}),
        }
        for m in snapshot.metrics
        if m.status == "valid" and m.table in offered
    ]
    terms = [
        {
            "term": t.term,
            "meaning": t.meaning,
            # The asker's scope, required where the question names no other (SYSTEM).
            **({"default_filter": True} if t.default_filter else {}),
            "refers": [
                {
                    **({"class": str(table_class(snapshot, r.table))} if r.table else {}),
                    **(
                        {"property": str(column_property(snapshot, r.table, r.column))}
                        if r.table and r.column
                        else {}
                    ),
                    **({"values": r.values} if r.values else {}),
                }
                for r in t.refers
                if r.table is None or r.table in offered
            ],
        }
        for t in snapshot.terms
    ]
    # What the graph cannot hold (no counted key names one of its rows): named, so a
    # question about it is refused and passed on, not answered from another table.
    unmapped = [
        {
            "table": t.id,
            "label": t.label,
            "metrics": [
                m.label for m in snapshot.metrics if m.table == t.id and m.status == "valid"
            ],
        }
        for t in snapshot.tables
        if t.id not in offered
    ]
    return {
        **catalog_context(snapshot),
        "terms": terms,
        "tables": tables,
        "metrics": metrics,
        **({"unmapped": unmapped} if unmapped else {}),
    }


# rdflib's SPARQL parser (pyparsing) is not safe across threads: parsed at once in a
# fresh process, 88 SPARQL queries of 88 failed ("Param.postParse2() missing ..."),
# none one at a time. An evaluation asks its cases in threads.
_PARSING = threading.Lock()


def parse(sparql: str) -> Any:
    """The SPARQL parsed, or the parser's error; one parse at a time."""
    with _PARSING:
        return prepareQuery(sparql)


def same_query_structure(left: str, right: str) -> bool:
    """Compare the existing parser's complete structure for metadata-only repair.

    CompValue's dictionary equality omits its node name: SUM and COUNT can have
    equal dictionaries. Include that name and RDF term types, not just their keys.
    Unknown parser values fail closed rather than being reduced to display text.
    """

    def frozen(value: Any) -> Any:
        if isinstance(value, CompValue):
            return ("node", value.name, tuple((key, frozen(item)) for key, item in value.items()))
        if isinstance(value, Identifier):
            return ("rdf", type(value).__name__, value.n3())
        if isinstance(value, dict):
            return ("dict", tuple((key, frozen(item)) for key, item in value.items()))
        if isinstance(value, list | tuple):
            return ("sequence", tuple(frozen(item) for item in value))
        if isinstance(value, set | frozenset):
            return ("set", tuple(sorted((frozen(item) for item in value), key=repr)))
        if value is None or type(value) in {str, bool, int, float}:
            return ("atom", type(value).__name__, value)
        raise ValueError("unknown SPARQL structure")

    try:
        return bool(frozen(parse(left).algebra) == frozen(parse(right).algebra))
    except Exception:
        return False


def tool_spec() -> dict[str, Any]:
    schema = SparqlAnswer.model_json_schema()
    schema.pop("title", None)
    return {
        "toolSpec": {
            "name": "record_sparql",
            "description": "Record the SPARQL query, or why the question cannot be answered.",
            "inputSchema": {"json": schema},
        }
    }


def fitted_vocabulary(snapshot: KnowledgeSnapshot) -> Fitted:
    """The VOCABULARY block the model is sent: cut toward the target when past it."""
    return fit(
        "sparql",
        snapshot,
        lambda shown, taken: "VOCABULARY " + json.dumps(vocabulary(shown), ensure_ascii=False),
        system_for(snapshot) + BLOCK["text"] + json.dumps(tool_spec(), ensure_ascii=False),
        kinds=tuple(k for k in TRIM_ORDER if k != "alike"),
    )


# An answer said answerable with no SPARQL (twice: asked again once, as such), one cut off
# at the output limit, and SPARQL sent back for repair that came back as wrong.
EMPTY_ANSWER = "sparql.empty_answer"
CONTRADICTORY = "sparql.contradictory"
CUT_OFF = "sparql.cut_off"
REPAIR_FAILED = "sparql.repair_failed"

# What a count of rows the rows do not count one by one is sent back with.
_ROWS = "행 수를 셉니다. 질문이 세는 것이 행이 아니라면 그 id로 세세요:\n"

# What the model is told of an answerable answer with no SPARQL: what is missing, and the
# two ways out of it.
_EMPTY = (
    "answerable이 true인데 sparql이 비어 있습니다. 답할 수 있으면 sparql에 SELECT 하나를 "
    "쓰고, 답할 수 없으면 answerable을 false로 두고 reason에 이유를 쓰세요."
)
# And of SPARQL written under answerable=false: the two ways out of that.
_CONTRADICTORY = (
    "answerable이 false인데 sparql을 썼습니다. 답할 수 있으면 answerable을 true로 두고, "
    "답할 수 없으면 sparql을 비우고 reason에 이유를 쓰세요."
)


def to_sparql(
    question: str,
    snapshot: KnowledgeSnapshot,
    client: Any,
    model_id: str,
    today: date,
    *,
    fitted: Fitted | None = None,
    periods: tuple[StatedPeriod, ...] = (),
    repair: tuple[str, str] | None = None,
) -> tuple[SparqlAnswer, dict[str, int]]:
    """One model call; what it writes goes back once with what is wrong: SPARQL that
    does not parse, values not written as their columns hold them, no SPARQL for an
    answer it says it can give, or SPARQL for one it says it cannot. The same wrong twice
    is refused by its code; so is an answer cut off at the output limit, never asked
    again.
    `fitted`: the vocabulary, fitted already (fitted_vocabulary). `periods`: the
    question's relative periods with the days code found (path.StatedPeriod). `repair`:
    SPARQL written before and what its SQL was found to miss (the default filter the
    path requires: application/questions/paths.py), told as the turn it answers."""
    from core.query.alike_tables import selection_payload
    from core.query.partitioned_scope import payload as partitioned_payload

    shown = fitted or fitted_vocabulary(snapshot)
    messages: list[dict[str, Any]] = [
        {
            "role": "user",
            "content": [
                {
                    "text": json.dumps(
                        {
                            "today": today.isoformat(),
                            "question": question,
                            **selection_payload(snapshot),
                            **partitioned_payload(snapshot),
                            **({"periods": [p.payload() for p in periods]} if periods else {}),
                        },
                        ensure_ascii=False,
                    )
                }
            ],
        }
    ]
    if repair is not None:
        before, missed = repair
        messages += [
            {"role": "assistant", "content": [{"text": before.strip() or "(빈 SPARQL)"}]},
            {"role": "user", "content": [{"text": f"{missed}\n고쳐서 다시 답하세요."}]},
        ]
    tokens: dict[str, int] = {}
    said = ""
    for _ in range(2):
        written, used, cut = _write(shown, system_for(snapshot), client, model_id, messages)
        tokens = {k: tokens.get(k, 0) + v for k, v in used.items()}
        if cut:
            return SparqlAnswer(
                answerable=False, reason=f"[{CUT_OFF}] 모델의 답이 출력 한도에서 잘렸습니다."
            ), tokens
        if not written.answerable and not written.sparql.strip():
            return written, tokens
        if not written.answerable:
            if said == _CONTRADICTORY:
                why = f": {written.reason}" if written.reason.strip() else ""
                return SparqlAnswer(
                    answerable=False,
                    reason=f"[{CONTRADICTORY}] 답할 수 없다면서 SPARQL을 썼습니다{why}"[:500],
                ), tokens
            said = _CONTRADICTORY
        elif not written.sparql.strip():
            if said == _EMPTY:
                why = f": {written.reason}" if written.reason.strip() else ""
                return SparqlAnswer(
                    answerable=False,
                    reason=f"[{EMPTY_ANSWER}] 답할 수 있다면서 SPARQL을 쓰지 않았습니다{why}"[:500],
                ), tokens
            said = _EMPTY
        else:
            try:
                parse(written.sparql)
            except Exception as error:  # the parser raises several kinds
                said = f"SPARQL 문법 오류: {error}"
            else:
                # A value not written as its column holds them compares with nothing, or
                # leaves a day out: sent back, with how the column writes its values.
                wrong = [
                    *classes_as_properties(snapshot, written.sparql),
                    *literal_mismatches(snapshot, written.sparql),
                ]
                if wrong:
                    said = "값의 형식이 컬럼과 맞지 않습니다:\n" + "\n".join(
                        f"- {w}" for w in wrong
                    )
                elif counts := rows_counted(snapshot, written.sparql):
                    # Rows counted where a row is not one of what its metric counts: once.
                    if said.startswith(_ROWS):
                        return written, tokens
                    said = _ROWS + "\n".join(f"- {c}" for c in counts)
                else:
                    return written, tokens
        messages += [
            # Its turn as it answered; never an empty block (Bedrock refuses one).
            {"role": "assistant", "content": [{"text": written.sparql.strip() or "(빈 SPARQL)"}]},
            {"role": "user", "content": [{"text": f"{said}\n고쳐서 다시 답하세요."}]},
        ]
    return SparqlAnswer(
        answerable=False,
        reason=f"[{REPAIR_FAILED}] SPARQL을 고쳐 달라는 요청이 반복됐습니다: {said}"[:500],
    ), tokens


def _write(
    fitted: Fitted,
    system: str,
    client: Any,
    model_id: str,
    messages: list[dict[str, Any]],
) -> tuple[SparqlAnswer, dict[str, int], bool]:
    """The model's answer, its tokens, and whether it was cut off at the output limit."""
    response = converse_within(
        client,
        "sparql",
        modelId=model_id,
        system=[
            {"text": system},
            BLOCK,
            *fitted.blocks(),
        ],
        messages=messages,
        toolConfig={"tools": [tool_spec()], "toolChoice": {"tool": {"name": "record_sparql"}}},
        # No sampling setting: the model refuses `temperature` (phase 3 measures what varies).
        inferenceConfig={"maxTokens": READING_ANSWER_TOKENS},
    )
    usage = response.get("usage", {})
    tokens = tokens_of(usage)
    if response.get("stopReason") == "max_tokens":
        return SparqlAnswer(answerable=False), tokens, True
    blocks = response["output"]["message"]["content"]
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    if tool is None:
        return (
            SparqlAnswer(answerable=False, reason="모델이 SPARQL을 쓰지 않았습니다."),
            tokens,
            False,
        )
    return SparqlAnswer.model_validate(tool["input"]), tokens, False


_COUNTED_ROW = re.compile(r"\bCOUNT\s*\(\s*(?:DISTINCT\s+)?(\?\w+|\*)\s*\)", re.IGNORECASE)
_SUBJECT = re.compile(r"(\?\w+)\s+(?:a\s+)?<([^>]+)>")


def rows_counted(snapshot: KnowledgeSnapshot, sparql: str) -> list[str]:
    """A count of rows (COUNT of a row's variable, or *) of a table whose rows repeat what
    one of its metrics counts (knowledge/counted.py): said so the writer counts that
    thing by its id, as the metric does, if that is what the question counts."""
    counted = {m.group(1) for m in _COUNTED_ROW.finditer(sparql)}
    if not counted:
        return []
    owner = {
        str(column_property(snapshot, t.id, c.name)): t for t in snapshot.tables for c in t.columns
    } | {str(table_class(snapshot, t.id)): t for t in snapshot.tables}
    rows: dict[str, TableKnowledge] = {}
    for var, iri in _SUBJECT.findall(sparql):
        if iri in owner:
            rows.setdefault(var, owner[iri])
    tables = [rows[v] for v in counted if v in rows] or (
        list({t.id: t for t in rows.values()}.values()) if "*" in counted else []
    )
    said = []
    for table in tables:
        for metric in snapshot.metrics:
            if metric.table != table.id or metric.status != "valid":
                continue
            found = counted_entity(table, metric)
            if metric.aggregation == "count_distinct" and found.standing in ("key_part", "not_key"):
                said.append(
                    f"{table.label or table.name}의 행 수를 셉니다. 이 테이블의 행은 "
                    f"{found.column}마다 하나가 아닙니다(키 {', '.join(found.key)}). 질문이 "
                    f"{found.column}의 것을 센다면 지표 '{metric.label}'처럼 "
                    f"COUNT(DISTINCT ?{found.column})로 세세요."
                )
                break
    return said


class Unreadable(ValueError):
    """SPARQL whose algebra could not be read for a check: the check fails closed."""


def _nodes(node: Any) -> Iterator[CompValue]:
    """Every algebra node under `node`, itself first."""
    if isinstance(node, CompValue):
        yield node
        for key, value in node.items():
            if not key.startswith("_"):
                yield from _nodes(value)
    elif isinstance(node, list | tuple):
        for value in node:
            yield from _nodes(value)


def _variables(node: Any) -> set[Variable]:
    """The variables an expression reads, through casts, functions and arithmetic."""
    if isinstance(node, Variable):
        return {node}
    if isinstance(node, CompValue):
        return set().union(
            *(_variables(v) for k, v in node.items() if not k.startswith("_") and k != "res")
        )
    if isinstance(node, list | tuple):
        return set().union(*(_variables(v) for v in node))
    return set()


# A metric's aggregation as the SPARQL aggregate computing it (a count, distinct or not,
# is one: which the model writes for a count is not what the check turns on).
_COMPUTED = {"sum": "SUM", "avg": "AVG", "min": "MIN", "max": "MAX"}
_COUNTS = {"count", "count_distinct"}


# The figures of a QuerySpec that relate each row to others: none is an aggregate of a
# row's own values, so SPARQL (no window functions) writes each as a subquery joined on
# a comparison of two variables (a running total: the periods up to this one).
_RELATING = ("running_total", "moving_average", "previous", "change_rate")


def missing_constructs(spec: QuerySpec | None, sparql: str) -> list[str]:
    """What the question, as the QuerySpec read it, asks that relates rows to each other
    (a running total, a moving average, the previous period's value or a change over it,
    the top n in each group), when the SPARQL compares no two variables anywhere; and a
    breakdown the SPARQL answers in one row (no GROUP BY, figures side by side): it
    cannot compute such a figure, and computes another under its label. Empty when
    nothing of the kind is asked, or the question was not read. Unreadable when the
    algebra cannot be read: the check fails closed.

    A coarse first wall: comparing two variables is necessary for such a figure, not
    sufficient. SPARQL with an unrelated comparison (a date range) that still lacks the
    running total or the per-group limit passes (backlog: a signature per construct)."""
    if spec is None:
        return []
    wanted = [
        m.derive.op
        for m in spec.measures
        if m.derive is not None
        and m.derive.op in _RELATING
        and not (m.derive.op == "change_rate" and m.derive.other is not None)
    ]
    wanted += ["period_shift"] if any(m.period_shift for m in spec.measures) else []
    wanted += ["top_per_group"] if spec.top_per_group is not None else []
    if not wanted and not spec.dimensions:
        return []
    try:
        algebra = parse(sparql).algebra
    except Exception as error:  # the parser raises several kinds
        raise Unreadable(str(error)[:200]) from error
    relates = any(
        node.name == "RelationalExpression"
        and _variables(node.get("expr"))
        and _variables(node.get("other"))
        for node in _nodes(algebra)
    )
    missing = [] if relates else list(dict.fromkeys(wanted))
    # A question split by something answered in one row (its figures side by side).
    outer = next((n for n in _nodes(algebra) if n.name == "AggregateJoin"), None)
    if spec.dimensions and outer is not None and not (outer.get("p").get("expr") or []):
        missing.append("breakdown")
    return missing


# How each figure is said when SPARQL did not compute it.
_SAID = {
    "running_total": "누적 합계",
    "moving_average": "이동 평균",
    "previous": "직전 기간의 값",
    "change_rate": "직전 대비 증감률",
    "period_shift": "다른 기간의 같은 값",
    "top_per_group": "그룹마다 상위 n개",
    "breakdown": "나눠 본 그룹마다의 행",
}
CONSTRUCT_MISSING = "sparql.construct_missing"


def construct_refusal(spec: QuerySpec | None, sparql: str) -> str:
    """Why an answer the SPARQL gave is not the question's (missing_constructs, said),
    or empty. SPARQL that cannot be read for the check is not taken either."""
    try:
        missing = missing_constructs(spec, sparql)
    except Unreadable as error:
        return (
            f"[{CONSTRUCT_MISSING}] SPARQL을 읽지 못해 계산하는 값을 확인하지 못했습니다: {error}"
        )
    if not missing:
        return ""
    said = ", ".join(_SAID[m] for m in missing)
    return (
        f"[{CONSTRUCT_MISSING}] 질문은 {said}을(를) 묻는데 SPARQL은 행끼리 비교하지 않아 "
        "그 값을 계산하지 않습니다."
    )


UNGROUPED = "sparql.ungrouped"
PROJECTION_DROPPED = "ontop.projection_dropped"


def _algebra(sparql: str) -> Any:
    try:
        return parse(sparql).algebra
    except Exception as error:  # the parser raises several kinds
        raise Unreadable(str(error)[:200]) from error


def ungrouped(sparql: str) -> list[str]:
    """The variables an aggregate query's SELECT reads that its GROUP BY does not keep:
    the name of a SELECT expression grouped on (GROUP BY ?m for (SUBSTR(…) AS ?m)), a
    variable under an expression grouped without a name, a variable beside aggregates
    and no GROUP BY. SPARQL 1.1 allows none (GROUP BY (expr AS ?v) names the key), and
    Ontop fails on each."""
    found = []
    for node in _nodes(_algebra(sparql)):
        if node.name != "AggregateJoin":
            continue
        group = node.get("p")
        keys = {v for v in (group.get("expr") or []) if isinstance(v, Variable)}
        found += [
            str(a.get("vars"))
            for a in node.get("A") or []
            if a.name == "Aggregate_Sample" and a.get("vars") not in keys
        ]
    return list(dict.fromkeys(found))


_GROUP_BY = re.compile(r"\bGROUP\s+BY\b", re.IGNORECASE)
_NAMED_KEY = re.compile(r"\((.+?)\s+AS\s+\?(\w+)\s*\)", re.DOTALL)


def named_keys(sparql: str) -> str:
    """The SPARQL with each GROUP BY key the SELECT writes out again read by its name:
    SELECT (expr AS ?v) beside GROUP BY (expr AS ?v), or beside GROUP BY (expr) (named
    there too), is SELECT ?v; what SPARQL 1.1 asks, and all Ontop translates. Written
    exactly alike or left as it was."""
    at = _GROUP_BY.search(sparql)
    where = sparql.upper().find("WHERE")
    if at is None or where < 0 or where > at.start():
        return sparql
    head, body, grouped = sparql[:where], sparql[where : at.end()], sparql[at.end() :]
    for expression, name in _NAMED_KEY.findall(head):
        written = f"({expression} AS ?{name})"
        if written in grouped:
            head = head.replace(written, f"?{name}", 1)
        elif f"({expression})" in grouped:
            grouped = grouped.replace(f"({expression})", written, 1)
            head = head.replace(written, f"?{name}", 1)
    return head + body + grouped


def dropped_projection(sparql: str, sql: str) -> bool:
    """Whether the SQL Ontop wrote returns fewer columns than the SPARQL projects: a
    variable lost in translation (a breakdown's key, its GROUP BY with it), so the rows
    are another figure's. Not said when the SQL's top level is not one SELECT."""
    import sqlglot
    from sqlglot import exp

    projected = _algebra(sparql).get("PV") or []
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.ParseError:
        return False
    if not isinstance(tree, exp.Select) or any(isinstance(e, exp.Star) for e in tree.expressions):
        return False
    return len(tree.expressions) < len(projected)


def unmapped_namesakes(snapshot: KnowledgeSnapshot, sparql: str) -> list[str]:
    """The metrics the SPARQL computes whose name a metric of a table the mapping cannot
    hold has too: the question may mean that one, which this path cannot read, so it is
    not answered here but passed on. Read from the query's algebra: the aggregates, the
    columns their expressions reach (through BIND too) and the rows a count counts. A
    metric is computed when an aggregate of its kind reads its target column (any
    aggregate for a percentile), or, for a count of rows, counts its table's rows. A
    namesake only filtered on is not computed. Told so in the prompt, the model still
    answered from the namesake (3 runs of 3): it is checked on what it wrote.
    Unreadable when the algebra cannot be read: the check fails closed."""
    offered = {t.id for t in mapped_tables(snapshot)}
    names = {m.label for m in snapshot.metrics if m.status == "valid" and m.table not in offered}
    candidates = [
        m
        for m in snapshot.metrics
        if m.status == "valid" and m.table in offered and m.label in names
    ]
    if not candidates:
        return []
    try:
        algebra = parse(sparql).algebra
    except Exception as error:  # the parser raises several kinds
        raise Unreadable(str(error)[:200]) from error
    columns = {
        URIRef(str(column_property(snapshot, t.id, c.name))): (t.id, c.name)
        for t in snapshot.tables
        if t.id in offered
        for c in t.columns
    }
    classes = {URIRef(str(table_class(snapshot, t))): t for t in offered}
    reads: dict[Variable, set[tuple[str, str]]] = {}
    rows: dict[Variable, set[str]] = {}
    derived: dict[Variable, set[Variable]] = {}
    for node in _nodes(algebra):
        if node.name in ("BGP", "TriplesBlock"):
            for s, p, o in node["triples"]:
                if p == RDF.type and o in classes and isinstance(s, Variable):
                    rows.setdefault(s, set()).add(classes[o])
                elif p in columns:
                    table, column = columns[p]
                    if isinstance(s, Variable):
                        rows.setdefault(s, set()).add(table)
                    if isinstance(o, Variable):
                        reads.setdefault(o, set()).add((table, column))
                elif not isinstance(p, URIRef):
                    # A path or a variable: what the triple reads cannot be told.
                    raise Unreadable(f"a triple's predicate is not an IRI: {p}")
        elif node.name == "Extend":
            derived.setdefault(node["var"], set()).update(_variables(node["expr"]))

    def reach(found: set[Variable]) -> set[Variable]:
        while True:
            more = found | {w for v in found for w in derived.get(v, ())}
            if more == found:
                return found
            found = more

    computed: list[tuple[str, set[tuple[str, str]], set[str]]] = []
    for node in _nodes(algebra):
        if not node.name.startswith("Aggregate_") or node.name in (
            "Aggregate_Sample",
            "Aggregate_GroupConcat",
        ):
            continue
        kind = node.name.removeprefix("Aggregate_").upper()
        if node["vars"] == "*":
            counted = set().union(*rows.values()) if rows else set()
            computed.append((kind, set(), counted))
            continue
        found = reach(_variables(node["vars"]))
        computed.append(
            (
                kind,
                set().union(*(reads.get(v, set()) for v in found)),
                set().union(*(rows.get(v, set()) for v in found)),
            )
        )
    said = set()
    for m in candidates:
        for kind, read, counted in computed:
            target = (m.table, m.target_column)
            if m.target_column and target in read:
                wanted = "COUNT" if m.aggregation in _COUNTS else _COMPUTED.get(m.aggregation)
                if wanted is None or wanted == kind:
                    said.add(m.label)
            elif not m.target_column and kind == "COUNT" and m.table in counted:
                said.add(m.label)
    return sorted(said)


_NUMERIC_TYPES = (
    "tinyint",
    "smallint",
    "int",
    "integer",
    "bigint",
    "float",
    "real",
    "double",
    "decimal",
)
_DATE_XSD = {XSD.date, XSD.dateTime}
_NUMERIC_XSD = {XSD.integer, XSD.decimal, XSD.double, XSD.float, XSD.int, XSD.long}
# A text date written as one of the column's forms (knowledge/sql.py date_form).
_LITERAL_FORMS = {
    "iso_date": re.compile(r"^\d{4}-\d{2}-\d{2}$"),
    "iso_time": re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}(:\d{2})?$"),
    "compact_date": re.compile(r"^\d{8}$"),
    "compact_time": re.compile(r"^\d{14}$"),
}
# A day alone bounds a time of that day from below (>=) or above (<) and nothing else:
# "<= 2026-07-31" leaves out 2026-07-31 13:00, "= 2026-07-01" matches no time.
_DAY_OF_TIME = {"iso_time": "iso_date", "compact_time": "compact_date"}
_DAY_BOUNDS = {">=", "<"}
_T_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d")
_FLIP = {">=": "<=", "<=": ">=", ">": "<", "<": ">", "=": "=", "!=": "!="}


def _example(table: TableKnowledge, column: ColumnKnowledge) -> str:
    return table.latest_partition.get(column.name) or next(iter(column.values), "")


def classes_as_properties(snapshot: KnowledgeSnapshot, sparql: str) -> list[str]:
    """Table class IRIs the SPARQL writes as a property (?row <class> ?x): no triple has
    one, so Ontop proves the answer empty. Said so the model writes `?row a <class>`."""
    try:
        algebra = parse(sparql).algebra
    except Exception:  # the parser raises several kinds; the parse check says it
        return []
    classes = {URIRef(str(table_class(snapshot, t.id))): t.id for t in snapshot.tables}
    return [
        f"<{p}>은(는) 테이블의 클래스입니다. 속성이 아니라 `?row a <{p}>`로 쓰세요."
        for n in _nodes(algebra)
        if n.name in ("BGP", "TriplesBlock")
        for _, p, _ in n["triples"]
        if p in classes
    ]


def literal_mismatches(snapshot: KnowledgeSnapshot, sparql: str) -> list[str]:
    """Values the SPARQL compares a column with that are not written as the column holds
    them: text for a number column (?flag = "1"), a number for a text one, a plain string
    for a DATE (Ontop proves such a comparison empty), a text date of another form than
    the column's (2026-07-01T00:00:00 against 2026-07-01 13:00:00 leaves the first day
    out), or a day alone bounding a time other than from below or above. Each said so the
    model can write it again, with how the column writes its values. Read from the
    algebra: triple objects and FILTER comparisons of a column's variable."""
    try:
        algebra = parse(sparql).algebra
    except Exception:  # the parser raises several kinds; the parse check says it
        return []
    columns = {
        URIRef(str(column_property(snapshot, t.id, c.name))): (t, c)
        for t in snapshot.tables
        for c in t.columns
    }
    bound: dict[Variable, tuple[TableKnowledge, ColumnKnowledge]] = {}
    compared: list[tuple[TableKnowledge, ColumnKnowledge, str, Literal]] = []
    for node in _nodes(algebra):
        if node.name in ("BGP", "TriplesBlock"):
            for _, p, o in node["triples"]:
                if p in columns and isinstance(o, Variable):
                    bound[o] = columns[p]
                elif p in columns and isinstance(o, Literal):
                    compared.append((*columns[p], "=", o))
    for node in _nodes(algebra):
        if node.name != "RelationalExpression":
            continue
        left, op, right = node["expr"], node["op"], node["other"]
        values = right if isinstance(right, list) else [right]
        if isinstance(left, Variable) and left in bound:
            compared += [(*bound[left], op, v) for v in values if isinstance(v, Literal)]
        elif isinstance(right, Variable) and right in bound and isinstance(left, Literal):
            compared.append((*bound[right], _FLIP.get(op, op), left))
    said = []
    for table, column, op, value in compared:
        kind = column.type.lower()
        text = value.datatype in (None, XSD.string)
        example = _example(table, column)
        where = f"{column.name} {op} {value.n3()}"
        if kind.startswith(_NUMERIC_TYPES) and text:
            said.append(f"{where}: {column.name}은(는) 숫자 컬럼입니다. 따옴표 없이 숫자로 쓰세요.")
        elif not kind.startswith(_NUMERIC_TYPES) and value.datatype in _NUMERIC_XSD:
            said.append(f"{where}: {column.name}은(는) 문자 컬럼입니다. 따옴표로 쓰세요.")
        elif not kind.startswith(("date", "timestamp")) and value.datatype in _DATE_XSD:
            said.append(
                f"{where}: {column.name}은(는) 문자로 쓰인 날짜입니다. 타입 없이 "
                f"{_example(table, column)!r}처럼 따옴표로만 쓰세요."
            )
        elif kind.startswith("date") and text:
            said.append(
                f'{where}: {column.name}은(는) DATE입니다. "2026-07-01"^^xsd:date처럼 쓰세요.'
            )
        elif text and date_form(table, column) == "iso_or_compact":
            # Its form not measured. A time written with "T" matches no text a warehouse
            # writes with a space (the first day of 2026-07-01T00:00:00 left out); a day
            # alone bounds a time only from below or above; otherwise it cannot be told.
            literal = str(value)
            day_only = bool(
                _LITERAL_FORMS["iso_date"].match(literal)
                or _LITERAL_FORMS["compact_date"].match(literal)
            )
            if _T_TIME.match(literal) or (day_only and op not in _DAY_BOUNDS):
                said.append(
                    f"{where}: {column.name}의 날짜 형식은 측정되지 않았습니다. 날짜만 쓰고 "
                    '>= 와 < 로 거르세요(예: ?d >= "2026-07-01" && ?d < "2026-08-01").'
                )
        elif text and (form := date_form(table, column)) in _LITERAL_FORMS:
            literal = str(value)
            if _LITERAL_FORMS[form].match(literal):
                continue
            day = _DAY_OF_TIME.get(form)
            if day and _LITERAL_FORMS[day].match(literal) and op in _DAY_BOUNDS:
                continue
            said.append(
                f"{where}: {column.name}의 값은 {example!r}처럼 쓰여 있습니다. 같은 모양으로 쓰세요"
                + (" (날짜만으로는 >= 와 < 로만 거릅니다)" if day else "")
                + "."
            )
    return said


def aggregates_through_unmapped(snapshot: KnowledgeSnapshot, sparql: str) -> list[str]:
    """The tables the mapping cannot hold whose rows, reached through a join, an
    aggregate of the SPARQL counts or adds up: such a row stands for the rows joined to
    it, not for the table's own ("codes used by sales" read as "codes there are"), so it
    is not answered here. Grouping and filtering by what the join reads is. The cost: a
    sum or average of such a table's own number through a join is refused as well.
    Unreadable when the algebra cannot be read."""
    vias = {URIRef(str(join_property(snapshot, j.id))): j.parent_table for j in via_joins(snapshot)}
    if not vias:
        return []
    try:
        algebra = parse(sparql).algebra
    except Exception as error:  # the parser raises several kinds
        raise Unreadable(str(error)[:200]) from error
    reached: dict[Any, str] = {}
    triples = [
        t for n in _nodes(algebra) if n.name in ("BGP", "TriplesBlock") for t in n["triples"]
    ]
    for _, p, o in triples:
        if p in vias and isinstance(o, Variable):
            reached[o] = vias[p]
    for subject, _, o in triples:
        if subject in reached and isinstance(o, Variable):
            reached.setdefault(o, reached[subject])
    derived: dict[Variable, set[Variable]] = {}
    for node in _nodes(algebra):
        if node.name == "Extend":
            derived.setdefault(node["var"], set()).update(_variables(node["expr"]))
    said: set[str] = set()
    for node in _nodes(algebra):
        if not node.name.startswith("Aggregate_") or node.name in (
            "Aggregate_Sample",
            "Aggregate_GroupConcat",
        ):
            continue
        found = _variables(node["vars"]) if node["vars"] != "*" else set()
        todo = list(found)
        while todo:
            for w in derived.get(todo.pop(), ()):
                if w not in found:
                    found.add(w)
                    todo.append(w)
        said |= {reached[v] for v in found if v in reached}
    return sorted(said)


_RANGE_OPS = {"=", "<", "<=", ">", ">="}


def _conjuncts(expr: Any) -> list[Any]:
    """The comparisons a FILTER's expression holds for every row it keeps: its top-level
    && terms that are a comparison of a variable with a value (IN: with each value)."""
    if isinstance(expr, CompValue) and expr.name == "ConditionalAndExpression":
        return [c for e in (expr["expr"], *expr["other"]) for c in _conjuncts(e)]
    if isinstance(expr, CompValue) and expr.name == "RelationalExpression":
        left, op, right = expr["expr"], expr["op"], expr["other"]
        if op == "IN" and isinstance(left, Variable) and isinstance(right, list):
            values = [str(v) for v in right if isinstance(v, Literal)]
            if values and len(values) == len(right):
                return [(left, ">=", min(values)), (left, "<=", max(values))]
            return []
        if op not in _RANGE_OPS:
            return []
        if isinstance(left, Variable) and isinstance(right, Literal):
            return [(left, op, str(right))]
        if isinstance(right, Variable) and isinstance(left, Literal):
            return [(right, _FLIP[op], str(left))]
    return []


def _occurrences(node: Any, held: tuple, found: list, root: bool = True) -> None:
    """Each triple pattern block, with the comparisons that hold for every row it gives:
    those of the FILTERs over it, not through an OPTIONAL's or a MINUS's other side, a
    FILTER's own expression (NOT EXISTS) or another subquery."""
    if isinstance(node, list | tuple):
        for value in node:
            _occurrences(value, held, found, root)
        return
    if not isinstance(node, CompValue):
        return
    name = node.name
    if name in ("BGP", "TriplesBlock"):
        found.append((node["triples"], held))
    elif name == "Filter":
        _occurrences(node["p"], (*held, *_conjuncts(node["expr"])), found, root)
        _occurrences(node["expr"], (), found, root)
    elif name in ("LeftJoin", "Minus"):
        _occurrences(node["p1"], held, found, root)
        _occurrences(node["p2"], (), found, root)
    elif name == "ToMultiSet" or (name == "Project" and not root):
        _occurrences(node["p"], (), found, False)
    else:
        for key, value in node.items():
            if not key.startswith("_"):
                _occurrences(value, held, found, root and name != "Project")


def asked_periods(snapshot: KnowledgeSnapshot, sparql: str) -> dict[str, TableAsk]:
    """Each dated table the SPARQL reads (a temporal partition, or a date column), with
    what it asks of its days; read from the algebra. Unreadable when it cannot be read."""
    try:
        algebra = parse(sparql).algebra
    except Exception as error:  # the parser raises several kinds
        raise Unreadable(str(error)[:200]) from error
    dated = {
        t.id: {c.name for c in t.columns if is_time(c)} | set(t.temporal_partition_keys)
        for t in mapped_tables(snapshot)
    }
    dated = {t: cs for t, cs in dated.items() if cs}
    by_property = {
        URIRef(str(column_property(snapshot, t.id, c.name))): (t.id, c.name)
        for t in mapped_tables(snapshot)
        if t.id in dated
        for c in t.columns
    }
    classes = {URIRef(str(table_class(snapshot, t))): t for t in dated}
    joins = {URIRef(str(join_property(snapshot, j.id))) for j in mapped_joins(snapshot)}
    found: list = []
    _occurrences(algebra, (), found)
    asked: dict[str, list[tuple | None]] = {}
    bound: dict[Variable, tuple[str, str]] = {}
    subjects: dict[str, set[Any]] = {}
    joined: set[Any] = set()
    for triples, held in found:
        here: dict[str, list[tuple[str, str, str]]] = {}
        days: dict[Variable, tuple[str, str]] = {}
        for subject, p, o in triples:
            if p in joins:
                joined.add(o)
            if p == RDF.type and o in classes:
                here.setdefault(classes[o], [])
                subjects.setdefault(classes[o], set()).add(subject)
            elif p in by_property:
                table, column = by_property[p]
                here.setdefault(table, [])
                subjects.setdefault(table, set()).add(subject)
                if column in dated[table]:
                    if isinstance(o, Variable):
                        days[o] = bound[o] = (table, column)
                    elif isinstance(o, Literal):
                        here[table].append((column, "=", str(o)))
        for var, op, value in held:
            if var in days:
                table, column = days[var]
                here[table].append((column, op, value))
        for table, bounds in here.items():
            asked.setdefault(table, []).append(tuple(bounds) or None)
    derived: dict[Variable, set[Variable]] = {}
    grouped: set[Variable] = set()
    filtered: set[Variable] = set()
    for node in _nodes(algebra):
        if node.name == "Extend":
            derived.setdefault(node["var"], set()).update(_variables(node["expr"]))
        elif node.name == "Group" and node.get("expr"):
            grouped |= _variables(node["expr"])
        elif node.name in ("Filter", "LeftJoin") and node.get("expr") is not None:
            filtered |= _variables(node["expr"])
    reached, todo = set(grouped), list(grouped)
    while todo:
        for w in derived.get(todo.pop(), ()):
            if w not in reached:
                reached.add(w)
                todo.append(w)
    grains: dict[str, set[str]] = {}
    for v in reached:
        if v in bound:
            grains.setdefault(bound[v][0], set()).add(bound[v][1])
    # A table read in more than one place is bounded only where each place is, alike.
    # (The union of the places' bounds would be safe too and prune more; no live
    # question has needed it.)
    widened = set(filtered)
    for var, made in derived.items():
        if var in filtered:
            widened |= made
    compared = {bound[v][0] for v in widened if v in bound} | {
        t for t, found_ in asked.items() if any(f for f in found_)
    }
    return {
        t: TableAsk(
            t,
            found_[0] if len(set(found_)) == 1 else None,
            tuple(sorted(grains.get(t, ()))),
            t in compared,
            bool(subjects.get(t, set()) & joined),
        )
        for t, found_ in sorted(asked.items())
    }


def rule_notes(snapshot: KnowledgeSnapshot, tables: Iterable[TableKnowledge]) -> list[str]:
    """What an answer reading `tables`' rows views left out, in words, each said once."""
    return list(dict.fromkeys(texts(rules_said(snapshot, tables))))


def rules_said(snapshot: KnowledgeSnapshot, tables: Iterable[TableKnowledge]) -> list[Note]:
    """What an answer reading `tables`' rows views left out, as the compiler says it: each
    rule the person may see, and that one they may not was applied."""
    said: list[Note] = []

    def add(one: Note) -> None:
        if one not in said:
            said.append(one)

    for table in tables:
        rules = row_rules(snapshot, table)
        for c, hidden in rules.own:
            if not hidden:
                add(
                    note(
                        "rows.excluded",
                        column=c.label or c.name,
                        value=c.excludes_rows_when,
                        table_id=table.id,
                        column_id=c.name,
                    )
                )
        for inherited in rules.inherited:
            if inherited.hidden:
                continue
            for parent in inherited.marks:
                rule = ", ".join(
                    f"{c.label or c.name} = {c.excludes_rows_when}" for c in entity_rules(parent)
                )
                add(
                    note(
                        "rows.inherited",
                        table=parent.label or parent.name,
                        rule=rule,
                        table_id=parent.id,
                    )
                )
        if rules.hidden:
            add(note("rows.hidden_rule"))
    return said


class TranslationError(ValueError):
    pass


_NATIVE = re.compile(r"^\s*NATIVE \[.*\]\s*$")


def native_head(reformulation: str) -> str:
    """Ontop's reformulation above its SQL: the query's answer variables, the CONSTRUCT
    that makes each from the native columns, and the NATIVE node naming those columns
    (Ontop's own mapping of the SQL's columns to the SPARQL's variables)."""
    lines = reformulation.splitlines()
    starts = [i for i, line in enumerate(lines) if _NATIVE.match(line)]
    return "\n".join(lines[: starts[0] + 1] if len(starts) == 1 else lines).strip()


def native_sql(reformulation: str) -> str:
    """The SQL of Ontop's reformulation: what follows its one NATIVE node."""
    lines = reformulation.splitlines()
    starts = [i for i, line in enumerate(lines) if _NATIVE.match(line)]
    if not starts and "EMPTY" in reformulation:
        return ""  # Ontop proved the answer empty: nothing to run
    if len(starts) != 1:
        raise TranslationError(f"Ontop이 SQL 하나로 번역하지 못했습니다 (NATIVE {len(starts)}개).")
    return "\n".join(lines[starts[0] + 1 :]).strip()
