"""Preview a document average once per (subject, group), given an explicit scope.

The scope is a business decision. It cannot be inferred from a short path or from
today's row counts. The preview is local to one query: never store the rewritten
definition in place of its original, or apply it to another breakdown.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from core.knowledge.document_definitions import QUOTED, DocumentDefinition, PairBinding, PairWords
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.query.document_calculation import as_read
from core.query.held import DOCUMENT_PREFIX, HeldDefinition, split_tag
from core.query.join_contract import VERSION, signature
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.held import HeldRefused, collapsed, placed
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
            definition.calculation.model_dump(mode="json", exclude={"pair"})
            if definition.calculation
            else None,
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
    source: HeldDefinition
    scoped: HeldDefinition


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
    return PairPreview(definition.model_copy(update={"calculation": read}), request, held, scoped)


def bind_pair(
    view: KnowledgeSnapshot,
    definition: DocumentDefinition,
    others: Sequence[DocumentDefinition],
    words: PairWords,
) -> PairBinding | None:
    """Bind a single, complete citation and one verified link. No path ranking."""
    result = _verified_pair(view, definition, others, words)
    return result[0] if result else None


def _verified_pair(
    view: KnowledgeSnapshot,
    definition: DocumentDefinition,
    others: Sequence[DocumentDefinition],
    words: PairWords,
) -> tuple[PairBinding, PairPreview] | None:
    link = next((t for t in view.tables if t.id == words.table), None)
    if (
        link is None
        or words.quote not in definition.quotes
        or len(words.quote) >= QUOTED
        or any(
            not name
            or not re.search(
                rf"(?<![\w.]){re.escape(link.name)}\.{re.escape(name)}(?![\w.])", words.quote
            )
            for name in (words.subject_reference, words.group_key)
        )
    ):
        return None
    if not definition.calculation or not definition.calculation.held:
        return None
    links = [
        edge
        for edge in view.joins
        if edge.child_table == words.table
        and edge.parent_table == definition.calculation.held.get("table")
        and len(edge.pairs) == 1
        and edge.pairs[0][0] == words.subject_reference
    ]
    if len(links) != 1:
        return None
    edge = links[0]
    binding = PairBinding(
        words=words,
        relation=edge.id,
        subject_key=edge.pairs[0][1],
        basis=definition_basis(definition),
    )
    preview = preview_average(view, definition, others, _scope(view, binding))
    return (binding, preview) if preview else None


def _scope(view: KnowledgeSnapshot, binding: PairBinding) -> PairScope:
    return PairScope(
        view.project_id,
        view.version,
        binding.basis,
        binding.relation,
        binding.words.table,
        binding.words.subject_reference,
        binding.subject_key,
        binding.words.group_key,
    )


def paired_request(
    view: KnowledgeSnapshot, spec: QuerySpec, held: dict[str, HeldDefinition]
) -> tuple[QuerySpec, dict[str, HeldDefinition]]:
    """Expand only a lone document average for its documented grouping.

    Keep the ordinary definition for other dimensions and totals. Never remove
    a filter, a route, or another requested measure to make a query fit.
    """
    documents = view._document_definitions
    # An expanded child-table reading must never be replayed as a parent's
    # ordinary average after the document or its scope has disappeared.
    previous = None
    if spec.over and len(spec.over.dimensions) == 2 and len(spec.over.measures) == 1:
        for measure in spec.over.measures:
            if (
                measure.held
                and measure.held.startswith(DOCUMENT_PREFIX)
                and measure.aggregation == "avg"
                and measure.expression
                and measure.expression.column
                and measure.expression.column.via
            ):
                key, _ = split_tag(measure.held)
                source = held.get(key)
                if source is None or (
                    source.table != measure.table
                    and len(source.measures) == 1
                    and source.measures[0].column
                    and source.measures[0].aggregation == "avg"
                ):
                    previous = measure.held
    if previous is None and not any(d.calculation and d.calculation.pair for d in documents):
        return spec, held
    from core.query.document_held import document_id

    raw = collapsed(spec)
    inner = raw.over or raw
    if not raw.answerable or not inner.measures or not raw.measures:
        return spec, held
    for d in documents:
        pair = d.calculation.pair if d.calculation else None
        if pair is None:
            continue
        key = document_id(d.document_id, d.word)
        if key not in held or not any(m.definition == key for m in inner.measures):
            continue
        if any(
            other is not d
            and document_id(other.document_id, other.word) == key
            and other.calculation != d.calculation
            for other in documents
        ):
            raise HeldRefused("held.unapplied", term=d.word)
        w = pair.words
        if not any(dim.table == w.table and dim.column == w.group_key for dim in inner.dimensions):
            continue
        result = _verified_pair(view, d, documents, w)
        if result is None or result[0] != pair or result[1].source != held[key]:
            raise HeldRefused("held.unapplied", term=d.word)
        _, preview = result
        if previous is not None and previous != preview.scoped.tag():
            raise HeldRefused("held.unapplied", term=d.word)
        label = raw.measures[0].label
        dim_label = raw.dimensions[0].label if raw.dimensions else w.group_key
        decimals = raw.measures[0].decimals
        expected = QuerySpec(
            answerable=True,
            measures=[Measure(definition=key, label=label, decimals=decimals)],
            dimensions=[Dimension(table=w.table, column=w.group_key, label=dim_label)],
        )
        request = preview.request
        request.measures[0].label = label
        request.measures[0].decimals = decimals
        request.dimensions[0].label = dim_label
        if raw != expected and raw != request:
            raise HeldRefused("held.unapplied", term=d.word)
        return request, {**held, key: preview.scoped}
    if previous is not None:
        raise HeldRefused("held.unknown", definition=split_tag(previous)[0])
    return spec, held
