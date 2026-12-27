"""Automatic publication may refresh measurements, but cannot redefine active knowledge."""

from typing import Any

from pydantic import BaseModel

from core.knowledge.forms import rebuilt
from core.knowledge.model import KnowledgeSnapshot

# Explicitly observational fields. Unknown fields remain significant, as do keys,
# join conditions, units, row rules, time semantics and the status of usable metrics.
_MEASUREMENTS = {
    # name_collisions follow from the metrics (name_collisions.py): derived, not decided.
    # same_rows: which relationships reach one row, counted on the data as it is (same_rows.py),
    # and of which sources they were; the relationships themselves are the joins, compared below.
    "KnowledgeSnapshot": {
        "version",
        "created_at",
        "analysis_runs",
        "name_collisions",
        "same_rows",
        "same_rows_read",
    },
    "TableKnowledge": {
        "rows",
        "partition_bytes",
        "column_bytes",
        "storage_format",
        "file_layout",
        "files_digest",
        "latest_partition",
        "earliest_partition",
        "newest_date",
        "earliest_date",
        "scan_floor_samples",
        "scan_floor_proposal",
        "unverified",
        "proposed_row_identities",
    },
    "ColumnKnowledge": {
        "excluded_rows",
        "value_observations",
        "value_resolutions",
        "value_review_required",
        "proposed_no_value_marker",
        "proposed_no_value_share",
        "proposed_no_value_marker_by",
        "proposed_exclusion",
        "proposed_exclusion_by",
        "proposed_exclusion_scope",
        "proposed_exclusion_scope_reason",
        "proposed_exclusion_scope_by",
        "empty_share",
        "value_fills",
    },
    "JsonField": {"empty_share"},
    "MetricKnowledge": {"proposed", "proposed_by", "unverified", "problems"},
    "JoinKnowledge": {"scope_coverage"},
    "ConceptBinding": {"coverage"},
    "ConceptRelation": {"coverage"},
    "JoinVerification": {"measured_at", "all_child_rows_matched"},
}


def _meaning(value: Any) -> object:
    if isinstance(value, BaseModel):
        ignored = _MEASUREMENTS.get(type(value).__name__, set())
        return {key: _meaning(item) for key, item in value if key not in ignored}
    if isinstance(value, list | tuple):
        return [_meaning(item) for item in value]
    if isinstance(value, dict):
        return {key: _meaning(item) for key, item in value.items()}
    return value


def requires_review(before: KnowledgeSnapshot, after: KnowledgeSnapshot) -> bool:
    """Conservative until finer semantic equivalence is verified: uncertain changes wait."""

    def without_generated_forms(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
        # The existing translation path may fill forms of unchanged base words.
        # Person-edited forms and generated forms with a stale basis remain significant.
        return rebuilt(
            snapshot,
            lambda _kind, _id, basis, forms: {
                lang: form
                for lang, form in forms.items()
                if form.origin != "generated" or form.basis != basis
            },
        )

    return _meaning(without_generated_forms(before)) != _meaning(without_generated_forms(after))
