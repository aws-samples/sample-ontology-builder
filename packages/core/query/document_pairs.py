"""Preview a document average once per (subject, group), given an explicit scope.

The scope is a business decision. It cannot be inferred from a short path or from
today's row counts. The preview is local to one query: never store the rewritten
definition in place of its original, or apply it to another breakdown.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.query.document_calculation import as_read
from core.query.join_contract import VERSION, signature
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.held import placed
from core.query.spec import ColumnRef, Dimension, Expression, InnerQuery, Measure, QuerySpec


def definition_basis(definition: DocumentDefinition) -> str:
    """Include evidence: a change to the words can leave the numeric formula intact."""
    return fingerprint(
        [
            definition.document_id,
            definition.word,
            definition.meaning,
            definition.formula,
            definition.quotes,
            definition.citations,
            definition.calculation.model_dump(mode="json") if definition.calculation else None,
        ]
    )


@dataclass(frozen=True)
class PairScope:
    project: str
    version: int
    definition_basis: str
    relation: str
    link_table: str
    subject_reference: str
    subject_key: str
    group_key: str


@dataclass(frozen=True)
class PairPreview:
    definition: DocumentDefinition
    request: QuerySpec


def preview_average(
    snapshot: KnowledgeSnapshot,
    definition: DocumentDefinition,
    others: Sequence[DocumentDefinition],
    scope: PairScope,
) -> PairPreview | None:
    """Accept only an unfiltered average of one column on a proven parent key."""
    if (scope.project, scope.version) != (snapshot.project_id, snapshot.version):
        return None
    if (
        definition.metrics
        or definition.terms
        or definition.calculation is None
        or definition.calculation.why
        or definition.calculation.lacks
    ):
        return None
    held = as_read(snapshot, definition, others)
    if (
        held is None
        or definition_basis(definition) != scope.definition_basis
        or len(held.measures) != 1
    ):
        return None
    source = held.measures[0]
    if not source.column or source != Measure(
        table=held.table, aggregation="avg", column=source.column, label=source.label
    ):
        return None
    edge = next((j for j in snapshot.joins if j.id == scope.relation), None)
    if (
        edge is None
        or edge.child_table != scope.link_table
        or edge.parent_table != held.table
        or edge.child_table == edge.parent_table
        or edge.pairs != [(scope.subject_reference, scope.subject_key)]
        or edge.parent_conditions
        or edge.aligned_on
        or not edge.parent_unique
        or edge.parent_repeats
        or scope.group_key == scope.subject_reference
    ):
        return None
    tables = {t.id: t for t in snapshot.tables}
    parent, child = tables.get(held.table), tables.get(scope.link_table)
    proof = edge.verification
    if (
        not parent
        or not child
        or not parent.key_verified
        or parent.key_columns != [scope.subject_key]
        or proof is None
        or proof.contract != VERSION
        or proof.signature != signature(edge.pairs, [])
        or proof.project_id != snapshot.project_id
        or proof.source_id != parent.source_id
        or proof.source_id != child.source_id
        or proof.child_sampled
        or not proof.all_child_rows_matched
        or not proof.parent_complete
        or proof.parent_partition != parent.latest_partition
        or proof.parent_scope
        or proof.child_scope
    ):
        return None
    columns = {c.name: c for c in child.columns}
    keys = {c.name: c for c in parent.columns}
    if (
        scope.subject_key not in keys
        or scope.subject_reference not in columns
        or scope.group_key not in columns
        or columns[scope.group_key].role != "identifier"
        or keys[scope.subject_key].type != proof.parent_types.get(scope.subject_key)
        or columns[scope.subject_reference].type != proof.child_types.get(scope.subject_reference)
    ):
        return None

    # Every row in a pair reads the same subject value. Keep the document's AVG
    # and NULL semantics. Two different subjects with equal values still count twice.
    link = child.id
    operand = ColumnRef(table=parent.id, column=source.column, via=[edge.id])
    inner = Measure(
        table=link, aggregation="avg", expression=Expression(column=operand), label=source.label
    )
    scoped = held.model_copy(update={"table": link, "measures": [inner]})
    request = QuerySpec(
        answerable=True,
        over=InnerQuery(
            measures=[Measure(definition=held.id, label=held.term)],
            dimensions=[
                Dimension(table=link, column=key, label=key)
                for key in (scope.subject_reference, scope.group_key)
            ],
        ),
        measures=[Measure(table="over", column="m0", aggregation="avg", label=held.term)],
        dimensions=[Dimension(table="over", column="d1", label=scope.group_key)],
    )
    try:
        compile_plan(with_field_columns(snapshot), placed(request, {held.id: scoped}).spec)
    except PlanRefusal:
        return None
    read = definition.calculation.model_copy(update={"held": scoped.model_dump(mode="json")})
    return PairPreview(definition.model_copy(update={"calculation": read}), request)
