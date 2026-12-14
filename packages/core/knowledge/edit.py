"""Edits people make to the knowledge, as changes applied to a snapshot.

A change says what to do in the knowledge's own terms (a table, a column, a metric,
a term). Applying checks it against the snapshot deterministically (the column
exists, a sum is over numbers, a filter value fits its column) so an edit that
could not run is refused before it becomes a version.
"""

import re
from collections import defaultdict
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from core.analysis.interpret import Aggregation, Filter
from core.knowledge import forms
from core.knowledge.forms import Kind as FormKind
from core.knowledge.identifiers import column_parts
from core.knowledge.labels import NAME_LENGTH, a_name, table_families
from core.knowledge.meanings import MEANING_ID, definition, members
from core.knowledge.meanings import check as check_meanings
from core.knowledge.model import (
    NO_SCOPE_PROPOSAL,
    STORED,
    ColumnKnowledge,
    Concept,
    DefinitionStructure,
    FamilyPartition,
    Individual,
    JoinKnowledge,
    KnowledgeSnapshot,
    Language,
    Meaning,
    MeaningDecision,
    MetricComputation,
    MetricKnowledge,
    RelationRealization,
    RelationType,
    RowIdentity,
    TableKnowledge,
    TermKnowledge,
    TermRef,
    TextForm,
)
from core.knowledge.sql import LiteralError, typed
from core.query.join_contract import measured_coverage
from core.sources.value_semantics import ValueDecision, ValueObservation, resolve_value

_NUMERIC = re.compile(r"^(tinyint|smallint|int|integer|bigint|float|real|double|decimal)")


class EditError(ValueError):
    """The change cannot be applied; the message says why, for the user."""


# Where a conversation's (or an evaluation run's) own terms come from: the only terms that
# hold a definition of theirs (TermKnowledge.held).
SESSION_SOURCES = ("conversation:", "evaluation:")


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
    # The value the column writes instead of NULL, as a person confirms it (the one the
    # analysis proposed, or another); `declined_no_value_marker`: one they decline, the
    # proposal or the marker in force, which no later analysis proposes again.
    no_value_marker: str | None = None
    declined_no_value_marker: str | None = None
    value_decision: ValueDecision | None = None
    # The source/column evidence reviewed. Recorded decisions bind this on the server;
    # replay refuses the decision when the evidence changed.
    no_value_basis: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$", exclude_if=lambda value: value is None
    )
    # Whether the column is a lifecycle, its states entered by events, as a person says
    # it: the measured rule (dynamics.lifecycle) decides only where no one has.
    lifecycle: bool | None = None


class ExclusionSet(BaseModel):
    """Leave rows holding `value` out of every figure from the table; `value=None` clears it.
    `scope`: whom the rule is about, as confirmed: "entity" (rows referring to what is
    marked are left out too) or "row" (this table's rows alone); None: as proposed."""

    kind: Literal["exclusion.set"] = "exclusion.set"
    table: str
    column: str
    value: str | None
    scope: Literal["entity", "row"] | None = None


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
    # Another metric of the same table (its id) this one is divided by: a ratio.
    divide_by: str | None = None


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
    divide_by: str | None = None
    # target_column/time_column/divide_by set to None is "no change"; these clear them.
    clear_target: bool = False
    clear_time: bool = False
    clear_divide_by: bool = False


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


class TermAdd(BaseModel):
    """A word someone taught: added, or replacing an earlier one of the same word."""

    kind: Literal["term.add"] = "term.add"
    term: TermKnowledge


class TermUpdate(BaseModel):
    kind: Literal["term.update"] = "term.update"
    term: str
    meaning: str | None = None
    refers: list[TermRef] | None = None
    synonyms: list[str] | None = None
    default_scope: bool | None = None
    # The term as the asker's default filter (TermKnowledge.default_filter); a person's.
    default_filter: bool | None = Field(default=None, exclude_if=lambda value: value is None)


class TermRemove(BaseModel):
    kind: Literal["term.remove"] = "term.remove"
    term: str


class JoinRemove(BaseModel):
    kind: Literal["join.remove"] = "join.remove"
    join: str


class JoinMeasured(BaseModel):
    """A person's join as the data showed it (human_joins.measure): what it is kept as."""

    cardinality: Literal["N:1", "1:1"]
    inner_safe: bool
    # Share of the child rows naming a key that found their parent.
    coverage: float = Field(ge=0, le=1)
    child_rows: int = Field(ge=0)
    matched_rows: int = Field(ge=0)
    measured_at: datetime


class JoinAdd(BaseModel):
    """A join a person names: the child's columns referencing the parent's key. It is
    kept only as measured, as the analysis keeps the joins it finds: the measurement is
    made when the change is (knoria_api: human_joins.measure) and recorded with it, and a
    join the data does not bear out (most child rows finding no parent, a parent key
    repeating) is refused there. A re-analysis keeps it (replayed) unless the analysis
    found the same join itself."""

    kind: Literal["join.add"] = "join.add"
    child_table: str
    parent_table: str
    pairs: list[tuple[str, str]] = Field(min_length=1, max_length=4)
    measured: JoinMeasured | None = None


class ConceptUpdate(BaseModel):
    kind: Literal["concept.update"] = "concept.update"
    concept: str
    label: str | None = None
    synonyms: list[str] | None = None
    # The broader concepts it is a kind of (Concept.broader); [] says none.
    broader: list[str] | None = Field(default=None, exclude_if=lambda value: value is None)


class ConceptAdd(BaseModel):
    kind: Literal["concept.add"] = "concept.add"
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,62}$")
    label: str
    synonyms: list[str] = []
    description: str = ""
    source: str = ""
    broader: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)


class RelationTypeAdd(BaseModel):
    kind: Literal["relation_type.add"] = "relation_type.add"
    relation: RelationType


class RelationTypeRemove(BaseModel):
    kind: Literal["relation_type.remove"] = "relation_type.remove"
    name: str


class RelationRealize(BaseModel):
    """A relation realized by the data between two tables (RelationRealization), reviewed
    like a join: the definitions using it between them are counted from then on."""

    kind: Literal["relation.realize"] = "relation.realize"
    relation: str
    realization: RelationRealization


class RelationUnrealize(BaseModel):
    kind: Literal["relation.unrealize"] = "relation.unrealize"
    relation: str
    domain_table: str
    range_table: str


class IndividualAdd(BaseModel):
    """A named thing a definition speaks of, kept as an item of its own (Individual)."""

    kind: Literal["individual.add"] = "individual.add"
    individual: Individual


class IndividualRemove(BaseModel):
    kind: Literal["individual.remove"] = "individual.remove"
    name: str


class ConceptRemove(BaseModel):
    kind: Literal["concept.remove"] = "concept.remove"
    concept: str


class ConceptMerge(BaseModel):
    """Two names for one thing: `concept`'s columns and names move to `into`."""

    kind: Literal["concept.merge"] = "concept.merge"
    concept: str
    into: str


class ConceptBind(BaseModel):
    """These columns of the table point at one instance of the concept (or stop to)."""

    kind: Literal["concept.bind"] = "concept.bind"
    concept: str
    table: str
    columns: list[str] = Field(min_length=1)


class ConceptUnbind(BaseModel):
    kind: Literal["concept.unbind"] = "concept.unbind"
    concept: str
    table: str
    columns: list[str] = Field(min_length=1)


class CodeSetAttach(BaseModel):
    """The column's values are codes of the set (or, detached, are not): a person's
    decision over what an analysis measured (code_sets.py), kept by every re-analysis."""

    kind: Literal["code_set.attach"] = "code_set.attach"
    code_set: str
    column: str = Field(description="database.table.column")


class RowIdentityAdd(BaseModel):
    """Who a row of the table is where `column` holds `marker`: `instead` (another
    identifier of the same thing), a person's word over what an analysis measured
    (knowledge/row_identity.py): a marker made of digits is found by no analysis."""

    kind: Literal["row_identity.add"] = "row_identity.add"
    table: str
    column: str
    marker: str
    instead: str


class RowIdentityRemove(BaseModel):
    kind: Literal["row_identity.remove"] = "row_identity.remove"
    table: str
    column: str


class DefinitionDecide(BaseModel):
    """Which of two definitions of one figure (DefinitionPair) is the project's: a
    person's decision, the measured days beside it; never a rule (definitions.py)."""

    kind: Literal["definition.decide"] = "definition.decide"
    metrics: tuple[str, str] = Field(description="the pair's two metric ids, as it holds them")
    metric: str = Field(description="the one the project means")


class DefinitionUndecide(BaseModel):
    kind: Literal["definition.undecide"] = "definition.undecide"
    metrics: tuple[str, str]


class FamilyPartitioned(BaseModel):
    """Whether a family's members (labels.table_families, every one of its table ids) are
    disjoint parts of one population: a person's confirmation (`partitioned`) of what was
    measured (`measured`: knowledge/partitions.py, the proposal the review showed), or its
    undoing. Confirmed, a question naming no member reads them all combined (정의 표
    family.combined); undone, it is asked which, as before."""

    kind: Literal["family.partitioned"] = "family.partitioned"
    members: list[str] = Field(min_length=2, description="the family's table ids, all of them")
    partitioned: bool = True
    measured: FamilyPartition | None = None


class CodeSetDetach(BaseModel):
    kind: Literal["code_set.detach"] = "code_set.detach"
    code_set: str
    column: str = Field(description="database.table.column")


class FormSet(BaseModel):
    """A person's words for one item in a language other than the knowledge's base one
    (forms.py): its label, description (a term's meaning) or synonyms there, written for
    the item's base words as they are now. A field left out keeps what the form holds;
    all of them empty clears the form, for generation to write again. A generated form is
    never written over it.

    Not replayed over a re-analysis: the form itself is carried with its item
    (forms.carried), and marked for review where the base words it was written for
    changed; replayed, it would read as written for the new words."""

    kind: Literal["form.set"] = "form.set"
    target: FormKind
    id: str = Field(
        description="the table's id, database.table.column, the metric's id, the concept's "
        "or relation type's name, the relation's id, or the term"
    )
    lang: Language
    label: str | None = None
    description: str | None = None
    synonyms: list[str] | None = None


class MeaningLink(BaseModel):
    """A person's decision that these items name one business meaning (Meaning): its
    names, scope and the evidence they decided on. The id is minted when the change is
    made (meanings.new_meaning_id) and replayed as it is. Linking an existing meaning adds
    members and replaces the fields given; an item of another meaning is refused (unlink
    it first): two meanings are never merged by a link."""

    kind: Literal["meaning.link"] = "meaning.link"
    meaning: str = Field(
        description='the meaning\'s id (meaning_ + 16 hex); "new" in a request: one minted'
    )
    labels: dict[Language, str] | None = None
    alt_labels: dict[Language, list[str]] | None = None
    definition: str | None = None
    scope_note: str | None = None
    services: list[str] | None = None
    broader: str | None = None
    metrics: list[str] = []
    terms: list[str] = []
    concepts: list[str] = []
    evidence: list[str] = Field(min_length=1, description="what the decision rests on")
    decided_by: str
    decided_at: datetime
    # The members' definitions it was decided on, as recorded (never a request's): a
    # replay over a re-analysis keeps them, so a definition changed since is still seen.
    definitions: dict[str, str] | None = Field(default=None, exclude_if=lambda value: value is None)


class MeaningUnlink(BaseModel):
    """Items taken out of a meaning; a meaning left with no item goes with them."""

    kind: Literal["meaning.unlink"] = "meaning.unlink"
    meaning: str
    metrics: list[str] = []
    terms: list[str] = []
    concepts: list[str] = []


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
    | TermAdd
    | TermUpdate
    | TermRemove
    | JoinRemove
    | JoinAdd
    | ConceptUpdate
    | ConceptAdd
    | ConceptRemove
    | ConceptMerge
    | ConceptBind
    | ConceptUnbind
    | RelationTypeAdd
    | RelationTypeRemove
    | RelationRealize
    | RelationUnrealize
    | IndividualAdd
    | IndividualRemove
    | CodeSetAttach
    | CodeSetDetach
    | RowIdentityAdd
    | RowIdentityRemove
    | DefinitionDecide
    | DefinitionUndecide
    | FamilyPartitioned
    | FormSet
    | MeaningLink
    | MeaningUnlink,
    Field(discriminator="kind"),
]

# What a model (the steward) may propose: every kind but a family confirmed partitioned,
# which only a measurement of its keys proposes (knowledge/partitions.py) and only a person
# confirms; its schema is the steward's tool's, unchanged by that kind.
ModelChange = Annotated[
    TableUpdate
    | ColumnUpdate
    | ExclusionSet
    | ExclusionReject
    | MetricUpdate
    | MetricAdd
    | MetricRemove
    | ProposalAccept
    | ProposalReject
    | TermAdd
    | TermUpdate
    | TermRemove
    | JoinRemove
    | ConceptUpdate
    | ConceptAdd
    | ConceptRemove
    | ConceptMerge
    | ConceptBind
    | ConceptUnbind
    | RelationTypeAdd
    | RelationTypeRemove
    | IndividualAdd
    | IndividualRemove
    | CodeSetAttach
    | CodeSetDetach
    | RowIdentityAdd
    | RowIdentityRemove
    | DefinitionDecide
    | DefinitionUndecide
    | FormSet,
    Field(discriminator="kind"),
]


def _table(snapshot: KnowledgeSnapshot, table_id: str) -> TableKnowledge:
    for table in snapshot.tables:
        if table.id == table_id:
            return table
    raise EditError(f"없는 테이블 {table_id}")


def _concept(snapshot: KnowledgeSnapshot, name: str) -> Concept:
    for concept in snapshot.concepts:
        if concept.name == name:
            return concept
    raise EditError(f"없는 개념 {name}")


def _with_concepts(snapshot: KnowledgeSnapshot, concepts: list[Concept]) -> KnowledgeSnapshot:
    return snapshot.model_copy(update={"concepts": sorted(concepts, key=lambda c: c.name)})


def _replace_concept(snapshot: KnowledgeSnapshot, concept: Concept) -> KnowledgeSnapshot:
    return _with_concepts(
        snapshot, [concept if c.name == concept.name else c for c in snapshot.concepts]
    )


def _metric_index(snapshot: KnowledgeSnapshot, metric_id: str) -> int:
    for index, metric in enumerate(snapshot.metrics):
        if metric.id == metric_id:
            return index
    raise EditError(f"없는 지표 {metric_id}")


def _with_table(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> KnowledgeSnapshot:
    return snapshot.model_copy(
        update={"tables": [table if t.id == table.id else t for t in snapshot.tables]}
    )


def _column(snapshot: KnowledgeSnapshot, table_id: str, name: str) -> ColumnKnowledge:
    for column in _table(snapshot, table_id).columns:
        if column.name == name:
            return column
    raise EditError(f"{table_id}에 없는 컬럼 {name}")


def _with_column(
    snapshot: KnowledgeSnapshot, table_id: str, column: str, **update
) -> KnowledgeSnapshot:
    table = _table(snapshot, table_id)
    if not any(c.name == column for c in table.columns):
        raise EditError(f"{table_id}에 없는 컬럼 {column}")
    columns = [c.model_copy(update=update) if c.name == column else c for c in table.columns]
    return _with_table(snapshot, table.model_copy(update={"columns": columns}))


def check_denominator(snapshot: KnowledgeSnapshot, metric: MetricKnowledge) -> None:
    if metric.divide_by is None:
        return
    denominator = next((m for m in snapshot.metrics if m.id == metric.divide_by), None)
    if denominator is None or denominator.id == metric.id:
        raise EditError(f"분모 지표가 없습니다: {metric.divide_by}")
    if denominator.table != metric.table:
        raise EditError("분모 지표는 같은 테이블의 지표여야 합니다.")
    if denominator.divide_by is not None:
        raise EditError("분모 지표가 다시 비율일 수는 없습니다.")
    from core.analysis.interpret import COUNTED_APART
    from core.analysis.metric_validity import counted_apart

    table = next((t for t in snapshot.tables if t.id == metric.table), None)
    entity = [set(c.identifiers) for c in snapshot.concepts]
    apart = counted_apart(
        (metric.aggregation, metric.target_column),
        (denominator.aggregation, denominator.target_column),
        table.grain_columns if table is not None else [],
        lambda a, b: any({f"{metric.table}.{a}", f"{metric.table}.{b}"} <= ids for ids in entity),
        metric.filters,
        denominator.filters,
    )
    if apart:
        raise EditError(f"{COUNTED_APART}: {apart[0]} / {apart[1]}")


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
        if f.op in ("is null", "is not null"):
            continue  # no value to type (else "dep_time is null" is refused)
        for value in f.value if isinstance(f.value, list) else [f.value]:
            try:
                typed(types[f.column], value)
            except LiteralError as error:
                raise EditError(f"조건 {f.column}: {error}") from error


def _no_value_decision(
    project_id: str, table: TableKnowledge, column: ColumnKnowledge, change: ColumnUpdate
) -> dict:
    """What a person's decision on the column's "no value" marker changes: confirmed, it
    is in force and the proposal is settled; declined, neither it nor its proposal is."""
    update: dict = {}
    basis = no_value_basis(table, column)
    if column.proposed_no_value_marker is not None and all(
        observation.value != column.proposed_no_value_marker
        for observation in column.value_observations
    ):
        update["value_observations"] = [
            *column.value_observations,
            ValueObservation(
                value=column.proposed_no_value_marker, share=column.proposed_no_value_share
            ),
        ]
    decisions = list(column.value_decisions)
    declined = column.declined_no_value_markers
    proposal = {
        "proposed_no_value_marker": None,
        "proposed_no_value_share": None,
        "proposed_no_value_marker_by": None,
    }
    if (marker := change.no_value_marker) is not None:
        if resolve_value(
            marker, column.source_description, meanings=column.source_value_meanings
        ).source_conflict:
            raise EditError(
                f"[no_value.source_conflict] {column.name}: {marker!r}는 원천 설명에 "
                "별도의 의미가 제시되어 있습니다. 결측으로 확인하기 전에 원천 근거를 검토하세요."
            )
        try:
            typed(column.type, marker)
        except LiteralError as error:
            raise EditError(f"값 없음 표시: {error}") from error
        declined = [v for v in declined if v != marker]
        update |= {"no_value_marker": marker, **proposal}
        decisions = [d for d in decisions if d.value != marker] + [
            ValueDecision(
                project_id=project_id,
                value=marker,
                meaning="missing",
                basis=basis,
                members=[f"{table.id}.{column.name}"],
                evidence=column.source_description,
            )
        ]
    if (value := change.declined_no_value_marker) is not None:
        decisions = [d for d in decisions if d.value != value or d.meaning == "valid_code"]
        # Older writers removed the candidate from observations before approval.
        # Restore only a value the old proposal actually measured (not an arbitrary
        # rejection supplied by a caller, nor an unmeasured replayed proposal).
        if (
            column.values
            and column.proposed_no_value_marker == value
            and column.proposed_no_value_share is not None
        ):
            update["values"] = list(dict.fromkeys([*column.values, value]))
        if value in (column.proposed_no_value_marker, column.no_value_marker):
            update["no_value_groups"] = {}
        declined = list(dict.fromkeys([*declined, value]))
        if column.no_value_marker == value:
            update["no_value_marker"] = None
        if column.proposed_no_value_marker == value:
            update |= proposal
    if declined != column.declined_no_value_markers:
        update["declined_no_value_markers"] = declined
    if (decision := change.value_decision) is not None:
        if decision.basis != basis:
            raise EditError("[value.basis_changed] 원천 정의나 적용 범위가 바뀌었습니다.")
        if decision.value in {change.no_value_marker, change.declined_no_value_marker}:
            raise EditError("의미 결정과 이전 방식의 표시값 결정은 따로 요청하세요.")
        if f"{table.id}.{column.name}" not in decision.members:
            raise EditError("[value.scope] 검토한 컬럼 집합에 대상 컬럼이 없습니다.")
        resolution = resolve_value(
            decision.value, column.source_description, decision, column.source_value_meanings
        )
        if resolution.state == "conflict":
            raise EditError("[value.source_conflict] 원천 근거와 의미 결정이 충돌합니다.")
        decisions = [d for d in decisions if d.value != decision.value] + [decision]
        if decision.meaning == "missing":
            # Confirmation of meaning is reusable; this flag is not a row/SQL policy.
            update["no_value_marker"] = decision.value
            declined = [value for value in declined if value != decision.value]
            update["declined_no_value_markers"] = declined
        if decision.value == column.proposed_no_value_marker:
            update |= proposal
        if decision.value == column.no_value_marker and decision.meaning in {
            "valid_code",
            "unknown",
        }:
            update["no_value_marker"] = None
    if decisions != column.value_decisions:
        update["value_decisions"] = decisions
    return update


def default_scope_problems(snapshot: KnowledgeSnapshot) -> list[str]:
    """What is wrong with the knowledge's default scopes (TermKnowledge.default_scope):
    one naming no table of a family, a family with more than one. Read from the tables'
    structure (labels.table_families), as the answer reads them."""
    families = {
        t.id: tuple(sorted(m.id for m in f)) for f in table_families(snapshot.tables) for t in f
    }
    problems, claimed = [], defaultdict(list)
    for term in snapshot.terms:
        if not term.default_scope:
            continue
        reached = {families[r.table] for r in term.refers if r.table in families}
        if len(reached) != 1 or len([r for r in term.refers if r.table]) != 1:
            problems.append(
                f"[term.default_scope_no_family] {term.term}: 기본 범위는 같은 구조의 "
                "테이블 묶음 중 테이블 하나를 가리켜야 합니다."
            )
            continue
        claimed[reached.pop()].append(term.term)
    from core.knowledge.partitions import confirmed

    combined = {tuple(sorted(f)) for f in confirmed(snapshot).values()}
    for family, terms in sorted(claimed.items()):
        if family in combined:
            problems.append(
                f"[term.default_scope_partitioned] {', '.join(sorted(terms))}: "
                f"같은 묶음({', '.join(family)})은 합쳐 읽도록 확인되어 기본 범위를 둘 수 "
                "없습니다."
            )
        if len(terms) > 1:
            problems.append(
                f"[term.default_scope_taken] {', '.join(sorted(terms))}: "
                f"같은 묶음({', '.join(family)})의 기본 범위는 하나만 둘 수 있습니다."
            )
    return problems


def default_filter_problems(snapshot: KnowledgeSnapshot) -> list[str]:
    """What is wrong with the knowledge's default filters (TermKnowledge.default_filter):
    a refer not naming a table, a column of it and values that fit the column; a term that
    is also a family's default scope (the two are kept apart); a column two of them hold."""
    problems: list[str] = []
    claimed: dict[tuple[str, str], list[str]] = defaultdict(list)
    tables = {t.id: t for t in snapshot.tables}
    for term in snapshot.terms:
        if not term.default_filter:
            continue
        if term.default_scope:
            problems.append(
                f"[term.default_filter_and_scope] {term.term}: 기본 필터와 기본 범위는 한 "
                "용어에 함께 둘 수 없습니다."
            )
        if not term.refers:
            problems.append(
                f"[term.default_filter_no_refers] {term.term}: 기본 필터는 테이블, 컬럼, "
                "값을 가리켜야 합니다."
            )
        for ref in term.refers:
            if not (ref.table and ref.column and ref.values):
                problems.append(
                    f"[term.default_filter_ref] {term.term}: 기본 필터가 가리키는 것마다 "
                    "테이블, 컬럼, 값을 모두 적어야 합니다."
                )
                continue
            table = tables.get(snapshot.table_aliases.get(ref.table, ref.table))
            if table is None:
                problems.append(f"[term.default_filter_table] {term.term}: 없는 테이블 {ref.table}")
                continue
            column = next((c for c in table.columns if c.name == ref.column), None)
            if column is None:
                problems.append(
                    f"[term.default_filter_column] {term.term}: {table.id}에 없는 컬럼 {ref.column}"
                )
                continue
            for value in ref.values:
                try:
                    typed(column.type, value)
                except LiteralError:
                    problems.append(
                        f"[term.default_filter_value] {term.term}: {value!r}은(는) "
                        f"{table.id}.{column.name}({column.type})의 값이 될 수 없습니다."
                    )
            claimed[(table.id, column.name)].append(term.term)
    for (table_id, column_name), terms in sorted(claimed.items()):
        if len(terms) > 1:
            problems.append(
                f"[term.default_filter_taken] {', '.join(sorted(terms))}: "
                f"{table_id}.{column_name}의 기본 필터는 하나만 둘 수 있습니다."
            )
    return problems


def _one_default(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    if problems := [*default_scope_problems(snapshot), *default_filter_problems(snapshot)]:
        raise EditError(" ".join(problems))
    return snapshot


def _labels(snapshot: KnowledgeSnapshot) -> dict[str, str]:
    """Each label the knowledge names something by, keyed by what it names."""
    found = {f"table {t.id}": t.label for t in snapshot.tables}
    found |= {f"column {t.id}.{c.name}": c.label for t in snapshot.tables for c in t.columns}
    found |= {f"metric {m.id}": m.label for m in snapshot.metrics}
    return found | {f"concept {c.name}": c.label for c in snapshot.concepts}


def label_problems(before: KnowledgeSnapshot, after: KnowledgeSnapshot) -> list[str]:
    """Each label `after` writes that `before` did not and that is no name (labels.a_name,
    the rule an analysis writes labels by): a label already there is not the edit's."""
    was = _labels(before)
    return [
        f"[label.not_a_name] {where}: 라벨은 짧은 이름이어야 합니다"
        f"({NAME_LENGTH}자 이하, 문장이 아닌 것). 설명은 description에 적어 주세요."
        for where, label in _labels(after).items()
        if label != was.get(where) and label.strip() and not a_name(label)
    ]


def apply_change(snapshot: KnowledgeSnapshot, change: Change) -> KnowledgeSnapshot:
    """The snapshot with `change` applied, or EditError saying why it cannot be: a person's
    edit, a replayed one or an accepted proposal writes no label that is no name."""
    from core.knowledge.identifier_references import current_change

    applied = _applied(snapshot, current_change(snapshot, change))
    if problems := label_problems(snapshot, applied):
        raise EditError(" ".join(problems))
    return applied


def _held_by_refers(name: str, structure: DefinitionStructure) -> None:
    """A defined concept read by its refers (a default filter, a default scope) is one they
    say whole (concept_definitions.said_by_refers), never one read in part (review E04)."""
    from core.knowledge.concept_definitions import said_by_refers

    if not said_by_refers(structure):
        raise EditError(f"{name}: 이 정의는 기본 조건으로 쓸 수 없습니다")


def _holds(snapshot: KnowledgeSnapshot, term: TermKnowledge) -> None:
    """`term`'s definition as `snapshot` holds it, refused where the engine decides: one no
    thing can be (its parts named), or said a kind of another it is not, both read whole (no
    words no column says, no condition read only as itself, on the other's side): a kind
    confirmed before a definition changed."""
    from core.knowledge.concept_inference import contradiction, implies, parts_of, why_said

    structure = term.structure
    assert structure is not None
    if why := contradiction(parts_of(snapshot, term)):
        raise EditError(f"{term.term}: 정의가 서로 맞지 않습니다 ({why_said(why)})")
    # Its own parts, not those it is said a kind of (parts_of follows `broader` too).
    own = term.model_copy(update={"structure": structure.model_copy(update={"broader": []})})
    mine = parts_of(snapshot, own)
    by_name = {t.term: t for t in snapshot.terms}
    for wider in structure.broader:
        other = by_name.get(wider)
        if other is None or other.structure is None:
            continue
        theirs = parts_of(snapshot, other)
        if not theirs.words and not theirs.other and not implies(mine, theirs):
            raise EditError(f"{term.term}: 정의가 {wider}의 한 종류가 아닙니다")


def _users_of(snapshot: KnowledgeSnapshot, name: str) -> list[str]:
    """What rests on the defined concept `name`, case aside: the definitions made of it, said
    a kind of it or related to it, and the named things said one of it (review M09: one rule
    for removing it and for replacing it by a word of no definition)."""
    key = name.casefold()
    users = [
        t.term
        for t in snapshot.terms
        if t.structure is not None
        and t.term.casefold() != key
        and key
        in {
            n.casefold()
            for n in (
                *t.structure.uses,
                *t.structure.broader,
                *(r.target for r in t.structure.relations if r.target_kind == "term"),
            )
        }
    ]
    return users + [i.name for i in snapshot.individuals if (i.kind_of or "").casefold() == key]


def _resting_on(snapshot: KnowledgeSnapshot, name: str) -> list[TermKnowledge]:
    """The defined concepts made of `name`, or said a kind of it, however far, read as the
    query reads names (case aside): what a change of its definition changes too."""
    found: list[TermKnowledge] = []
    reached = {name.casefold()}
    changed = True
    while changed:
        changed = False
        for t in snapshot.terms:
            if t.structure is None or t in found or t.term.casefold() in reached:
                continue
            if reached & {u.casefold() for u in [*t.structure.uses, *t.structure.broader]}:
                found.append(t)
                reached.add(t.term.casefold())
                changed = True
    return found


def _defined(snapshot: KnowledgeSnapshot, term: TermKnowledge) -> TermKnowledge:
    """A term defined in words as it is kept: its refers made from its structure, the one
    place they are (concept_definitions.refers_of), every table and column it names one
    of the catalog's."""
    if term.structure is None:
        return term
    from core.knowledge.concept_definitions import refers_of
    from core.knowledge.model import normalized, structure_problems

    # Each condition kept as one reading of it (normalized: "IN", "= [a, b]").
    structure = term.structure.model_copy(
        update={
            "conditions": [normalized(c) for c in term.structure.conditions],
            "related_rows": [
                r.model_copy(update={"conditions": [normalized(c) for c in r.conditions]})
                for r in term.structure.related_rows
            ],
            "relations": [
                r.model_copy(update={"conditions": [normalized(c) for c in r.conditions]})
                for r in term.structure.relations
            ],
        }
    )
    term = term.model_copy(update={"structure": structure})

    if problems := structure_problems(structure):
        raise EditError(f"{term.term}: 정의를 읽을 수 없습니다 ({'; '.join(problems)})")
    if term.default_filter or term.default_scope:
        _held_by_refers(term.term, structure)
    for table, column in [
        *((c.table, c.column) for c in structure.conditions),
        *((c.table, c.column) for r in structure.related_rows for c in r.conditions),
        *((r.table, r.time_column) for r in structure.related_rows if r.time_column),
        *((c.table, c.column) for r in structure.relations for c in r.conditions),
    ]:
        _column(snapshot, _table(snapshot, table).id, column)
    if structure.table is not None:
        _table(snapshot, structure.table)
    defined = {t.term: t for t in snapshot.terms}
    for used in [*structure.uses, *structure.broader]:
        if used == term.term or used not in defined:
            raise EditError(f"{term.term}: 정의에 쓴 개념 {used}이(가) 없습니다")
    # No definition made, however far, of itself.
    seen, waiting = set(), [*structure.uses, *structure.broader]
    while waiting:
        used = waiting.pop()
        if used == term.term:
            raise EditError(f"{term.term}: 정의가 자기 자신을 거쳐 이어집니다")
        if used in seen or used not in defined:
            continue
        seen.add(used)
        found = defined[used].structure
        waiting.extend([*found.uses, *found.broader] if found else [])
    # Each relation one the knowledge holds, to a thing it holds (or the term itself).
    relations = {r.name for r in snapshot.relation_types}
    targets = {
        "concept": {c.name for c in snapshot.concepts},
        "term": set(defined) | {term.term},
        "individual": {i.name for i in snapshot.individuals},
    }
    for related in structure.relations:
        if related.relation not in relations:
            raise EditError(f"{term.term}: 정의에 쓴 관계 {related.relation}이(가) 없습니다")
        if related.target not in targets[related.target_kind]:
            raise EditError(f"{term.term}: 정의에 쓴 {related.target}이(가) 없습니다")
    with_it = snapshot.model_copy(
        update={"terms": [*(t for t in snapshot.terms if t.term != term.term), term]}
    )
    _holds(with_it, term)
    return term.model_copy(update={"refers": refers_of(structure)})


def _applied(snapshot: KnowledgeSnapshot, change: Change) -> KnowledgeSnapshot:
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
                    "lifecycle": change.lifecycle,
                }.items()
                if v is not None
            }
            column = _column(snapshot, change.table, change.column)
            if change.value_decision is not None:
                decision = change.value_decision
                if decision.project_id != snapshot.project_id:
                    raise EditError("[value.scope] 다른 프로젝트의 의미 결정을 적용할 수 없습니다.")
                if decision.rule_id:
                    for known_table in snapshot.tables:
                        for known_column in known_table.columns:
                            for known in known_column.value_decisions:
                                if known.rule_id != decision.rule_id:
                                    continue
                                if (
                                    set(known.members) != set(decision.members)
                                    or known.meaning != decision.meaning
                                    or known_table.source_id
                                    != _table(snapshot, change.table).source_id
                                ):
                                    raise EditError(
                                        "[value.scope] 규약 범위 확장은 별도 승인이 필요합니다."
                                    )
                for member in change.value_decision.members:
                    try:
                        target, name = member.rsplit(".", 1)
                        member_table = _table(snapshot, target)
                        member_column = _column(snapshot, target, name)
                    except (ValueError, EditError) as error:
                        raise EditError(
                            "[value.scope] 적용 대상 컬럼을 확인할 수 없습니다."
                        ) from error
                    if member_table.source_id != _table(snapshot, change.table).source_id:
                        raise EditError("[value.scope] 규약은 승인한 소스 범위를 넘을 수 없습니다.")
                    if member_column.type != column.type:
                        raise EditError("[value.scope] 타입이 다른 컬럼은 별도로 검토하세요.")
            if change.no_value_basis is not None and change.no_value_basis != no_value_basis(
                _table(snapshot, change.table), column
            ):
                raise EditError(
                    f"[no_value.basis_changed] {column.name}: 원천 정의나 컬럼 구조가 "
                    "달라졌습니다. 값 없음 판단을 다시 검토하세요."
                )
            update |= _no_value_decision(
                snapshot.project_id, _table(snapshot, change.table), column, change
            )
            updated = _with_column(snapshot, change.table, change.column, **update)
            if change.declined_no_value_marker is not None:
                table = _table(updated, change.table)
                approved_identities = {
                    (entry.get("column"), entry.get("marker"), entry.get("instead"))
                    for entry in snapshot.edits
                    if entry.get("kind") == "row_identity.add"
                    and snapshot.table_aliases.get(entry.get("table", ""), entry.get("table"))
                    == table.id
                }
                # A measured fallback based on a rejected marker cannot keep changing
                # counting identity after that marker was rejected.
                updated = _with_table(
                    updated,
                    table.model_copy(
                        update={
                            "row_identities": [
                                identity
                                for identity in table.row_identities
                                if (identity.column, identity.marker)
                                != (change.column, change.declined_no_value_marker)
                                or (identity.column, identity.marker, identity.instead)
                                in approved_identities
                            ]
                        }
                    ),
                )
            return updated
        case ExclusionSet():
            table = _table(snapshot, change.table)
            if change.value is not None:
                kind = next((c.type for c in table.columns if c.name == change.column), None)
                if kind is None:
                    raise EditError(f"{change.table}에 없는 컬럼 {change.column}")
                try:
                    typed(kind, change.value)
                except LiteralError as error:
                    raise EditError(f"제외 값: {error}") from error
            return _with_column(
                snapshot,
                change.table,
                change.column,
                excludes_rows_when=change.value,
                proposed_exclusion=None,
                proposed_exclusion_by=None,
                exclusion_scope=change.scope if change.value is not None else None,
                # Decided (confirmed, or cleared with the rule): no longer a proposal.
                **(NO_SCOPE_PROPOSAL if change.scope is not None or change.value is None else {}),
            )
        case ExclusionReject():
            column = _column(snapshot, change.table, change.column)
            declined = column.declined_exclusions
            if column.proposed_exclusion is not None:
                declined = list(dict.fromkeys([*declined, column.proposed_exclusion]))
            return _with_column(
                snapshot,
                change.table,
                change.column,
                proposed_exclusion=None,
                proposed_exclusion_by=None,
                declined_exclusions=declined,
                # Whom a declined rule would be about is moot; one in force keeps its own.
                **(NO_SCOPE_PROPOSAL if column.excludes_rows_when is None else {}),
            )
        case MetricUpdate():
            index = _metric_index(snapshot, change.metric)
            metric = snapshot.metrics[index]
            names = ("label", "description", "synonyms", "aggregation", "target_column")
            names += ("filters", "time_column", "divide_by")
            fields = {n: getattr(change, n) for n in names if getattr(change, n) is not None}
            if change.clear_target:
                fields["target_column"] = None
            if change.clear_time:
                fields["time_column"] = None
            if change.clear_divide_by:
                fields["divide_by"] = None
            defined = ("aggregation", "target_column", "filters", "time_column", "divide_by")
            if any(fields.get(n, getattr(metric, n)) != getattr(metric, n) for n in defined):
                # What it computes changed, checked below: the analysis's verdict no longer
                # applies, nor what it measured of the old definition (its time semantics,
                # measured again at the next analysis), nor why that verdict was missing.
                # A new name alone leaves them as they were.
                fields |= {
                    "status": "valid",
                    "problems": [],
                    "unverified": None,
                    "time_semantics": None,
                }
            edited = metric.model_copy(update=fields)
            if computation(edited) != computation(metric):
                edited = edited.model_copy(
                    update={
                        "declined": [
                            value for value in metric.declined if value != computation(edited)
                        ]
                    }
                )
            check_metric(edited, _table(snapshot, metric.table))
            existing_missing = (
                metric.divide_by is not None
                and edited.divide_by == metric.divide_by
                and not any(m.id == metric.divide_by for m in snapshot.metrics)
            )
            if not existing_missing:
                check_denominator(snapshot, edited)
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
            check_denominator(snapshot, metric)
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
            declined = snapshot.metrics[index].declined
            # Its words in other languages stay with it, settled against the words it takes.
            worded = snapshot.metrics[index].i18n
            return _with_metric(
                snapshot,
                index,
                proposed.model_copy(
                    update={
                        "proposed": None,
                        "proposed_by": None,
                        "declined": declined,
                        "i18n": worded,
                    }
                ),
            )
        case ProposalReject():
            # Declined once, the definition is remembered: a re-analysis does not ask again.
            index = _metric_index(snapshot, change.metric)
            metric = snapshot.metrics[index]
            declined = metric.declined
            if metric.proposed is not None:
                declined = [
                    *declined,
                    # The computation of the declined definition, not the metric around it.
                    computation(metric.proposed),
                ]
            return _with_metric(
                snapshot,
                index,
                metric.model_copy(
                    update={"proposed": None, "proposed_by": None, "declined": declined}
                ),
            )
        case TermAdd():
            if change.term.held is not None and not change.term.source.startswith(SESSION_SOURCES):
                # A definition held of a conversation (core.query.held) is its own: never
                # the project's through a change.
                raise EditError(f"{change.term.term}: 대화에서 정한 정의는 지식에 넣지 않습니다")
            others = [t for t in snapshot.terms if t.term.casefold() != change.term.term.casefold()]
            # A defined concept others rest on, replaced by a word of no definition: they
            # would mean what no definition says (review N11). Defined again, or they first.
            if change.term.structure is None and (users := _users_of(snapshot, change.term.term)):
                said = ", ".join(users)
                raise EditError(f"{change.term.term}: 정의 {said}이(가) 이 개념을 씁니다")
            added = snapshot.model_copy(
                update={"terms": [*others, _defined(snapshot, change.term)]}
            )
            # Defined again: those resting on it read it as it is now, and hold (review E05:
            # one made of it turned to no thing, one said a kind of it that is no more).
            for resting in _resting_on(added, change.term.term):
                _holds(added, resting)
            return _one_default(added)
        case TermUpdate():
            terms = [t for t in snapshot.terms if t.term == change.term]
            if not terms:
                raise EditError(f"없는 용어 {change.term}")
            fields = change.model_dump(exclude={"kind", "term"}, exclude_none=True)
            if terms[0].structure is not None and (
                fields.get("default_filter") or fields.get("default_scope")
            ):
                _held_by_refers(terms[0].term, terms[0].structure)
            if terms[0].structure is not None and {"meaning", "refers"} & set(fields):
                # Its sentence and refers are its structure's (_defined): changed apart from
                # it, two paths would read two definitions. It is defined again (TermAdd).
                raise EditError(f"{change.term}: 정의한 개념은 다시 정의해서 바꿉니다")
            edited = terms[0].model_validate(terms[0].model_dump() | fields, context=STORED)
            return _one_default(
                snapshot.model_copy(
                    update={
                        "terms": [edited if t.term == change.term else t for t in snapshot.terms]
                    }
                )
            )
        case RowIdentityAdd() | RowIdentityRemove():
            table = _table(snapshot, change.table)
            _column(snapshot, table.id, change.column)
            kept = [r for r in table.row_identities if r.column != change.column]
            if isinstance(change, RowIdentityAdd):
                _column(snapshot, table.id, change.instead)
                if change.instead == change.column:
                    raise EditError(f"{change.column}: 대신할 컬럼은 다른 컬럼이어야 합니다")
                said = RowIdentity(
                    column=change.column, marker=change.marker, instead=change.instead
                )
                kept.append(said)
            proposals = table.proposed_row_identities
            if isinstance(change, RowIdentityAdd):
                proposals = [
                    r
                    for r in proposals
                    if (r.column, r.marker, r.instead) != (said.column, said.marker, said.instead)
                ]
            return _with_table(
                snapshot,
                table.model_copy(
                    update={"row_identities": kept, "proposed_row_identities": proposals}
                ),
            )
        case FamilyPartitioned():
            return _family_partitioned(snapshot, change)
        case DefinitionDecide() | DefinitionUndecide():
            pairs = list(snapshot.definition_pairs)
            at = next((i for i, p in enumerate(pairs) if p.metrics == tuple(change.metrics)), None)
            if at is None:
                named = ", ".join(change.metrics)
                raise EditError(f"{named}: 같은 수치의 두 정의로 잰 짝이 없습니다")
            decided = change.metric if isinstance(change, DefinitionDecide) else None
            if decided is not None and decided not in change.metrics:
                raise EditError(f"{decided}: 이 짝의 지표가 아닙니다")
            pairs[at] = pairs[at].model_copy(update={"decided": decided})
            return snapshot.model_copy(update={"definition_pairs": pairs})
        case CodeSetAttach() | CodeSetDetach():
            code_set = next((c for c in snapshot.code_sets if c.id == change.code_set), None)
            if code_set is None:
                raise EditError(f"없는 코드 묶음 {change.code_set}")
            table_id, name = column_parts(change.column)
            _column(snapshot, table_id, name)
            others = [c for c in code_set.columns if c != change.column]
            columns = [*others, change.column] if isinstance(change, CodeSetAttach) else others
            updated = code_set.model_copy(update={"columns": columns})
            return snapshot.model_copy(
                update={
                    "code_sets": [updated if c.id == code_set.id else c for c in snapshot.code_sets]
                }
            )
        case TermRemove():
            if not any(t.term == change.term for t in snapshot.terms):
                raise EditError(f"없는 용어 {change.term}")
            # A concept another definition is made of, said a kind of, or related to: removed,
            # that one would mean something else. Each is defined again first, or removed first.
            users = _users_of(snapshot, change.term)
            if users:
                raise EditError(f"{change.term}: 정의 {', '.join(users)}이(가) 이 개념을 씁니다")
            return snapshot.model_copy(
                update={"terms": [t for t in snapshot.terms if t.term != change.term]}
            )
        case JoinAdd():
            return _join_added(snapshot, change)
        case JoinRemove():
            if not any(j.id == change.join for j in snapshot.joins):
                raise EditError(f"없는 조인 {change.join}")
            return snapshot.model_copy(
                update={"joins": [j for j in snapshot.joins if j.id != change.join]}
            )
        case ConceptUpdate():
            concept = _concept(snapshot, change.concept)
            fields = change.model_dump(exclude={"kind", "concept"}, exclude_none=True)
            if change.broader is not None:
                _broader_holds(snapshot, change.concept, change.broader)
            return _replace_concept(snapshot, concept.model_copy(update=fields))
        case ConceptAdd():
            if any(c.name == change.name for c in snapshot.concepts):
                if change.source.startswith("document:"):
                    # Every document proposes the kinds it needs; one is enough.
                    return snapshot
                if change.source.startswith("collection:") and any(
                    c.name == change.name and c.description == change.description
                    for c in snapshot.concepts
                ):
                    return snapshot
                raise EditError(f"이미 있는 개념 {change.name}")
            added = Concept(**change.model_dump(exclude={"kind"}))
            if added.broader:
                _broader_holds(snapshot, added.name, added.broader)
            return _with_concepts(snapshot, [*snapshot.concepts, added])
        case ConceptRemove():
            _concept(snapshot, change.concept)
            referring = [
                r.name for r in snapshot.relation_types if change.concept in (r.domain, r.range)
            ]
            if referring:
                raise EditError(f"개념을 참조하는 관계를 먼저 삭제하세요: {', '.join(referring)}")
            # A definition related to it, or a named thing said one of it (review E09).
            users = [
                t.term
                for t in snapshot.terms
                if t.structure is not None
                and any(
                    r.target_kind == "concept" and r.target == change.concept
                    for r in t.structure.relations
                )
            ] + [i.name for i in snapshot.individuals if i.kind_of == change.concept]
            if users:
                raise EditError(f"{change.concept}: 정의 {', '.join(users)}이(가) 이 개념을 씁니다")
            return _with_concepts(
                snapshot, [c for c in snapshot.concepts if c.name != change.concept]
            )
        case ConceptMerge():
            gone, into = _concept(snapshot, change.concept), _concept(snapshot, change.into)
            if gone.name == into.name:
                raise EditError("같은 개념끼리는 합칠 수 없습니다.")
            merged = into.model_copy(
                update={
                    "identifiers": sorted({*into.identifiers, *gone.identifiers}),
                    "synonyms": sorted({*into.synonyms, gone.label, *gone.synonyms} - {into.label}),
                }
            )
            kept = [merged if c.name == into.name else c for c in snapshot.concepts]
            relations = [
                r.model_copy(
                    update={
                        "domain": into.name if r.domain == gone.name else r.domain,
                        "range": into.name if r.range == gone.name else r.range,
                    }
                )
                for r in snapshot.relation_types
            ]

            # Definitions related to it, and named things said one of it, now of the one kept.
            def moved(term: TermKnowledge) -> TermKnowledge:
                structure = term.structure
                if structure is None or not any(
                    r.target_kind == "concept" and r.target == gone.name
                    for r in structure.relations
                ):
                    return term
                return term.model_copy(
                    update={
                        "structure": structure.model_copy(
                            update={
                                "relations": [
                                    r.model_copy(update={"target": into.name})
                                    if r.target_kind == "concept" and r.target == gone.name
                                    else r
                                    for r in structure.relations
                                ]
                            }
                        )
                    }
                )

            individuals = [
                i.model_copy(update={"kind_of": into.name}) if i.kind_of == gone.name else i
                for i in snapshot.individuals
            ]
            return _with_concepts(
                snapshot.model_copy(
                    update={
                        "relation_types": relations,
                        "terms": [moved(t) for t in snapshot.terms],
                        "individuals": individuals,
                    }
                ),
                [c for c in kept if c.name != gone.name],
            )
        case ConceptBind() | ConceptUnbind():
            concept = _concept(snapshot, change.concept)
            table = _table(snapshot, change.table)
            names = {c.name for c in table.columns}
            for column in change.columns:
                if column not in names:
                    raise EditError(f"{table.id}에 없는 컬럼 {column}")
            refs = {f"{table.id}.{c}" for c in change.columns}
            if isinstance(change, ConceptBind):
                identifiers = sorted({*concept.identifiers, *refs})
            else:
                if not refs & set(concept.identifiers):
                    raise EditError(
                        f"{concept.label}의 식별 컬럼이 아닙니다. 측정된 조인으로 이어졌다면 "
                        "그 조인을 지우세요."
                    )
                identifiers = [i for i in concept.identifiers if i not in refs]
            return _replace_concept(
                snapshot, concept.model_copy(update={"identifiers": identifiers})
            )
        case RelationTypeAdd():
            relation = change.relation
            if any(r.name == relation.name for r in snapshot.relation_types):
                if relation.source.startswith("document:"):
                    return snapshot
                if relation.source.startswith("collection:") and any(
                    r.name == relation.name
                    and (r.domain, r.range, r.description)
                    == (relation.domain, relation.range, relation.description)
                    for r in snapshot.relation_types
                ):
                    return snapshot
                raise EditError(f"이미 있는 관계 {relation.name}")
            # An end not said ("" ) is any: a relation a definition named before its ends are.
            for end in (relation.domain, relation.range):
                if end:
                    _concept(snapshot, end)
            return snapshot.model_copy(
                update={"relation_types": [*snapshot.relation_types, relation]}
            )
        case RelationRealize() | RelationUnrealize():
            return _realized(snapshot, change)
        case IndividualAdd():
            return _individual_added(snapshot, change.individual)
        case IndividualRemove():
            if not any(i.name == change.name for i in snapshot.individuals):
                raise EditError(f"없는 개체 {change.name}")
            users = [
                t.term
                for t in snapshot.terms
                if t.structure
                and any(
                    r.target_kind == "individual" and r.target == change.name
                    for r in t.structure.relations
                )
            ]
            if users:
                raise EditError(f"{change.name}: 정의 {', '.join(users)}이(가) 이 개체를 씁니다")
            return snapshot.model_copy(
                update={"individuals": [i for i in snapshot.individuals if i.name != change.name]}
            )
        case MeaningLink() | MeaningUnlink():
            return _meanings(snapshot, change)
        case FormSet():
            return _form_set(snapshot, change)
        case RelationTypeRemove():
            if not any(r.name == change.name for r in snapshot.relation_types):
                raise EditError(f"없는 관계 {change.name}")
            users = [
                t.term
                for t in snapshot.terms
                if t.structure and any(r.relation == change.name for r in t.structure.relations)
            ]
            if users:
                raise EditError(f"{change.name}: 정의 {', '.join(users)}이(가) 이 관계를 씁니다")
            return snapshot.model_copy(
                update={
                    "relation_types": [r for r in snapshot.relation_types if r.name != change.name]
                }
            )
    raise EditError(f"알 수 없는 변경 {change}")


def _realized(
    snapshot: KnowledgeSnapshot, change: RelationRealize | RelationUnrealize
) -> KnowledgeSnapshot:
    """A relation's realization between two tables added, or taken away. One is added only
    between two tables of one source (one query reads both) that each have coordinates."""
    relation = next((r for r in snapshot.relation_types if r.name == change.relation), None)
    if relation is None:
        raise EditError(f"없는 관계 {change.relation}")
    if isinstance(change, RelationUnrealize):
        kept = [
            r
            for r in relation.realizations
            if (r.domain_table, r.range_table) != (change.domain_table, change.range_table)
        ]
        if len(kept) == len(relation.realizations):
            raise EditError(
                f"{relation.name}: {change.domain_table}와(과) {change.range_table} 사이의 "
                "실현이 없습니다"
            )
    else:
        found = change.realization
        ends = [_table(snapshot, found.domain_table), _table(snapshot, found.range_table)]
        for table in ends:
            if table.geo is None:
                raise EditError(f"{table.id}: 좌표 컬럼(위도·경도)이 없어 거리를 잴 수 없습니다")
        if ends[0].source_id != ends[1].source_id:
            raise EditError(
                f"{relation.name}: {found.domain_table}와(과) {found.range_table}은(는) 서로 "
                "다른 소스의 테이블이라 한 질의로 거리를 잴 수 없습니다"
            )
        if any(
            (r.domain_table, r.range_table) == (found.domain_table, found.range_table)
            for r in relation.realizations
        ):
            raise EditError(
                f"{relation.name}: {found.domain_table}와(과) {found.range_table} 사이의 "
                "실현이 이미 있습니다"
            )
        kept = [*relation.realizations, found]
    realized = relation.model_copy(update={"realizations": kept})
    return snapshot.model_copy(
        update={
            "relation_types": [
                realized if r.name == relation.name else r for r in snapshot.relation_types
            ]
        }
    )


def _individual_added(snapshot: KnowledgeSnapshot, individual: Individual) -> KnowledgeSnapshot:
    """A named thing added, or one of the same name said again (its words, what it is one
    of): one item, every definition naming it points to it."""
    if not individual.name.strip():
        raise EditError("개체의 이름이 비어 있습니다")
    if (
        individual.kind_of
        and not any(c.name == individual.kind_of for c in snapshot.concepts)
        and not any(t.term == individual.kind_of for t in snapshot.terms)
    ):
        raise EditError(f"{individual.name}: 없는 개념 {individual.kind_of}")
    kept = [i for i in snapshot.individuals if i.name != individual.name]
    return snapshot.model_copy(update={"individuals": [*kept, individual]})


def _family_partitioned(
    snapshot: KnowledgeSnapshot, change: FamilyPartitioned
) -> KnowledgeSnapshot:
    """The family confirmed partitioned with the measurement it was confirmed on, or undone."""
    from core.knowledge.partitions import partition_problems

    members = sorted(change.members)
    kept = [p for p in snapshot.partitioned_families if sorted(p.members) != members]
    if not change.partitioned:
        if len(kept) == len(snapshot.partitioned_families):
            raise EditError(f"{', '.join(members)}: 합쳐 읽도록 확인된 묶음이 아닙니다")
        return snapshot.model_copy(update={"partitioned_families": kept})
    if problems := partition_problems(snapshot, members, change.measured):
        raise EditError(" ".join(problems))
    assert change.measured is not None
    measured = change.measured
    if measured.whole:
        from core.knowledge.partitions import family_of
        from core.knowledge.small_partitions import schema

        # Stored in the current form: a proof read in its old id form (small_partitions.
        # current) is kept as the hash of the same family, not of the ids it had.
        family = family_of(snapshot, members) or []
        measured = measured.model_copy(
            update={"whole": {**measured.whole, "schema": schema(snapshot, family)}}, deep=True
        )
    # In its place when confirmed again (a re-analysis carrying the edit): applied twice,
    # the families read as applied once (lost_edits compares the snapshots whole).
    families = [
        measured if sorted(p.members) == members else p for p in snapshot.partitioned_families
    ]
    if len(kept) == len(families):
        families.append(measured)
    return snapshot.model_copy(update={"partitioned_families": families})


def _form_set(snapshot: KnowledgeSnapshot, change: FormSet) -> KnowledgeSnapshot:
    """The item's form in the change's language, as the person wrote it (forms.edited)."""
    if change.lang == snapshot.base_language:
        raise EditError(
            "기본 언어의 이름과 설명은 항목 자체를 고쳐 주세요. 다른 언어의 표현만 따로 둡니다."
        )
    item = forms.find(snapshot, change.target, change.id)
    if item is None:
        raise EditError(f"없는 항목 {change.target} {change.id}")
    if change.label is not None and change.label.strip() and not a_name(change.label):
        raise EditError(
            f"[label.not_a_name] {change.id}: 라벨은 짧은 이름이어야 합니다"
            f"({NAME_LENGTH}자 이하, 문장이 아닌 것). 설명은 description에 적어 주세요."
        )
    form = forms.edited(
        item,
        change.lang,
        label=change.label,
        description=change.description,
        synonyms=change.synonyms,
    )

    def rebuild(
        kind: forms.TextKind, id_: str, _: str, held: dict[str, TextForm]
    ) -> dict[str, TextForm]:
        if (kind, id_) != (item.kind, item.id):
            return held
        if form is None:
            held.pop(change.lang, None)
        else:
            held[change.lang] = form
        return held

    return forms.rebuilt(snapshot, rebuild)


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
    "join.add",
    "table.update",
    "column.update",
    "exclusion.set",
    "metric.update",
    "metric.add",
    "metric.remove",
    "join.remove",
    "concept.update",
    "concept.add",
    "concept.remove",
    "concept.merge",
    "concept.bind",
    "concept.unbind",
    "code_set.attach",
    "code_set.detach",
    "row_identity.add",
    "row_identity.remove",
    "definition.decide",
    "definition.undecide",
    "family.partitioned",
    "meaning.link",
    "meaning.unlink",
}


class _Edit(BaseModel):
    change: Change


def recorded(snapshot: KnowledgeSnapshot, changes: list[Change]) -> KnowledgeSnapshot:
    """The snapshot with `changes` applied and remembered for replay.

    An accepted proposal is remembered as the definition it took: replayed as "accept",
    it would take whatever the next analysis proposes, or be skipped; replayed as the
    definition, it outlives the earlier corrections it replaced.
    """
    applied = apply_changes(snapshot, changes)
    kept, at = [], snapshot
    for change in changes:
        kept.append(_as_decided(at, change).model_dump(mode="json"))
        at = apply_change(at, change)
    return applied.model_copy(update={"edits": [*snapshot.edits, *kept]})


def _as_decided(snapshot: KnowledgeSnapshot, change: Change) -> Change:
    from core.knowledge.identifier_references import current_change

    # Preview and apply resolve aliases; bind and record the very same target.
    change = current_change(snapshot, change)
    if isinstance(change, ColumnUpdate) and (
        change.no_value_marker is not None
        or change.declined_no_value_marker is not None
        or change.value_decision is not None
    ):
        return change.model_copy(
            update={
                "no_value_basis": no_value_basis(
                    _table(snapshot, change.table), _column(snapshot, change.table, change.column)
                )
            }
        )
    if isinstance(change, MeaningLink) and change.definitions is None:
        # Recorded with the definitions it was decided on (as applying it now writes them).
        linked = apply_change(snapshot, change)
        meaning = next(m for m in linked.meanings if m.id == change.meaning)
        return change.model_copy(update={"definitions": meaning.decision.definitions})
    if not isinstance(change, ProposalAccept):
        return change
    proposed = snapshot.metrics[_metric_index(snapshot, change.metric)].proposed
    assert proposed is not None  # apply_changes refused it otherwise
    return MetricUpdate(
        metric=change.metric,
        label=proposed.label,
        description=proposed.description,
        synonyms=proposed.synonyms,
        aggregation=proposed.aggregation,
        target_column=proposed.target_column,
        filters=proposed.filters,
        time_column=proposed.time_column,
        divide_by=proposed.divide_by,
        clear_target=proposed.target_column is None,
        clear_time=proposed.time_column is None,
        clear_divide_by=proposed.divide_by is None,
    )


def no_value_basis(table: TableKnowledge, column: ColumnKnowledge) -> str:
    """Stable across samples, labels and translations; scoped to physical source."""
    from core.knowledge.value_semantics import column_basis

    return column_basis(table, column)


def computation(metric: MetricKnowledge) -> MetricComputation:
    """What a metric computes, apart from what it is called and where it stands."""
    return MetricComputation.model_validate(
        metric.model_dump(include=set(MetricComputation.model_fields))
    )


# What names the thing an update edits, not what the edit changes of it.
_TARGET = {"kind", "table", "column", "metric", "concept"}


def _label_taken(change: Change) -> tuple[Change, str, bool] | None:
    """A recorded edit's label that is no name (labels.a_name: an edit made before the
    rule), taken out: the edit without it, the label, and whether the label was all the
    edit changed. None when its label is a name, or it has none."""
    match change:
        case TableUpdate() | ColumnUpdate() | MetricUpdate() | ConceptUpdate():
            if change.label is None or a_name(change.label):
                return None
            rest = change.model_copy(update={"label": None})
            alone = not set(rest.model_dump(exclude_defaults=True)) - _TARGET
            return rest, change.label, alone
        case MetricAdd() if not a_name(change.definition.label):
            named = change.definition.model_copy(update={"label": change.name})
            return change.model_copy(update={"definition": named}), change.definition.label, False
        case ConceptAdd() if not a_name(change.label):
            return change.model_copy(update={"label": change.name}), change.label, False
    return None


def _as_description(
    snapshot: KnowledgeSnapshot, change: Change, text: str
) -> tuple[KnowledgeSnapshot, bool]:
    """`text` as the description of what `change` edits, where that has none, and whether
    it was: what an analysis does with a label that is no name (assemble._described)."""
    where = _where(change)
    match change:
        case TableUpdate() if not _table(snapshot, where).description:
            return apply_change(snapshot, TableUpdate(table=where, description=text)), True
        case ColumnUpdate() if not _column(snapshot, change.table, change.column).description:
            described = ColumnUpdate(table=change.table, column=change.column, description=text)
            return apply_change(snapshot, described), True
        case MetricUpdate() | MetricAdd() if not snapshot.metrics[
            _metric_index(snapshot, where)
        ].description:
            return apply_change(snapshot, MetricUpdate(metric=where, description=text)), True
        case ConceptUpdate() | ConceptAdd() if not _concept(snapshot, where).description:
            described = [
                c.model_copy(update={"description": text}) if c.name == where else c
                for c in snapshot.concepts
            ]
            return _with_concepts(snapshot, described), True
    return snapshot, False


def replay(snapshot: KnowledgeSnapshot) -> tuple[KnowledgeSnapshot, list[str]]:
    """Apply the snapshot's recorded edits again, over a new analysis.

    An edit that no longer applies (its table or metric is gone) is skipped and named. An
    edit made before labels were held to be names (labels.a_name) is applied without a
    label that is none, as an analysis writes one (to the description when that is empty,
    dropped otherwise), and said: a person's other decisions in it stand.
    """
    skipped = []
    for raw in snapshot.edits:
        if raw.get("kind") not in _REPLAYED:
            continue
        change = _Edit.model_validate({"change": raw}, context=STORED).change
        if isinstance(change, ConceptMerge | ConceptRemove) and not any(
            c.name == change.concept for c in snapshot.concepts
        ):
            continue  # already gone: a re-analysis that kept the names folded it in
        taken = _label_taken(change)
        if taken is not None and taken[2]:
            skipped.append(
                f"{raw.get('kind')}: [label.not_a_name] replayed edit {_where(change)}: "
                "its label alone, which is no name: not applied"
            )
            continue
        try:
            if taken is None:
                snapshot = apply_change(snapshot, change)
                continue
            change, label, _ = taken
            snapshot, moved = _as_description(apply_change(snapshot, change), change, label)
            kept = "kept as description" if moved else "dropped"
            skipped.append(
                f"{raw.get('kind')}: [label.not_a_name] replayed edit {_where(change)}: "
                f"label {kept}"
            )
        except EditError as error:
            skipped.append(f"{raw.get('kind')}: {error}")
    return snapshot, skipped


def _where(change: Change) -> str:
    """The id of what a recorded edit that writes a label edits."""
    match change:
        case TableUpdate():
            return change.table
        case ColumnUpdate():
            return f"{change.table}.{change.column}"
        case MetricUpdate():
            return change.metric
        case MetricAdd():
            return f"{change.table}.{change.name}"
        case ConceptUpdate():
            return change.concept
        case ConceptAdd():
            return change.name
    return ""


def lost_edits(active: KnowledgeSnapshot, candidate: KnowledgeSnapshot) -> list[str]:
    """The person edits the active version holds whose effect a candidate does not show,
    each named (its kind and what it edits): a re-analysis that drops a person's ruling in
    silence is not handed off. An edit's effect is shown when applying it
    to the candidate again changes nothing; one that no longer applies there is lost."""
    lost = []
    for raw in active.edits:
        if raw.get("kind") not in _REPLAYED:
            continue
        change = _Edit.model_validate({"change": raw}, context=STORED).change
        what = _where(change) or ".".join(
            str(v)
            for k in ("table", "metric", "term", "concept", "column")
            if (v := getattr(change, k, None))
        )
        try:
            again = apply_change(candidate, change)
        except EditError as error:
            lost.append(f"{raw.get('kind')} {what}: {error}")
            continue
        if again.model_dump(exclude={"edits"}) != candidate.model_dump(exclude={"edits"}):
            lost.append(f"{raw.get('kind')} {what}: not in the candidate")
    return lost


def join_id(change: JoinAdd) -> str:
    """A person's join named as the analysis names one: child -> parent : child columns."""
    return f"{change.child_table}->{change.parent_table}:{'+'.join(c for c, _ in change.pairs)}"


def _join_added(snapshot: KnowledgeSnapshot, change: JoinAdd) -> KnowledgeSnapshot:
    child = _table(snapshot, change.child_table)
    parent = _table(snapshot, change.parent_table)
    if child.id == parent.id:
        raise EditError("[join.self] 테이블을 자기 자신과 잇지 않습니다")
    for child_column, parent_column in change.pairs:
        _column(snapshot, child.id, child_column)
        _column(snapshot, parent.id, parent_column)
    if change.measured is None:
        raise EditError("[join.unmeasured] 사람이 더한 조인은 데이터로 측정한 뒤에 씁니다")
    pairs = [tuple(p) for p in change.pairs]
    if any(
        j.child_table == child.id
        and j.parent_table == parent.id
        and [tuple(p) for p in j.pairs] == pairs
        for j in snapshot.joins
    ):
        raise EditError(f"[join.exists] 이미 있는 조인입니다: {join_id(change)}")
    m = change.measured
    added = JoinKnowledge(
        id=join_id(change),
        child_table=child.id,
        parent_table=parent.id,
        pairs=[(c, p) for c, p in change.pairs],
        cardinality=m.cardinality,
        inner_safe=m.inner_safe,
        coverage=measured_coverage(m.matched_rows, m.child_rows),
        parent_unique=True,
    )
    return snapshot.model_copy(update={"joins": [*snapshot.joins, added]})


def minted(
    snapshot: KnowledgeSnapshot, changes: list[Change], *, by: str, at: datetime
) -> list[Change]:
    """A person's request as it is recorded: a link to a "new" meaning given an id minted
    here (meanings.new_meaning_id, the one mint point), each link decided by `by` at `at`
    (the request's words do not say who decided). An id the request names is one the
    knowledge holds: a caller never chooses a new meaning's id. A word the request adds
    and names no one for (added_by empty: a person's own form) is added by `by` at `at`."""
    from core.knowledge.meanings import new_meaning_id

    held = {m.id for m in snapshot.meanings}
    fresh: dict[int, str] = {}
    out: list[Change] = []
    for number, change in enumerate(changes):
        if isinstance(change, MeaningLink | MeaningUnlink):
            if change.meaning == "new" and isinstance(change, MeaningLink):
                change = change.model_copy(
                    update={"meaning": fresh.setdefault(number, new_meaning_id())}
                )
            elif change.meaning not in held:
                raise EditError(f"변경 {number + 1}: 없는 의미 {change.meaning}")
            if isinstance(change, MeaningLink):
                change = change.model_copy(
                    update={"decided_by": by, "decided_at": at, "definitions": None}
                )
        elif isinstance(change, TermAdd) and not change.term.added_by.strip():
            change = change.model_copy(
                update={
                    "term": change.term.model_copy(
                        update={"added_by": by, "added_at": at, "source": "editor"}
                    )
                }
            )
        out.append(change)
    return out


def _meanings(
    snapshot: KnowledgeSnapshot, change: MeaningLink | MeaningUnlink
) -> KnowledgeSnapshot:
    if not MEANING_ID.match(change.meaning):
        raise EditError(f"{change.meaning}: 의미 ID 형식이 아닙니다")
    held = {m.id: m for m in snapshot.meanings}
    metrics = {m.id: m for m in snapshot.metrics}
    terms = {t.term: t for t in snapshot.terms}
    concepts = {c.name: c for c in snapshot.concepts}
    for kind, wanted, known in (
        ("지표", change.metrics, metrics),
        ("용어", change.terms, terms),
        ("개념", change.concepts, concepts),
    ):
        missing = [w for w in wanted if w not in known]
        if missing:
            raise EditError(f"없는 {kind}: {', '.join(missing)}")
    if isinstance(change, MeaningLink):
        others = [
            f"{item_id} ({item.meaning_id})"
            for wanted, known in (
                (change.metrics, metrics),
                (change.terms, terms),
                (change.concepts, concepts),
            )
            for item_id in wanted
            if (item := known[item_id]).meaning_id not in (None, change.meaning)
        ]
        if others:
            raise EditError(f"다른 의미에 연결된 항목입니다(먼저 해제): {', '.join(others)}")
        if not (change.metrics or change.terms or change.concepts or change.meaning in held):
            raise EditError("의미에 연결할 항목이 없습니다")
        decision = MeaningDecision(
            decided_by=change.decided_by,
            decided_at=change.decided_at,
            evidence=list(
                dict.fromkeys(
                    [
                        *(held[change.meaning].decision.evidence if change.meaning in held else []),
                        *change.evidence,
                    ]
                )
            ),
        )
        fields = {
            k: v
            for k, v in change.model_dump(
                include={"labels", "alt_labels", "definition", "scope_note", "services", "broader"}
            ).items()
            if v is not None
        }
        base = (
            held[change.meaning].model_dump() if change.meaning in held else {"id": change.meaning}
        )
        meaning = Meaning.model_validate({**base, **fields, "decision": decision.model_dump()})
        # In place: applying the same link again changes nothing (lost_edits, replay).
        meanings = [meaning if m.id == change.meaning else m for m in snapshot.meanings]
        if change.meaning not in held:
            meanings.append(meaning)
        mark = change.meaning
    else:
        if change.meaning not in held:
            raise EditError(f"없는 의미 {change.meaning}")
        meanings = list(snapshot.meanings)
        mark = None

    def relinked(item, chosen: list[str], key: str):
        if getattr(item, key) not in chosen:
            return item
        if mark is None and item.meaning_id != change.meaning:
            raise EditError(f"{getattr(item, key)}: 이 의미에 연결된 항목이 아닙니다")
        return item.model_copy(update={"meaning_id": mark})

    updated = snapshot.model_copy(
        update={
            "metrics": [relinked(m, change.metrics, "id") for m in snapshot.metrics],
            "terms": [relinked(t, change.terms, "term") for t in snapshot.terms],
            "concepts": [relinked(c, change.concepts, "name") for c in snapshot.concepts],
            "meanings": meanings,
        }
    )
    if isinstance(change, MeaningLink):
        # The definitions it was decided on: every member's, as the person sees them now.
        decided = (
            change.definitions
            if change.definitions is not None
            else {
                key: digest
                for named in members(updated, change.meaning)
                if (digest := definition(updated, named.kind, named.id)) is not None
                for key in [f"{named.kind}:{named.id}"]
            }
        )
        updated = updated.model_copy(
            update={
                "meanings": [
                    m.model_copy(
                        update={"decision": m.decision.model_copy(update={"definitions": decided})}
                    )
                    if m.id == change.meaning
                    else m
                    for m in updated.meanings
                ]
            }
        )
    if isinstance(change, MeaningUnlink):
        used = {
            *(m.meaning_id for m in updated.metrics),
            *(t.meaning_id for t in updated.terms),
            *(c.meaning_id for c in updated.concepts),
        }
        if change.meaning not in used:
            kept = [
                m.model_copy(update={"broader": None}) if m.broader == change.meaning else m
                for m in updated.meanings
                if m.id != change.meaning
            ]
            updated = updated.model_copy(update={"meanings": kept})
    try:
        check_meanings(updated)
    except ValueError as error:
        raise EditError(str(error)) from error
    return updated


def _broader_holds(snapshot: KnowledgeSnapshot, concept: str, broader: list[str]) -> None:
    """Each broader concept is one the knowledge holds, and none is the concept or one of
    its own kinds (the hierarchy stays acyclic)."""
    names = {c.name for c in snapshot.concepts}
    unknown = [b for b in broader if b not in names]
    if unknown:
        raise EditError(f"{concept}: 없는 상위 개념 {', '.join(unknown)}")
    parents = {c.name: c.broader for c in snapshot.concepts}
    parents[concept] = list(broader)
    seen: set[str] = set()
    todo = list(broader)
    while todo:
        name = todo.pop()
        if name == concept:
            raise EditError(f"{concept}: 상위 개념이 자기 자신으로 돌아옵니다")
        if name not in seen:
            seen.add(name)
            todo += parents.get(name, [])
