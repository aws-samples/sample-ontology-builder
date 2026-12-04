"""One server-side view of a column's observations, scoped approvals and source claims."""

import hashlib
import json

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.sources.value_semantics import ValueDecision, ValueObservation, resolve_value


def column_basis(table: TableKnowledge, column: ColumnKnowledge) -> str:
    return hashlib.sha256(
        json.dumps(
            [
                table.source_id,
                table.database,
                table.name,
                column.name,
                column.type,
                column.source_description,
            ],
            ensure_ascii=False,
        ).encode()
    ).hexdigest()


def annotated(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    tables = []
    for table in snapshot.tables:
        columns = []
        for column in table.columns:
            basis = column_basis(table, column)
            decisions = {
                d.value: d
                for d in column.value_decisions
                if d.basis == basis and d.project_id == snapshot.project_id
            }
            # Preserve a legacy approval as an approval of meaning, never join exclusion.
            if column.no_value_marker is not None and all(
                d.value != column.no_value_marker for d in column.value_decisions
            ):
                decisions[column.no_value_marker] = ValueDecision(
                    project_id=snapshot.project_id,
                    value=column.no_value_marker,
                    meaning="missing",
                    basis=basis,
                    evidence=column.source_description,
                    members=[f"{table.id}.{column.name}"],
                )
            observed = list(column.value_observations)
            proposed = column.proposed_no_value_marker
            if proposed is not None and all(o.value != proposed for o in observed):
                observed.append(
                    ValueObservation(value=proposed, share=column.proposed_no_value_share)
                )
            values = dict.fromkeys(
                [
                    *(o.value for o in observed),
                    *(d.value for d in column.value_decisions),
                    *decisions,
                ]
            )
            resolutions = [
                resolve_value(
                    value,
                    column.source_description,
                    decisions.get(value),
                    column.source_value_meanings,
                ).model_copy(update={"basis": basis})
                for value in values
            ]
            for resolution in resolutions:
                if (
                    any(d.value == resolution.value for d in column.value_decisions)
                    and resolution.value not in decisions
                ):
                    resolution.state = "conflict"
                    resolution.source_conflict = True
                if column.excludes_rows_when == resolution.value:
                    from core.knowledge.sql import rule_scope

                    resolution.row_policy = (
                        "exclude_entity"
                        if rule_scope(table, column) == "entity"
                        else "exclude_rows"
                    )
                resolution.substitute_identifier = next(
                    (
                        identity.instead
                        for identity in table.row_identities
                        if identity.column == column.name and identity.marker == resolution.value
                    ),
                    None,
                )
            # Raw equality and ordinary display/counts do not depend on deciding meaning.
            # Ask only for a policy already in force that contradicts its source, or a
            # concrete proposed substitution whose result depends on this value.
            required = any(
                r.state == "conflict"
                and (
                    r.value in decisions
                    or r.row_policy != "preserve"
                    or r.substitute_identifier is not None
                )
                for r in resolutions
            ) or any(i.column == column.name for i in table.proposed_row_identities)
            columns.append(
                column.model_copy(
                    update={
                        "value_observations": observed,
                        "value_resolutions": resolutions,
                        "value_review_required": required,
                    }
                )
            )
        tables.append(table.model_copy(update={"columns": columns}))
    return snapshot.model_copy(update={"tables": tables})
