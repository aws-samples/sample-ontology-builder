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
from functools import partial
from itertools import batched
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field, PrivateAttr, ValidationError
from pydantic.json_schema import SkipJsonSchema
from rdflib import RDF, Literal, URIRef, Variable
from rdflib.namespace import XSD
from rdflib.plugins.sparql import prepareQuery
from rdflib.plugins.sparql.algebra import translatePath, traverse
from rdflib.plugins.sparql.parserutils import CompValue
from rdflib.term import Identifier

from core.bedrock import READING_ANSWER_TOKENS
from core.knowledge.counted import counted_entity
from core.knowledge.definitions import catalog_marks
from core.knowledge.labels import table_labels
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.ontop_rows import TableAsk, mapped_joins, mapped_tables, via_joins
from core.knowledge.rdf import column_property, join_property, table_class
from core.knowledge.semantics import (
    catalog_counts,
    dynamics_shown,
    fills_shown,
    shows_dynamics,
)
from core.knowledge.sql import date_form, entity_rules, is_time, row_rules
from core.prompts import text, without
from core.query.asked_outputs import (
    OUTPUTS_FIELD,
    UNSHOWN_SAID,
    AskedOutput,
    sent_back,
    unshown,
)
from core.query.asked_words import IN_READER_LANGUAGE, reader_payload
from core.query.call_ended import CUT_OFF as CUT
from core.query.call_ended import called, ended
from core.query.chosen_call import one_call
from core.query.context import converse_within
from core.query.data_availability import shown_availability
from core.query.document_pairs import how_counted
from core.query.execution_trace import mark
from core.query.grounding import catalog_context
from core.query.headings import HEADINGS_FIELD
from core.query.knowledge_use import given as knowledge_given
from core.query.lean import with_refused_fields
from core.query.notes import Note, note, texts
from core.query.path import UNDEFINED_FIELD, StatedPeriod, Undefined
from core.query.prompt_aliases import Aliases, graph_aliases
from core.query.prompt_knowledge import description_shown
from core.query.restricting_words import RESTRICTING_FIELD, Restricting
from core.query.rules_unheld import RULES_UNHELD_FIELD, as_listed
from core.query.rules_unheld import asked_of as asks_rules_unheld
from core.query.said import SAID_FIELD, Said
from core.query.tooluse import decoded
from core.query.trim import TRIM_ORDER, Fitted, fit
from core.query.untold_values import Given, given
from core.sqltree import UNREAD
from core.stopping import answered_after
from core.untrusted import BLOCK

if TYPE_CHECKING:
    from core.query.spec import QuerySpec


def system_all() -> str:
    """Every rule the writer may be sent. Two are this path's alone. How a thing a table's
    rows repeat is counted (query/sparql/counted): Direct was told it too and measured
    worse for it (it joined the code dictionary and grouped by the code's name), and no
    row miscount of Direct's was ever measured. The rule of a person's default filter
    (query/sparql/defaulted), sent only to knowledge that marks one (a project with none
    is sent the prompt as it was): with it, nearly every SPARQL reading the table held the
    default, none without it."""
    return text("query/sparql/system-all")


def system() -> str:
    """The prompt of a project whose knowledge shows no `dynamics` and marks no default, for
    a question no document states a rule of."""
    return without(
        "query/sparql/system-all",
        "query/sparql/lifecycle",
        "query/sparql/defaulted",
        "query/semantics/document-rules",
    )


def system_for(snapshot: KnowledgeSnapshot) -> str:
    """The rules the writer is sent for this knowledge: the lifecycle rule only where a
    column shows `dynamics`, the default filter's only where a term is marked one, the
    documents' only where they state some of its tables."""
    return without(
        "query/sparql/system-all",
        *([] if shows_dynamics(snapshot) else ["query/sparql/lifecycle"]),
        *([] if any(t.default_filter for t in snapshot.terms) else ["query/sparql/defaulted"]),
        *([] if snapshot._document_rules else ["query/semantics/document-rules"]),
    )


class SparqlAnswer(BaseModel):
    # Its reason before its verdict: written first, the verdict is the reason's (put
    # first, `answerable` was false in answers whose reason went on to answer, SPARQL and
    # all).
    reason: str = Field(
        default="", description=f"답할 수 없거나 가정한 것이 있으면 적는다({IN_READER_LANGUAGE})"
    )
    # Said on the field it is written by: the measured contradiction was a reason that
    # answered under answerable=false, a period the data held in part.
    answerable: bool = Field(
        description=(
            "sparql이 질문에 답하면 true입니다(데이터가 기간의 일부만 덮어도 true). 답할 수 "
            "없을 때만 false이고, 그때 sparql은 비웁니다"
        )
    )
    outputs: list[AskedOutput] = Field(default=[], description=OUTPUTS_FIELD)
    # The question's words narrowing its rows, and what keeps them (restricting_words).
    restricting: list[Restricting] = Field(default=[], description=RESTRICTING_FIELD)
    # What a document says of the figure asked that the SPARQL does not hold (rules_unheld),
    # after it is written: in the tool's schema only where a document's statements are given.
    sparql: str = Field(default="", description="SPARQL 1.1 SELECT 하나")
    # After it is written: what a person reads over each column (headings.py).
    headings: list[str] = Field(default=[], description=HEADINGS_FIELD)
    rules_unheld: list[str] = Field(default=[], description=RULES_UNHELD_FIELD)
    undefined: list[Undefined] = Field(default=[], description=UNDEFINED_FIELD)
    time_axis: str | None = Field(
        default=None,
        description=(
            "host 기본 최신 시간 window 요청에만 사용: native DATE/TIMESTAMP 속성에 "
            "직접 연결되고 모든 그룹키를 출력하는 단순 GROUP BY의 정확한 출력 변수(? 제외). "
            "계산/문자열 그룹, subselect, HAVING, 복잡한 시계열은 null이고 SPARQL에서 정렬. "
            "날짜 범주나 기간 필터만 있는 경우도 null"
        ),
    )
    # What its reason claims of the SQL, the data or the rows, quoted (said.py): the code
    # holds each to what was measured, never reading the words for it. Last: the reason
    # stays right before its verdict.
    said: list[Said] = Field(default=[], description=SAID_FIELD)
    # Why it refuses, by kind (lean.RefusedFields): in the tool's schema only when asked.
    refused_for: SkipJsonSchema[str] = ""
    lacks: SkipJsonSchema[list[str]] = []
    # What its first writing was sent back for (untold values, restricting words): the
    # answer's notes, coded; never the model's to write.
    _sent_back: list[Note] = PrivateAttr(default_factory=list)
    # The code of a refusal the loop itself made (cut off, contradictory, empty, a repair
    # that came back wrong again): the path's own mechanics, never the model's to write.
    _failure: str = PrivateAttr(default="")


def _failed(code: str, reason: str) -> SparqlAnswer:
    """A refusal the loop makes of what the model wrote, coded (`_failure`): passed on to
    the next path, never the refusal a person reads (paths.sparql_path)."""
    answer = SparqlAnswer(answerable=False, reason=f"[{code}] {reason}"[:500])
    answer._failure = code
    return answer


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


def _left_out(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> list[str]:
    """The rows of a table its class does not hold, by the rules the person may see: its own
    and those of what its rows belong to (rules_said says them in the answer)."""

    def marked(c: ColumnKnowledge) -> str:
        return f"{c.label or c.name} = {c.excludes_rows_when}"

    rules = row_rules(snapshot, table)
    return [
        *(marked(c) for c, hidden in rules.own if not hidden),
        *(
            f"those of a {parent.label or parent.name} whose {marked(c)}"
            for inherited in rules.inherited
            if not inherited.hidden
            for parent in inherited.marks
            for c in entity_rules(parent)
        ),
    ]


def vocabulary(snapshot: KnowledgeSnapshot) -> dict[str, Any]:
    """What the mapping holds, as the model reads it: the tables mapped (a table whose
    rows no counted key names is not, knowledge/ontop_rows.py), their joins to each other,
    the metrics and terms over them. The rows the rules leave out are out of the mapping
    already, whoever asks: a table names them (`left_out`), a rule the person may not see is
    applied, and not named. No other rows are: told only that some are, the writer took what a
    document leaves out for them, and counted it (2026-12-25)."""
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
                **({"left_out": left_out} if (left_out := _left_out(snapshot, table)) else {}),
                **shown_availability(snapshot, table.id),
                **(
                    {"partition": table.temporal_partition_keys[0], "newest": latest}
                    if not table._month_clock_hidden
                    and table.temporal_partition_keys
                    and (latest := table.latest_partition.get(table.temporal_partition_keys[0]))
                    else {"newest": table.newest_date}
                    if not table._month_clock_hidden and table.newest_date
                    else {}
                ),
                "columns": [
                    {
                        "property": str(column_property(snapshot, table.id, c.name)),
                        "label": c.label,
                        "type": _value_type(table, c),
                        **description_shown(snapshot, table, c),
                        **({"values": c.values} if c.values else {}),
                        **fills_shown(
                            snapshot,
                            table,
                            c,
                            lambda name, at=table.id: str(column_property(snapshot, at, name)),
                        ),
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

    def said(table: str, column: str) -> str:
        return str(column_property(snapshot, table, column))

    terms = [
        {
            "term": t.term,
            "meaning": t.meaning,
            # What was settled of a subject its average repeats (query/document_pairs.py).
            **({"counted": how} if (how := how_counted(snapshot, t, said)) else {}),
            # The asker's scope, required where the question names no other
            # (query/sparql/defaulted).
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
        **({"document_rules": rules} if (rules := snapshot._document_rules) else {}),
    }


# rdflib's SPARQL parser (pyparsing) is not safe across threads: parsed at once in a
# fresh process, 88 SPARQL queries of 88 failed ("Param.postParse2() missing ..."),
# none one at a time. An evaluation asks its cases in threads.
_PARSING = threading.Lock()


def parse(sparql: str) -> Any:
    """The SPARQL parsed, or the parser's error; one parse at a time."""
    with _PARSING:
        return prepareQuery(sparql)


def projected(sparql: str) -> list[str]:
    """The names of the variables the SPARQL's SELECT gives (its result's columns), none
    when it does not parse."""
    try:
        return [str(v) for v in parse(sparql).algebra.get("PV") or []]
    except Exception:  # the parser raises several kinds
        return []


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


def tool_spec(snapshot: KnowledgeSnapshot | None = None) -> dict[str, Any]:
    """`rules_unheld` is asked, each time, of knowledge whose documents state something of the
    question; a request without one is as it was."""
    schema = SparqlAnswer.model_json_schema()
    schema.pop("title", None)
    if asks_rules_unheld(snapshot):
        schema["required"].append("rules_unheld")
    else:
        schema["properties"].pop("rules_unheld")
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
        system_for(snapshot) + BLOCK["text"] + json.dumps(tool_spec(snapshot), ensure_ascii=False),
        kinds=tuple(k for k in TRIM_ORDER if k != "alike"),
    )


# An answer said answerable with no SPARQL (twice: asked again once, as such), one cut off
# at the output limit, and SPARQL sent back for repair that came back as wrong.
EMPTY_ANSWER = "sparql.empty_answer"
CONTRADICTORY = "sparql.contradictory"
CUT_OFF = "sparql.cut_off"
REPAIR_FAILED = "sparql.repair_failed"
# Sent back for repair while a path read after it holds an answer (stopping.heeding): that
# answer is read, and nothing is written over again.
ANSWERED_AFTER = "sparql.answered_after"
ANSWERED_AFTER_SAID = "뒤 경로의 답이 이미 있어 SPARQL을 다시 쓰지 않았습니다."

# What a count of rows the rows do not count one by one is sent back with.
_ROWS = "행 수를 셉니다. 질문이 세는 것이 행이 아니라면 그 id로 세세요:\n"
# What a figure of a table's values over rows repeating them is sent back with
# (repeated_values): said on a first answer alone, the question may weigh them so.
_REPEATS = "같은 행의 값을 여러 번 집계합니다. 질문이 그렇게 묻지 않았다면 고치세요:\n"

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
    lean: bool = False,
) -> tuple[SparqlAnswer, dict[str, int]]:
    """One model call; what it writes goes back once with what is wrong: SPARQL that
    does not parse, values not written as their columns hold them, no SPARQL for an
    answer it says it can give, or SPARQL for one it says it cannot. The same wrong twice
    is refused by its code; so is an answer cut off at the output limit, never asked
    again. A first answer aggregating a table's values over rows that repeat them
    (repeated_values) goes back once too, and is taken as it comes back: the question
    may weigh them so.
    `fitted`: the vocabulary, fitted already (fitted_vocabulary). `periods`: the
    question's relative periods with the days code found (path.StatedPeriod). `repair`:
    SPARQL written before and what its SQL was found to miss (the default filter the
    path requires: application/questions/paths.py), told as the turn it answers.
    `lean`: it records why it refuses by kind (lean.RefusedFields), and is told to call its
    tool, not forced to (chosen_call)."""
    from core.query.alike_tables import selection_payload
    from core.query.partitioned_scope import payload as partitioned_payload
    from core.query.previous_answer import payload as previous_payload

    shown = fitted or fitted_vocabulary(snapshot)
    knowledge_given("ontop", shown)
    names = graph_aliases(snapshot)
    # What the code put beside the question: values a condition may be said by too (the
    # answer shown before it among them: a follow-up keeps its conditions unsaid).
    beside = {
        **selection_payload(snapshot),
        **partitioned_payload(snapshot),
        **({"periods": [p.payload() for p in periods]} if periods else {}),
        **previous_payload("sparql", for_literals=True),
    }
    told = [json.dumps(beside, ensure_ascii=False, default=str)]
    was_given = given(snapshot, question, told)
    messages: list[dict[str, Any]] = [
        {
            "role": "user",
            "content": [
                {
                    "text": json.dumps(
                        {
                            "today": today.isoformat(),
                            "question": question,
                            **reader_payload(),
                            **selection_payload(snapshot),
                            **partitioned_payload(snapshot),
                            **({"periods": [p.payload() for p in periods]} if periods else {}),
                            # The answer shown before it: what an edit of it starts from.
                            **previous_payload("sparql"),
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
    sent: list[Note] = []
    for attempt in range(2):
        if attempt and answered_after():
            mark("path.yielded", path="ontop")
            return _failed(ANSWERED_AFTER, ANSWERED_AFTER_SAID), tokens
        written, used, cut = _write(
            shown,
            system_for(snapshot),
            tool_spec(snapshot),
            client,
            model_id,
            messages,
            names,
            lean=lean,
        )
        written._sent_back = list(sent)
        tokens = {k: tokens.get(k, 0) + v for k, v in used.items()}
        if cut:
            return _failed(CUT_OFF, "모델의 답이 출력 한도에서 잘렸습니다."), tokens
        if not written.answerable and not written.sparql.strip():
            return written, tokens
        if written.answerable and written.rules_unheld:
            return written, tokens  # another path's to answer: nothing here to repair
        if not written.answerable:
            if said == _CONTRADICTORY:
                why = f": {written.reason}" if written.reason.strip() else ""
                return _failed(CONTRADICTORY, f"답할 수 없다면서 SPARQL을 썼습니다{why}"), tokens
            said = _CONTRADICTORY
        elif not written.sparql.strip():
            if said == _EMPTY:
                why = f": {written.reason}" if written.reason.strip() else ""
                return _failed(
                    EMPTY_ANSWER, f"답할 수 있다면서 SPARQL을 쓰지 않았습니다{why}"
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
                elif attempt == 0 and (repeats := _repeated(snapshot, written.sparql)):
                    said = _REPEATS + "\n".join(f"- {r}" for r in repeats)
                elif attempt == 0 and (unsaid := _unsaid(snapshot, was_given, written))[0]:
                    # Rows kept by a value nothing given says, or a word of the question
                    # narrowing them kept by nothing given (restricting_words): sent back
                    # once, and taken as written again (the question's words may mean it).
                    said, sent = unsaid
                elif missed := unshown(written.outputs, projected(written.sparql)):
                    # An output the question asked that no variable it selects shows: sent
                    # back once, named; again (or with no turn left), answered so: the
                    # path says what is missing, never refused for it.
                    if said.startswith(UNSHOWN_SAID) or attempt:
                        return written, tokens
                    said = sent_back(missed)
                else:
                    return written, tokens
        messages += [
            # Its turn as it answered; never an empty block (Bedrock refuses one).
            {"role": "assistant", "content": [{"text": written.sparql.strip() or "(빈 SPARQL)"}]},
            {"role": "user", "content": [{"text": f"{said}\n고쳐서 다시 답하세요."}]},
        ]
    return _failed(REPAIR_FAILED, f"SPARQL을 고쳐 달라는 요청이 반복됐습니다: {said}"), tokens


def _unsaid(
    snapshot: KnowledgeSnapshot, was_given: Given, written: SparqlAnswer
) -> tuple[str, list[Note]]:
    """What the writer is told of the values its SPARQL keeps rows by that nothing given
    says (untold_values), of the question's restricting words it does not keep by what was
    given (restricting_words), and of the rows a document leaves out of every figure that it
    says nothing of (uncounted_unread), in one turn ('' when there are none), and the
    answer's notes of the first two."""
    from core.query.restricting_words import sent_back as restricting_back
    from core.query.restricting_words import sent_notes as restricting_notes
    from core.query.restricting_words import unkept as restricting_unkept
    from core.query.uncounted_unread import in_sparql
    from core.query.uncounted_unread import told as uncounted_told
    from core.query.untold_values import repair as untold_repair
    from core.query.untold_values import sent_notes as untold_notes
    from core.query.untold_values import sparql_conditions, untold_in

    conditions = sparql_conditions(snapshot, written.sparql)
    lost = untold_in(was_given, conditions)
    unread = restricting_unkept(snapshot, was_given, written.restricting, conditions)
    uncounted = in_sparql(snapshot, written.sparql)
    said = "\n\n".join(
        [
            *([untold_repair(lost, ruled=bool(was_given.rules))] if lost else []),
            *([restricting_back(unread)] if unread else []),
            *([uncounted_told(uncounted)] if uncounted else []),
        ]
    )
    return said, [*untold_notes(lost), *restricting_notes(unread)]


def _repeated(snapshot: KnowledgeSnapshot, sparql: str) -> list[str]:
    from core.query.repeated_values import repeated_values

    try:
        return repeated_values(snapshot, sparql)
    except Unreadable:
        return []


def _write(
    fitted: Fitted,
    system: str,
    tool: dict[str, Any],
    client: Any,
    model_id: str,
    messages: list[dict[str, Any]],
    names: Aliases,
    *,
    lean: bool = False,
) -> tuple[SparqlAnswer, dict[str, int], bool]:
    """The model's answer, its tokens, and whether it was cut off at the output limit. The
    request's IRIs are sent as `names` has them, and its answer's read back here."""
    response, tokens = one_call(
        partial(converse_within, client, "sparql"),
        {
            "modelId": model_id,
            "system": [
                {"text": system},
                BLOCK,
                *names.minted(fitted.blocks()),
            ],
            "messages": names.minted(messages),
            # No sampling setting: the model refuses `temperature` (phase 3 measures what
            # varies).
            "inferenceConfig": {"maxTokens": READING_ANSWER_TOKENS},
        },
        with_refused_fields(tool) if lean else tool,
        told=lean,
        holds=_in_form,
    )
    call = called(response, "record_sparql")
    if call is None:
        how = ended(response, "record_sparql")
        if how.why == CUT:
            return SparqlAnswer(answerable=False), tokens, True
        # The model's call gave nothing: a failure of the writing, coded by how it ended,
        # never the path saying the data cannot answer.
        return _failed(f"sparql.{how.why}", "모델이 SPARQL을 쓰지 않았습니다."), tokens, False
    return _read(names.unmint(call["input"])), tokens, False


def _read(given: Any) -> SparqlAnswer:
    """The answer a call's input holds; a list it wrote as JSON text is that list."""
    given = as_listed(given) if isinstance(given, dict) else given
    try:
        return SparqlAnswer.model_validate(given)
    except ValidationError:
        return SparqlAnswer.model_validate(decoded(given))


def _in_form(given: Any) -> bool:
    try:
        return _read(given) is not None
    except ValidationError:
        return False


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


def _triple_patterns(node: CompValue) -> list[tuple[Any, Any, Any]]:
    """A BGP's or a TriplesBlock's triple patterns, each (subject, predicate, object). A
    BGP's entries are one each. A TriplesBlock is the parser's own: rdflib keeps the
    pattern of an EXISTS or a NOT EXISTS as parsed (its translation is an attribute, not
    an item _nodes reads), and an entry there is one subject's whole list (its `;`, its
    `,`, a blank node's [ ]) as one run of terms, the subject again before each pair:
    `?s <p1> ?a ; <p2> ?b` is s p1 a s p2 b. One of a SELECT, a HAVING or an ORDER BY is
    not translated at all: its predicates, each a path of one there, are read as they
    are in the others."""
    return [
        (s, traverse(p, visitPost=translatePath) if isinstance(p, CompValue) else p, o)
        for entry in node["triples"]
        for s, p, o in batched(entry, 3, strict=True)
    ]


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
# a comparison of two variables (a running total: the periods up to this one; a rank: the
# rows above this one).
_RELATING = (
    "running_total",
    "moving_average",
    "previous",
    "change_rate",
    "rank",
    "dense_rank",
    "percent_rank",
    "cume_dist",
    "ntile",
)


def missing_constructs(spec: QuerySpec | None, sparql: str) -> list[str]:
    """What the question, as the QuerySpec read it, asks that relates rows to each other
    (a running total, a moving average, the previous period's value or a change over it, a
    row's place among the rows, the top n in each group), when the SPARQL compares no two
    variables anywhere; and a breakdown the SPARQL answers in one row (no GROUP BY,
    figures side by side): it cannot compute such a figure, and computes another under its
    label. Empty when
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
    wanted += ["period_shift"] if any(m.moved for m in spec.measures) else []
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
    "rank": "순위",
    "dense_rank": "순위",
    "percent_rank": "백분위 순위",
    "cume_dist": "누적 비율",
    "ntile": "구간 번호",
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
    except UNREAD:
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
            for s, p, o in _triple_patterns(node):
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
# What xsd:boolean writes true and false as: beside a column of them, each means one, and
# is written so by the code (core/query/sparql_kinds.py as_held).
TRUTHS = {"true": "true", "false": "false", "1": "true", "0": "false"}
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
        for _, p, _ in _triple_patterns(n)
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
            for _, p, o in _triple_patterns(node):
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
        if kind.startswith("boolean"):
            if value.datatype != XSD.boolean and str(value).lower() not in TRUTHS:
                said.append(
                    f"{where}: {column.name}은(는) 참거짓 컬럼입니다. 따옴표 없이 true나 false로 "
                    "쓰세요."
                )
        elif kind.startswith(_NUMERIC_TYPES) and text:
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
        t for n in _nodes(algebra) if n.name in ("BGP", "TriplesBlock") for t in _triple_patterns(n)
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


def _own_values(node: CompValue) -> tuple[list, list] | None:
    """A triple block and the OPTIONALs over it that read only values of rows it reads
    (each a block of triples whose subjects are subjects of the first, with no FILTER of
    its own): (the block's triples, the OPTIONALs'); None for any other LeftJoin."""
    extra: list = []
    while isinstance(node, CompValue) and node.name == "LeftJoin":
        side, condition = node["p2"], node.get("expr")
        if not (isinstance(side, CompValue) and side.name == "BGP"):
            return None
        if condition is not None and not (
            isinstance(condition, CompValue) and condition.name == "TrueFilter"
        ):
            return None
        extra = [*side["triples"], *extra]
        node = node["p1"]
    if not (isinstance(node, CompValue) and node.name == "BGP"):
        return None
    rows = {s for s, _, _ in node["triples"] if isinstance(s, Variable)}
    if not extra or any(s not in rows for s, _, _ in extra):
        return None
    return list(node["triples"]), extra


def _occurrences(node: Any, held: tuple, found: list, root: bool = True) -> None:
    """Each triple pattern block, with the comparisons that hold for every row it gives:
    those of the FILTERs over it, not through an OPTIONAL's or a MINUS's other side, a
    FILTER's own expression (NOT EXISTS) or another subquery. An OPTIONAL reading only
    the own values of rows its other side reads (_own_values) is read with that side."""
    if isinstance(node, list | tuple):
        for value in node:
            _occurrences(value, held, found, root)
        return
    if not isinstance(node, CompValue):
        return
    name = node.name
    if name in ("BGP", "TriplesBlock"):
        found.append((_triple_patterns(node), held))
    elif name == "Filter" and "p" in node:  # as parsed, beside its pattern, it holds none
        _occurrences(node["p"], (*held, *_conjuncts(node["expr"])), found, root)
        _occurrences(node["expr"], (), found, root)
    elif name == "LeftJoin" and (own := _own_values(node)) is not None:
        # OPTIONAL { ?row <column> ?v } over a row the other side reads: the row's own
        # values, read on the rows that side gives, so as one block with them.
        found.append(([*own[0], *own[1]], held))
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
