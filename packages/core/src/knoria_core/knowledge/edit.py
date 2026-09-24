"""Edits people make to the knowledge, as changes applied to a snapshot.

A change says what to do in the knowledge's own terms (a table, a column, a metric,
a term). Applying checks it against the snapshot deterministically (the column
exists, a sum is over numbers, a filter value fits its column) so an edit that
could not run is refused before it becomes a version.
"""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from knoria_core.analysis.interpret import Aggregation, Filter
from knoria_core.knowledge.model import (
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermRef,
)
from knoria_core.knowledge.sql import LiteralError, typed_literal

_NUMERIC = re.compile(r"^(tinyint|smallint|int|integer|bigint|float|real|double|decimal)")


class EditError(ValueError):
    """The change cannot be applied; the message says why, for the user."""


class TableUpdate(BaseModel):
    kind: Literal["table.update"] = "table.update"
    table: str
    label: str | None = None
    description: str | None = None


class ColumnUpdate(BaseModel):
    kind: Literal["column.update"] = "column.update"
    table: str
    column: str
    label: str | None = None
    description: str | None = None
    synonyms: list[str] | None = None


class ExclusionSet(BaseModel):
    """Leave rows holding `value` out of every figure from the table; `value=None` clears it."""

    kind: Literal["exclusion.set"] = "exclusion.set"
    table: str
    column: str
    value: str | None


class ExclusionReject(BaseModel):
    kind: Literal["exclusion.reject"] = "exclusion.reject"
    table: str
    column: str


class MetricDefinition(BaseModel):
    label: str
    description: str = ""
    synonyms: list[str] = []
    aggregation: Aggregation
    target_column: str | None = None
    filters: list[Filter] = []
    time_column: str | None = None


class MetricUpdate(BaseModel):
    kind: Literal["metric.update"] = "metric.update"
    metric: str
    label: str | None = None
    description: str | None = None
    synonyms: list[str] | None = None
    aggregation: Aggregation | None = None
    target_column: str | None = None
    filters: list[Filter] | None = None
    time_column: str | None = None
    # target_column/time_column set to None is "no change"; these say "clear it".
    clear_target: bool = False
    clear_time: bool = False


class MetricAdd(BaseModel):
    kind: Literal["metric.add"] = "metric.add"
    table: str
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,62}$")
    definition: MetricDefinition


class MetricRemove(BaseModel):
    kind: Literal["metric.remove"] = "metric.remove"
    metric: str


class ProposalAccept(BaseModel):
    """Take the definition a later analysis proposed for a metric."""

    kind: Literal["proposal.accept"] = "proposal.accept"
    metric: str


class ProposalReject(BaseModel):
    kind: Literal["proposal.reject"] = "proposal.reject"
    metric: str


class TermUpdate(BaseModel):
    kind: Literal["term.update"] = "term.update"
    term: str
    meaning: str | None = None
    refers: list[TermRef] | None = None
    synonyms: list[str] | None = None


class TermRemove(BaseModel):
    kind: Literal["term.remove"] = "term.remove"
    term: str


class JoinRemove(BaseModel):
    kind: Literal["join.remove"] = "join.remove"
    join: str


Change = Annotated[
    TableUpdate
    | ColumnUpdate
    | ExclusionSet
    | ExclusionReject
    | MetricUpdate
    | MetricAdd
    | MetricRemove
    | ProposalAccept
    | ProposalReject
    | TermUpdate
    | TermRemove
    | JoinRemove,
    Field(discriminator="kind"),
]


def _table(snapshot: KnowledgeSnapshot, table_id: str) -> TableKnowledge:
    for table in snapshot.tables:
        if table.id == table_id:
            return table
    raise EditError(f"없는 테이블 {table_id}")


def _metric_index(snapshot: KnowledgeSnapshot, metric_id: str) -> int:
    for index, metric in enumerate(snapshot.metrics):
        if metric.id == metric_id:
            return index
    raise EditError(f"없는 지표 {metric_id}")


def _with_table(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> KnowledgeSnapshot:
    return snapshot.model_copy(
        update={"tables": [table if t.id == table.id else t for t in snapshot.tables]}
    )


def _with_column(
    snapshot: KnowledgeSnapshot, table_id: str, column: str, **update
) -> KnowledgeSnapshot:
    table = _table(snapshot, table_id)
    if not any(c.name == column for c in table.columns):
        raise EditError(f"{table_id}에 없는 컬럼 {column}")
    columns = [c.model_copy(update=update) if c.name == column else c for c in table.columns]
    return _with_table(snapshot, table.model_copy(update={"columns": columns}))


def check_metric(metric: MetricKnowledge, table: TableKnowledge) -> None:
    """What makes a metric runnable, checked without running it."""
    types = {c.name: c.type.lower() for c in table.columns}

    def known(name: str | None, what: str) -> None:
        if name is not None and name not in types:
            raise EditError(f"{what}: {table.id}에 없는 컬럼 {name}")

    known(metric.target_column, "대상 컬럼")
    known(metric.time_column, "시간 컬럼")
    if metric.target_column is None and metric.aggregation != "count":
        raise EditError("대상 컬럼 없이 계산할 수 있는 것은 행 수(count)뿐입니다.")
    numeric = metric.target_column is not None and _NUMERIC.match(types[metric.target_column])
    if metric.aggregation in {"sum", "avg"} and metric.target_column is not None and not numeric:
        raise EditError(f"{metric.aggregation}은(는) 숫자 컬럼에만 쓸 수 있습니다.")
    for f in metric.filters:
        known(f.column, "조건")
        for value in f.value if isinstance(f.value, list) else [f.value]:
            try:
                typed_literal(types[f.column], value)
            except LiteralError as error:
                raise EditError(f"조건 {f.column}: {error}") from error


def apply_change(snapshot: KnowledgeSnapshot, change: Change) -> KnowledgeSnapshot:
    match change:
        case TableUpdate():
            table = _table(snapshot, change.table)
            update = {
                k: v
                for k, v in {"label": change.label, "description": change.description}.items()
                if v is not None
            }
            return _with_table(snapshot, table.model_copy(update=update))
        case ColumnUpdate():
            update = {
                k: v
                for k, v in {
                    "label": change.label,
                    "description": change.description,
                    "synonyms": change.synonyms,
                }.items()
                if v is not None
            }
            return _with_column(snapshot, change.table, change.column, **update)
        case ExclusionSet():
            table = _table(snapshot, change.table)
            if change.value is not None:
                kind = next((c.type for c in table.columns if c.name == change.column), None)
                if kind is None:
                    raise EditError(f"{change.table}에 없는 컬럼 {change.column}")
                try:
                    typed_literal(kind, change.value)
                except LiteralError as error:
                    raise EditError(f"제외 값: {error}") from error
            return _with_column(
                snapshot,
                change.table,
                change.column,
                excludes_rows_when=change.value,
                proposed_exclusion=None,
                proposed_exclusion_by=None,
            )
        case ExclusionReject():
            return _with_column(
                snapshot,
                change.table,
                change.column,
                proposed_exclusion=None,
                proposed_exclusion_by=None,
            )
        case MetricUpdate():
            index = _metric_index(snapshot, change.metric)
            metric = snapshot.metrics[index]
            names = ("label", "description", "synonyms", "aggregation", "target_column")
            names += ("filters", "time_column")
            fields = {n: getattr(change, n) for n in names if getattr(change, n) is not None}
            if change.clear_target:
                fields["target_column"] = None
            if change.clear_time:
                fields["time_column"] = None
            # An edited metric is checked below; the analysis's verdict no longer applies.
            edited = metric.model_copy(update=fields | {"status": "valid", "problems": []})
            check_metric(edited, _table(snapshot, metric.table))
            return _with_metric(snapshot, index, edited)
        case MetricAdd():
            table = _table(snapshot, change.table)
            metric_id = f"{table.id}.{change.name}"
            if any(m.id == metric_id for m in snapshot.metrics):
                raise EditError(f"이미 있는 지표 {change.name}")
            metric = MetricKnowledge(
                id=metric_id, name=change.name, table=table.id, **change.definition.model_dump()
            )
            check_metric(metric, table)
            return snapshot.model_copy(update={"metrics": [*snapshot.metrics, metric]})
        case MetricRemove():
            _metric_index(snapshot, change.metric)
            return snapshot.model_copy(
                update={"metrics": [m for m in snapshot.metrics if m.id != change.metric]}
            )
        case ProposalAccept():
            index = _metric_index(snapshot, change.metric)
            proposed = snapshot.metrics[index].proposed
            if proposed is None:
                raise EditError("이 지표에는 검토할 제안이 없습니다.")
            return _with_metric(
                snapshot, index, proposed.model_copy(update={"proposed": None, "proposed_by": None})
            )
        case ProposalReject():
            index = _metric_index(snapshot, change.metric)
            metric = snapshot.metrics[index]
            return _with_metric(
                snapshot, index, metric.model_copy(update={"proposed": None, "proposed_by": None})
            )
        case TermUpdate():
            terms = [t for t in snapshot.terms if t.term == change.term]
            if not terms:
                raise EditError(f"없는 용어 {change.term}")
            fields = change.model_dump(exclude={"kind", "term"}, exclude_none=True)
            edited = terms[0].model_validate(terms[0].model_dump() | fields)
            return snapshot.model_copy(
                update={"terms": [edited if t.term == change.term else t for t in snapshot.terms]}
            )
        case TermRemove():
            if not any(t.term == change.term for t in snapshot.terms):
                raise EditError(f"없는 용어 {change.term}")
            return snapshot.model_copy(
                update={"terms": [t for t in snapshot.terms if t.term != change.term]}
            )
        case JoinRemove():
            if not any(j.id == change.join for j in snapshot.joins):
                raise EditError(f"없는 조인 {change.join}")
            return snapshot.model_copy(
                update={"joins": [j for j in snapshot.joins if j.id != change.join]}
            )
    raise EditError(f"알 수 없는 변경 {change}")


def _with_metric(
    snapshot: KnowledgeSnapshot, index: int, metric: MetricKnowledge
) -> KnowledgeSnapshot:
    metrics = list(snapshot.metrics)
    metrics[index] = metric
    return snapshot.model_copy(update={"metrics": metrics})


def apply_changes(snapshot: KnowledgeSnapshot, changes: list[Change]) -> KnowledgeSnapshot:
    """All changes in order, or none: the first that cannot apply says which and why."""
    for number, change in enumerate(changes, start=1):
        try:
            snapshot = apply_change(snapshot, change)
        except EditError as error:
            raise EditError(f"변경 {number}: {error}") from error
    return snapshot


# What a re-analysis replays: corrections of what analysis finds. Terms stay by
# themselves, and a proposal is decided once, not again for every new proposal.
_REPLAYED = {
    "table.update",
    "column.update",
    "exclusion.set",
    "metric.update",
    "metric.add",
    "metric.remove",
    "join.remove",
}


class _Edit(BaseModel):
    change: Change


def recorded(snapshot: KnowledgeSnapshot, changes: list[Change]) -> KnowledgeSnapshot:
    """The snapshot with `changes` applied and remembered for replay."""
    applied = apply_changes(snapshot, changes)
    return applied.model_copy(
        update={"edits": [*snapshot.edits, *(c.model_dump(mode="json") for c in changes)]}
    )


def replay(snapshot: KnowledgeSnapshot) -> tuple[KnowledgeSnapshot, list[str]]:
    """Apply the snapshot's recorded edits again, over a new analysis.

    An edit that no longer applies (its table or metric is gone) is skipped and named.
    """
    skipped = []
    for raw in snapshot.edits:
        if raw.get("kind") not in _REPLAYED:
            continue
        change = _Edit.model_validate({"change": raw}).change
        try:
            snapshot = apply_change(snapshot, change)
        except EditError as error:
            skipped.append(f"{raw.get('kind')}: {error}")
    return snapshot, skipped
