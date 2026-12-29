"""A second reading of an answer, whichever path gave it: does what the SQL computes
answer the question? A spec can be filled so that it compiles and runs and yet computes
another thing (each purchase's amount where each player's total was asked), and a later
path can answer with counts where a ratio was asked; such an answer looks answered and
would never reach the path after it. The reader names what differs, or lets it
be: when unsure, it answers. It never blocks an answer by failing itself.

It is not told what the project's documents state, which the query's writer was: read
beside the question alone, a limit a document sets is one the SQL adds. So an answer it
doubts is read once more with those statements and the doubt (2026-12-26: over two sets of
businesses unseen before, each of the three answers doubted for a condition not asked was
right, one refused for a limit its document states).
"""

import json
import logging
from collections.abc import Mapping, Sequence
from functools import partial
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from core.bedrock import SHORT_ANSWER_TOKENS, tokens_of
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.prompts import text
from core.query.asked_words import IN_READER_LANGUAGE, reader_payload
from core.query.ranks import groups_said, rank_window, ranks_said
from core.query.read import Read
from core.query.readings import as_shown
from core.query.spec import Measure, QuerySpec
from core.query.tooluse import decoded
from core.untrusted import BLOCK

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "_asked": ("answerer", "api", "worker"),
}


log = logging.getLogger(__name__)


def system() -> str:
    return text("query/review/system")


# What a doubt names, said by the reviewer (answer.py decides what each one does).
Difference = Literal[
    "condition_missing", "condition_extra", "figure", "breakdown", "period", "ranks", "other"
]


# The doubts an answer is not served under (answer.py's review gate): a condition the
# question states and the SQL lacks or adds, another figure; others are said beside it.
REFUSED_KINDS = frozenset({"condition_missing", "condition_extra", "figure"})


class Review(BaseModel):
    answers: bool = Field(description="SQL이 질문이 묻는 것을 계산하면 true")
    problem: str = Field(
        default="",
        description="답하지 않을 때: SQL이 계산하는 것과 질문이 묻는 것의 차이 "
        f"({IN_READER_LANGUAGE})",
    )
    kind: Difference | None = Field(
        default=None,
        description="답하지 않을 때 그 차이의 종류: condition_missing(질문의 조건·대상이 SQL에 "
        "없음), condition_extra(질문에 없는 조건이 SQL에 있음), figure(다른 수치·단위), "
        "breakdown(기준이 없거나 더 있음), period, ranks, other",
    )
    stated: str = Field(
        default="", description="그 차이가 질문의 어느 말인지: 질문의 표현 그대로 (없으면 비움)"
    )
    column: str = Field(
        default="",
        description="condition_missing·condition_extra일 때 그 조건의 컬럼 (database.table.column, "
        "SQL이나 read_as가 쓴 그대로; 없으면 비움)",
    )


def _tool() -> dict[str, Any]:
    schema = Review.model_json_schema()
    schema.pop("title", None)
    return {
        "toolSpec": {
            "name": "record_review",
            "description": "Record the review: answers and problem at the top level.",
            "inputSchema": {"json": schema},
        }
    }


def _named(measure: Measure, metrics: dict[str, MetricKnowledge]) -> str:
    """A measure as the reader is told it: its label, else its metric's, else its name."""
    metric = metrics.get(measure.metric or "")
    return (
        measure.label or (metric.label if metric else "") or measure.metric or measure.column or ""
    )


def _asked_order(spec: QuerySpec, metrics: dict[str, MetricKnowledge]) -> str:
    """What the rows shown are in order by, the first first, in words: labels by the places
    they are written in, no value of theirs high or low."""
    said = []
    for key in spec.sort.by if spec.sort else []:
        written = "이름표를 적은 차례의 거꾸로" if key.turned else "이름표를 적은 차례대로"
        if key.measure is not None and key.measure < len(spec.measures):
            measure = spec.measures[key.measure]
            way = "낮은 순" if key.turned else "높은 순"
            said.append(f"{_named(measure, metrics)} {written if measure.labels else way}")
        elif key.dimension is not None and key.dimension < len(spec.dimensions):
            dimension = spec.dimensions[key.dimension]
            way = "내림차순" if key.turned else "오름차순"
            said.append(f"{dimension.label} {written if dimension.labels else way}")
    return "보이는 순서: " + ", ".join(said)


def _by_a_label(spec: QuerySpec) -> bool:
    """Whether the rows are first in order by the labels the groups' figures give them."""
    first = spec.sort.measure if spec.sort else None
    return (
        first is not None and first < len(spec.measures) and spec.measures[first].labels is not None
    )


def _shown(spec: QuerySpec, metrics: dict[str, MetricKnowledge]) -> str:
    """The ranked rows the answer keeps, in words, from the rules that cut them: the
    ranks of the whole answer (ranks.rank_window) and the first n of each group."""
    said = ["최신 기간부터"] if spec.newest_period_first else []
    order = spec.dimension_order
    if order is not None and order.dimension < len(spec.dimensions):
        direction = "내림차순" if order.descending else "오름차순"
        said.append(f"{spec.dimensions[order.dimension].label} {direction}")
    if spec.sort and (spec.sort.then or spec.sort.dimension is not None or _by_a_label(spec)):
        said.append(_asked_order(spec, metrics))
    window = rank_window(spec)
    ranked = spec.top.measure if spec.top else 0
    if window and 0 <= ranked < len(spec.measures):
        said.append(ranks_said(window, _named(spec.measures[ranked], metrics)))
    per = spec.top_per_group
    if per and per.dimension < len(spec.dimensions) and per.measure < len(spec.measures):
        dimension = spec.dimensions[per.dimension]
        label = dimension.label or dimension.column or ""
        said.append(groups_said(label, _named(spec.measures[per.measure], metrics), per.n))
    return "; ".join(said)


def same_column(said: str, named: str) -> bool:
    """Whether a column said (database.table.column, or its tail, quoted or not) is the
    one named: their common tail is the same."""
    a, b = _dotted(said), _dotted(named)
    tail = min(len(a), len(b))
    return bool(said) and a[-tail:] == b[-tail:]


def _dotted(name: str) -> list[str]:
    return [part.strip('"`[] ').lower() for part in name.split(".")]


def _of_default_scope(found: Review, read: dict[str, Any]) -> bool:
    """Whether a doubt is only of the asker's default scope (read_as.default_scope): an
    extra condition on a column the default filter held, by either name it is told by (its
    table's id, or the one SQL writes). The scope is the project's own, told to the
    reviewer; a doubt of it alone is not one, whatever the reviewer said."""
    return found.kind == "condition_extra" and any(
        same_column(found.column, named)
        for scope in read.get("default_scope") or []
        for named in (scope["column"], scope.get("in_sql", ""))
    )


def rules_applied(read: Read | None) -> list[dict[str, str]]:
    """The rules an answer applied, as the reviewer is told them: a table's rows a rule
    excludes, a parent's rule a table inherits, and one the person may not see, unnamed."""
    if read is None or read.rules is None:  # the path said nothing of its rules
        return []
    said = []
    for r in read.rules:
        if r.how == "hidden":
            said.append({"how": "a rule the person may not see"})
        else:
            said.append({"how": r.how, "table": r.table, "column": r.column, "value": r.value})
    return said


def read_of(
    spec: QuerySpec,
    snapshot: KnowledgeSnapshot,
    read_by: Read | None = None,
    default_scope: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """How a QuerySpec read the question, for the reader, with the definitions of the
    published metrics it names: a metric id is not a column, and what it sums is the
    project's own definition; and the rules the answer applied (read_by)."""
    read = spec.model_dump(
        mode="json",
        exclude_defaults=True,
        exclude={"answerable", "used_terms", "assumed_terms", "clarify", "unsupported"},
    )
    # The project's and the person's own words the spec read the question with (a term an
    # answer to a question back taught it): the reader judges by them, not the metric's.
    used = set(spec.used_terms)
    if terms := [{"term": t.term, "meaning": t.meaning} for t in snapshot.terms if t.term in used]:
        read["terms"] = terms
    metrics = {m.id: m for m in snapshot.metrics}
    if shown := _shown(spec, metrics):
        # The ranks kept, in their place: the reader judges these, not n and the offset.
        for cut in ("top", "offset", "top_per_group"):
            read.pop(cut, None)
        read["shown"] = shown
    named = [
        metrics[i]
        for i in dict.fromkeys(
            [m.metric for m in spec.measures if m.metric]
            + [m.divide_by for m in spec.measures if m.divide_by]
        )
        if i in metrics
    ]
    if named:
        read["metric_definitions"] = [
            {
                "id": m.id,
                "label": m.label,
                "computes": f"{m.aggregation}({m.target_column or '*'})",
                **(
                    {"conditions": [f"{f.column} {f.op} {f.value}" for f in m.filters]}
                    if m.filters
                    else {}
                ),
                **({"divided_by": m.divide_by} if m.divide_by else {}),
                **({"description": m.description[:200]} if m.description else {}),
            }
            for m in named
        ]
    if rules := rules_applied(read_by):
        read["rules_applied"] = rules
    read.pop("defaulted", None)  # said as the scope itself, below
    read.pop("counted_once", None)  # the documents' rules are read beside it
    if default_scope:
        read["default_scope"] = default_scope
    return read


# An answer the person gave about a question before the one reviewed.
TOLD_OF = {"told_of": "an earlier question"}


def _told_before(payload: dict[str, Any], told: list[dict[str, str]]) -> dict[str, Any]:
    """What a follow-up's review is sent, each answer told of a question before it marked so,
    and its rule saying what such an answer is held to (query/follow-up/told-before); as it
    is where none was. Unmarked, each was read as told of the question reviewed: a list of
    users asked with "total their clicks" was refused on three paths, right each time, for
    what the person had said of the question before it, "do not total anything" (2026-12-28).
    The rule is said where one is marked alone: said of every follow-up, it had the reviewer
    doubt breakdowns it passes."""
    from core.query.told_parts import told_before

    before = told_before()
    marked = [{**given, **TOLD_OF} if given.get("term") in before else given for given in told]
    if marked == told:
        return payload
    previous = payload["previous_answer"]
    rule = " ".join([previous["rule"], text("query/follow-up/told-before")])
    return payload | {"told": marked, "previous_answer": previous | {"rule": rule}}


def review(
    question: str,
    read: dict[str, Any],
    sql: str,
    notes: list[str],
    columns: list[str],
    rows: list[list[str | None]],
    *,
    client: Any,
    model_id: str,
    told: list[dict[str, str]] | None = None,
    require_confirmation: bool = False,
    readings: Sequence[str] = (),
    documents: Sequence[Mapping[str, Any]] = (),
) -> tuple[Review, dict[str, int]]:
    """`told`: what the person answered to the questions asked back about this question
    ({"term", "meaning"}): the question is judged as the dialogue settled it, not as first
    worded (BIRD-Interact s2b disaster_9: a request the person corrected in a reply was
    answered right, then refused against the words it replaced). `readings`: how each
    column is shown (readings.py): a share kept as a fraction is read as the percentage its
    reader sees, told so (2026-12-23: 0.6667 shown as 66.67% was doubted for no percentage,
    and the question passed on). The doubt is written in the reader's language
    (reader_payload), as every refusal shown is. `documents`: what the documents state of
    the question's tables and words, as its writer was given it: a doubt is read again with
    them, and what that reading finds is the review's."""
    payload: dict[str, Any] = {
        "question": question,
        **({"told": told} if told else {}),
        **reader_payload(),
        "read_as": read,
        "notes": notes,
        "sql": sql,
        "columns": columns,
        "first_rows": rows[:5],
    }
    if len(readings) == len(columns) and {"percentage_points", "percent"}.intersection(readings):
        payload["first_rows"] = as_shown(rows[:5], readings)
    if len(readings) == len(columns) and "percentage_points" in readings:
        payload["shown_as_percentage_points"] = {
            "columns": [
                c for c, r in zip(columns, readings, strict=True) if r == "percentage_points"
            ],
            "how": "The SQL subtracts two fractions before rounding. The reader sees their "
            "difference multiplied by 100 in percentage points (pp).",
        }
    if len(readings) == len(columns) and "percent" in readings:
        payload["shown_as_percentages"] = {
            "columns": [c for c, r in zip(columns, readings, strict=True) if r == "percent"],
            "how": "The SQL keeps each of these as a fraction of 1. The reader is shown it as "
            "its percentage, as first_rows are: that is the percentage asked.",
        }
    from core.query.previous_answer import payload as previous_payload

    # A follow-up keeps what it does not change of the answer before it: asked, not added.
    payload |= (previous := previous_payload("review"))
    if told and "previous_answer" in previous:
        payload = _told_before(payload, told)
    instructions = [
        system(),
        *([text("query/review/confirm-empty")] if require_confirmation else []),
    ]
    ask = partial(_asked, client, model_id, read, confirming=require_confirmation)
    found, tokens = ask(payload, instructions)
    if found is None:  # a reader that fails lets the answer be
        return Review(answers=not require_confirmation), tokens
    if found.answers or not documents:
        return found, tokens
    doubt = found.model_dump(exclude={"answers"}, exclude_defaults=True)
    again, spent = ask(
        payload | {"document_rules": list(documents), "doubt": doubt},
        [*instructions, text("query/review/with-documents")],
    )
    log.info(
        "review.read_with_documents kind=%s answers=%s",
        found.kind,
        again.answers if again is not None else None,
    )
    together = {k: tokens.get(k, 0) + spent.get(k, 0) for k in {*tokens, *spent}}
    return found if again is None else again, together


def _asked(
    client: Any,
    model_id: str,
    read: dict[str, Any],
    payload: dict[str, Any],
    instructions: Sequence[str],
    *,
    confirming: bool,
) -> tuple[Review | None, dict[str, int]]:
    """One reading of an answer, and its tokens: None when it gave none (the request failed,
    or what came back is no review). `confirming`: whether it answers only when it says so
    and names nothing against it."""
    try:
        response = client.converse(
            modelId=model_id,
            system=[{"text": "\n".join(instructions)}, BLOCK],
            messages=[
                {"role": "user", "content": [{"text": json.dumps(payload, ensure_ascii=False)}]}
            ],
            toolConfig={"tools": [_tool()], "toolChoice": {"tool": {"name": "record_review"}}},
            inferenceConfig={"maxTokens": SHORT_ANSWER_TOKENS},
        )
    except Exception:
        log.exception("review failed")
        return None, {}
    usage = response.get("usage", {})
    tokens = tokens_of(usage)
    blocks = response.get("output", {}).get("message", {}).get("content", [])
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    if confirming and (
        response.get("stopReason") != "tool_use"
        or tool is None
        or tool.get("name") != "record_review"
        or len([block for block in blocks if "toolUse" in block]) != 1
    ):
        return None, tokens
    try:
        found = Review.model_validate(decoded(tool.get("input", {})) if tool else {})
    except ValidationError:
        return None, tokens
    if confirming and found.answers and (found.problem.strip() or found.kind):
        return Review(answers=False), tokens
    if not found.answers and not found.problem.strip():
        # A doubt that names nothing is not one.
        return Review(answers=not confirming), tokens
    if not found.answers and _of_default_scope(found, read):
        log.info("review doubted the default scope only: %s", found.column)
        return Review(answers=not confirming), tokens
    return found, tokens
