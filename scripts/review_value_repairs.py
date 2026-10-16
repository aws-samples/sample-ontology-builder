"""Prepare source-defined code repairs against a local snapshot, without AWS or models.

Writes a review plan and local before/after SQL comparison. Nothing is published.
Apply only through the normal knowledge draft/impact flow after refreshing the active
version. A supplied snapshot is evidence from that version, not a live-state check.
"""

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from core.knowledge.edit import Change, ColumnUpdate, no_value_basis, recorded
from core.knowledge.model import STORED, KnowledgeSnapshot
from core.knowledge.sql import metric_sql, rule_scope, with_row_rules
from core.sources.value_definitions import defined_code


def plan(snapshot: KnowledgeSnapshot) -> dict[str, Any]:
    changes: list[Change] = []
    findings: list[dict[str, Any]] = []
    for table in snapshot.tables:
        for column in table.columns:
            marker = column.proposed_no_value_marker
            if marker is None or not defined_code(column.source_description, marker):
                continue
            changes.append(
                ColumnUpdate(
                    table=table.id,
                    column=column.name,
                    declined_no_value_marker=marker,
                    no_value_basis=no_value_basis(table, column),
                )
            )
            findings.append(
                {
                    "table": table.id,
                    "physical_table": f"{table.database}.{table.name}",
                    "column": column.name,
                    "marker": marker,
                    "source_description": column.source_description,
                    "before_values": column.values,
                    "enum_recovery": (
                        "marker already present"
                        if marker in column.values
                        else "restore measured marker"
                        if column.values and column.proposed_no_value_share is not None
                        else "needs captured profile; no complete enum available"
                    ),
                }
            )
    after = recorded(snapshot, changes)
    before_ruled, after_ruled = with_row_rules(snapshot), with_row_rules(after)

    def sql(known: KnowledgeSnapshot, metric: str) -> dict[str, str]:
        try:
            item = next(m for m in known.metrics if m.id == metric)
            return {"sql": metric_sql(known, item)}
        except (ValueError, KeyError) as error:
            return {"error": f"{type(error).__name__}: {error}"}

    compared = []
    for metric in snapshot.metrics:
        before_sql, after_sql = sql(before_ruled, metric.id), sql(after_ruled, metric.id)
        compared.append(
            {
                "metric": metric.id,
                "same": before_sql == after_sql,
                "before": before_sql,
                "after": after_sql,
            }
        )
    for finding in findings:
        table = after.table(finding["table"])
        column = next(c for c in table.columns if c.name == finding["column"])
        finding["after_values"] = column.values
        finding["remaining_proposal"] = column.proposed_no_value_marker
    return {
        "project_id": snapshot.project_id,
        "base_version": snapshot.version,
        "requires_current_version_and_impact_review": True,
        "changes": [c.model_dump(mode="json", exclude_none=True) for c in changes],
        "findings": findings,
        "metrics_compared": len(compared),
        "sql_differences": sum(not item["same"] for item in compared),
        "sql": compared,
        "queries_executed": 0,
        "review_before": review_counts(snapshot),
        "review_after": review_counts(after),
    }


def review_counts(snapshot: KnowledgeSnapshot) -> dict[str, int]:
    """Measure the UI's exact-source groups; generated prose does not define a source."""
    columns = 0
    groups = set()
    same_scope = changed_scope = 0
    for table in snapshot.tables:
        for column in table.columns:
            if column.proposed_no_value_marker is not None:
                columns += 1
                source = column.source_description.strip()
                group = (
                    (
                        table.source_id,
                        table.role,
                        column.name,
                        column.type,
                        column.role,
                        column.proposed_no_value_marker,
                        source,
                    )
                    if source
                    else (table.id, column.name)
                )
                groups.add(group)
            if (
                column.excludes_rows_when is not None
                and column.exclusion_scope is None
                and column.proposed_exclusion_scope is not None
            ):
                if rule_scope(table, column) == column.proposed_exclusion_scope:
                    same_scope += 1
                else:
                    changed_scope += 1
    return {
        "no_value_columns": columns,
        "source_evidence_groups": len(groups),
        "scope_confirmations": same_scope,
        "scope_changes": changed_scope,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    raw = args.snapshot.read_bytes()
    snapshot = KnowledgeSnapshot.model_validate_json(raw, context=STORED)
    result = plan(snapshot)
    result["snapshot_sha256"] = hashlib.sha256(raw).hexdigest()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(
        f"v{snapshot.version}: {len(result['findings'])} repair proposals; "
        f"{result['metrics_compared']} metric SQL compared; "
        f"{result['sql_differences']} differences. Local plan: {args.out}"
    )


if __name__ == "__main__":
    main()
