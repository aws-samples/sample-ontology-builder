"""Repair planning is offline and leaves the supplied snapshot intact."""

import sys
from datetime import UTC, datetime
from pathlib import Path

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, MetricKnowledge, TableKnowledge

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    from review_value_repairs import plan
finally:
    sys.path.pop(0)


def test_only_explicit_source_conflicts_are_repaired_and_sql_is_compared():
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=6,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="d.t",
                source_id="s",
                database="d",
                name="t",
                columns=[
                    ColumnKnowledge(
                        name="status",
                        type="string",
                        source_description="Normal: _; Missing: X",
                        proposed_no_value_marker="_",
                        proposed_no_value_share=0.95,
                        values=["X"],
                    ),
                    ColumnKnowledge(
                        name="unknown",
                        type="string",
                        proposed_no_value_marker="_",
                        proposed_no_value_share=0.5,
                        values=["A"],
                    ),
                ],
            ),
        ],
        joins=[],
        concepts=[],
        code_domains=[],
        metrics=[
            MetricKnowledge(
                id="d.t.rows",
                name="rows",
                label="Rows",
                table="d.t",
                aggregation="count",
                target_column=None,
                time_column=None,
            ),
        ],
    )
    before = snapshot.model_dump_json()
    result = plan(snapshot)
    assert snapshot.model_dump_json() == before
    assert result["base_version"] == 6
    assert result["queries_executed"] == 0
    assert len(result["changes"]) == 1
    assert result["changes"][0]["column"] == "status"
    assert result["changes"][0]["no_value_basis"]
    assert result["findings"][0]["after_values"] == ["X", "_"]
    assert result["findings"][0]["remaining_proposal"] is None
    assert result["metrics_compared"] == 1 and result["sql_differences"] == 0
