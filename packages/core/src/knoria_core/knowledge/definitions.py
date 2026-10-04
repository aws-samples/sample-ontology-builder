"""Two definitions of one figure: two valid metrics counting one entity on different
tables, with no filter (a player active by any event, a player with a session row of the
day). Both are legitimate; which one the business means is not in the data, so it is a
person's decision (definition.decide), never a rule. What the data does say is measured:
whether the two are one figure written twice (equal on every day) or two figures, and
which is the smaller count.

Candidates are two metrics named as one figure (semantics.namesakes: a name of one, its
label or its label's alias, is the other's label, alias or synonym), so a question's word
lands on either, that are alike in structure: both count_distinct, no filter, no ratio,
on two tables of one source, their counted columns holding one entity (a join between
them on those columns, both joining one parent key, or a shared domain:
query/subjects.same_subject). Names only nominate: the structure alone pairs every
population of one entity (the active and the paying players are both players), and
which of two namesakes is right is never read from a name; it is measured, then a
person's decision. Each is measured in one query, the compilers' own: the two
metrics by day over the newest DAYS days both tables hold, each counted on its own date
with its rules (an across query), within what the analysis' semantics budget has left.
"""

from collections.abc import Callable
from datetime import timedelta
from itertools import combinations
from typing import Literal

from pydantic import BaseModel

from knoria_core.analysis.athena import QueryFailed, QueryResult, ScanStopped
from knoria_core.knowledge.days import newest_day
from knoria_core.knowledge.model import (
    DefinitionDay,
    DefinitionPair,
    KnowledgeSnapshot,
    MetricKnowledge,
)
from knoria_core.knowledge.semantics import namesakes
from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.compiler.knowledge import date_of
from knoria_core.query.compiler.result import answer_rows
from knoria_core.query.spec import Dimension, Measure, Period, QuerySpec
from knoria_core.query.subjects import same_subject

DAYS = 14


def _counts_one(m: MetricKnowledge) -> bool:
    return (
        m.status == "valid"
        and m.aggregation == "count_distinct"
        and m.target_column is not None
        and not m.filters
        and m.divide_by is None
    )


def _one_entity(snapshot: KnowledgeSnapshot, a: MetricKnowledge, b: MetricKnowledge) -> bool:
    assert a.target_column is not None and b.target_column is not None
    for j in snapshot.joins:
        if len(j.pairs) != 1 or j.parent_conditions:
            continue
        ends = {(j.child_table, j.pairs[0][0]), (j.parent_table, j.pairs[0][1])}
        if ends == {(a.table, a.target_column), (b.table, b.target_column)}:
            return True
    return (a.target_column, b.target_column) in same_subject(snapshot, a.table, b.table)


def candidate_pairs(snapshot: KnowledgeSnapshot) -> list[tuple[MetricKnowledge, MetricKnowledge]]:
    """The metric pairs that may be two definitions of one figure, by id order."""
    tables = {t.id: t for t in snapshot.tables}
    counting = sorted((m for m in snapshot.metrics if _counts_one(m)), key=lambda m: m.id)
    return [
        (a, b)
        for a, b in combinations(counting, 2)
        if a.table != b.table
        and a.table in tables
        and b.table in tables
        and tables[a.table].source_id == tables[b.table].source_id
        and namesakes(a, b)
        and _one_entity(snapshot, a, b)
    ]


def measured_pair(
    pair: tuple[MetricKnowledge, MetricKnowledge], days: list[DefinitionDay]
) -> DefinitionPair:
    """The pair as its days measured it: whether it agrees, and its smaller side."""
    a, b = pair
    both = [d.values for d in days if None not in d.values]
    below = {x < y for x, y in both if x != y}  # type: ignore[operator]
    if not days:
        return DefinitionPair(metrics=(a.id, b.id))
    smaller = None
    if below == {True}:
        smaller = a.id
    elif below == {False}:
        smaller = b.id
    agree = all(x == y for x, y in (d.values for d in days))
    return DefinitionPair(metrics=(a.id, b.id), days=days, agree=agree, smaller=smaller)


def pair_query(
    snapshot: KnowledgeSnapshot, pair: tuple[MetricKnowledge, MetricKnowledge]
) -> tuple[str, Callable[[list[list]], list[DefinitionDay]]] | None:
    """The SQL counting both metrics by day over the newest days both tables hold, and
    how its rows read as days; None when the pair has no day to count on."""
    a, b = pair
    newest = [newest_day(snapshot.table(m.table)) for m in pair]
    try:
        dates = [m.time_column or date_of(snapshot, snapshot.table(m.table), None) for m in pair]
    except CompileError:
        return None
    if None in newest or None in dates:
        return None
    end = min(d for d in newest if d is not None)
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric=a.id, label="a"), Measure(metric=b.id, label="b")],
        dimensions=[Dimension(table=a.table, column=dates[0], label="day", time_grain="day")],
        period=Period(start=end - timedelta(days=DAYS - 1), end=end),
    )
    try:
        compiled = compile_spec(snapshot, spec)
    except CompileError:
        return None

    def read(rows: list[list]) -> list[DefinitionDay]:
        own, _ = answer_rows(compiled, rows)
        return [
            DefinitionDay(day=str(r[0])[:10], values=(_number(r[-2]), _number(r[-1]))) for r in own
        ]

    return compiled.sql, read


def _number(value: object) -> float | None:
    if value is None or value == "":
        return None
    return float(value)  # type: ignore[arg-type]


class PairRead(BaseModel):
    """One pair's query of an analysis: the two metrics, what it scanned, how it ended."""

    metrics: tuple[str, str]
    scanned_bytes: int | None = None
    outcome: Literal["measured", "pair.unmeasurable", "pair.over_budget", "pair.failed"]
    reason: str = ""


def measure_definition_pairs(
    snapshot: KnowledgeSnapshot,
    query_within: Callable[[int], Callable[[str], QueryResult]],
    budget_bytes: int,
) -> tuple[KnowledgeSnapshot, list[PairRead]]:
    """Every candidate pair, each measured in one query stopped past what `budget_bytes`
    has left (`query_within(left)`); a pair not measured is kept unmeasured, said."""
    reads: list[PairRead] = []
    pairs: list[DefinitionPair] = []
    left = budget_bytes
    for pair in candidate_pairs(snapshot):
        ids = (pair[0].id, pair[1].id)
        unmeasured = DefinitionPair(metrics=ids)
        query = pair_query(snapshot, pair)
        if query is None:
            reads.append(PairRead(metrics=ids, outcome="pair.unmeasurable"))
            pairs.append(unmeasured)
            continue
        if left <= 0:
            reads.append(PairRead(metrics=ids, outcome="pair.over_budget"))
            pairs.append(unmeasured)
            continue
        sql, read = query
        try:
            result = query_within(left)(sql)
        except QueryFailed as error:
            spent = error.scanned_bytes if isinstance(error, ScanStopped) else None
            left -= spent or 0
            reads.append(
                PairRead(
                    metrics=ids, scanned_bytes=spent, outcome="pair.failed", reason=str(error)[:300]
                )
            )
            pairs.append(unmeasured)
            continue
        left -= result.scanned_bytes
        pairs.append(measured_pair(pair, read(result.rows)))
        reads.append(PairRead(metrics=ids, scanned_bytes=result.scanned_bytes, outcome="measured"))
    return snapshot.model_copy(update={"definition_pairs": pairs}), reads


def catalog_marks(
    snapshot: KnowledgeSnapshot, name: Callable[[MetricKnowledge], str]
) -> dict[str, dict[str, object]]:
    """What a catalog says beside each metric of a pair measured apart and decided, by
    metric id, the other one called by `name` (its id, or its label and table where the
    catalog shows no ids): which is the project's. Undecided, a catalog says nothing: the
    model picks as the question reads and the answer names the other (definition_notes);
    marked undecided, the SPARQL writer tried what it otherwise refused and wrote what
    does not parse (0 -> 3 of 12 at N=3 on csv). A pair equal on every measured day, or not
    measured, is no mark."""
    metrics = {m.id: m for m in snapshot.metrics}
    marks: dict[str, dict[str, object]] = {}
    for pair in snapshot.definition_pairs:
        if pair.agree is not False or pair.decided is None:
            continue
        if not all(i in metrics for i in pair.metrics):
            continue
        for mine, other in (pair.metrics, pair.metrics[::-1]):
            if pair.decided == mine:
                marks[mine] = {"project_definition": True}
            else:
                marks[mine] = {"project_definition_is": name(metrics[other])}
    return marks
