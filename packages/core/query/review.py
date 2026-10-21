"""A second reading of an answer, whichever path gave it: does what the SQL computes
answer the question? A spec can be filled so that it compiles and runs and yet computes
another thing (each purchase's amount where each player's total was asked), and a later
path can answer with counts where a ratio was asked; such an answer looks answered and
would never reach the path after it. The reader names what differs, or lets it
be: when unsure, it answers. It never blocks an answer by failing itself.
"""

import json
import logging
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from core.bedrock import SHORT_ANSWER_TOKENS, tokens_of
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.query.ranks import groups_said, rank_window, ranks_said
from core.query.read import Read
from core.query.spec import Measure, QuerySpec
from core.query.tooluse import decoded
from core.untrusted import BLOCK

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "review": ("answerer", "api", "worker"),
}


log = logging.getLogger(__name__)

SYSTEM = """You check whether a computed answer answers a business question.
Answer only through the `record_review` tool.

You get the question, how it was read (a QuerySpec's measures, breakdown, conditions and
period, with the definition of each published metric it names; or the SPARQL it was
written as; or nothing when the SQL was written directly), the SQL that ran and the first
rows it returned. A metric's id is a name, not a column: what it computes is its
definition.

Say it does not answer only when you can name what the SQL computes that differs from
what the question asks: another grain (per row where per subject was asked, or the
reverse), a condition the question states that the SQL does not hold (or one it adds),
another period, another figure (a count or total where a ratio, share or rate was
asked, or the reverse; a count where a sum was asked), a breakdown missing or extra, other
ranks than the question asks (ranks 6 to 15 kept where 6 to 10 were asked).
When it does not answer, say which difference it is (kind) and quote the question's own
words for it (stated), and for a condition the column it is on (column,
database.table.column as the SQL or read_as writes it): condition_missing, a condition
or population the question states that the SQL does not hold; condition_extra, one the
SQL holds that the question does not state; figure, another figure or grain; breakdown,
one missing or extra; period; ranks; other. An answer whose notes say the reader must
still compute the figure asked from it does not answer. The rules the project applies
(read_as.rules_applied: rows a rule excludes, a parent's rule a table inherits) are the
project's own definition, never a condition the SQL adds, and rows they leave out are
not a difference. The asker's default scope (read_as.default_scope: a column held to
the values a person set as the project's default filter, for a question naming no value
of it) is how this project's people ask, never a condition the SQL adds: do not doubt
it. A measure that names a published metric computes it as the project
defined it: do not doubt the column or filters it uses. Do not judge the data's values,
naming, rounding, ordering or style; a reasonable reading of an open question answers
it.
When rows are cut by rank, `read_as.shown` is the ranked rows the answer keeps, as the
compiler cut them ("매출 높은 순 3~5위": by the first figure, highest first): take it as
given and judge only whether those are the ranks the question asks; do not work the ranks
out again from the SQL. With no `shown`, LIMIT counts the rows after OFFSET: OFFSET 2
LIMIT 3 keeps ranks 3 to 5, and OFFSET 2 LIMIT 5 keeps ranks 3 to 7. Output names like
d0, d1, m0 are only positions (d for the breakdown, m for the figures) and are named again
from an inner query to the one over it: a renamed alias is no mistake. When your own
reading finds the result computes what was asked, it answers; when unsure, it answers.
"""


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
        default="", description="답하지 않을 때: SQL이 계산하는 것과 질문이 묻는 것의 차이 (한국어)"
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


def _shown(spec: QuerySpec, metrics: dict[str, MetricKnowledge]) -> str:
    """The ranked rows the answer keeps, in words, from the rules that cut them: the
    ranks of the whole answer (ranks.rank_window) and the first n of each group."""
    said = []
    window = rank_window(spec)
    if window and spec.measures:
        said.append(ranks_said(window, _named(spec.measures[0], metrics)))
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
    extra condition on a column the default filter held. The scope is the project's own,
    told to the reviewer; a doubt of it alone is not one, whatever the reviewer said."""
    return found.kind == "condition_extra" and any(
        same_column(found.column, scope["column"]) for scope in read.get("default_scope") or []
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
    if default_scope:
        read["default_scope"] = default_scope
    return read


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
) -> tuple[Review, dict[str, int]]:
    payload = {
        "question": question,
        "read_as": read,
        "notes": notes,
        "sql": sql,
        "columns": columns,
        "first_rows": rows[:5],
    }
    try:
        response = client.converse(
            modelId=model_id,
            system=[{"text": SYSTEM}, BLOCK],
            messages=[
                {"role": "user", "content": [{"text": json.dumps(payload, ensure_ascii=False)}]}
            ],
            toolConfig={"tools": [_tool()], "toolChoice": {"tool": {"name": "record_review"}}},
            inferenceConfig={"maxTokens": SHORT_ANSWER_TOKENS},
        )
    except Exception:  # a reader that fails lets the answer be
        log.exception("review failed")
        return Review(answers=True), {}
    usage = response.get("usage", {})
    tokens = tokens_of(usage)
    blocks = response.get("output", {}).get("message", {}).get("content", [])
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    try:
        found = Review.model_validate(decoded(tool["input"]) if tool else {})
    except ValidationError:
        return Review(answers=True), tokens
    if not found.answers and not found.problem.strip():
        # A doubt that names nothing is not one.
        return Review(answers=True), tokens
    if not found.answers and _of_default_scope(found, read):
        log.info("review doubted the default scope only: %s", found.column)
        return Review(answers=True), tokens
    return found, tokens
