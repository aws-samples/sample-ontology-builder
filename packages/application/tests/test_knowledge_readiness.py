"""What the deployed code expects of a project's knowledge that a version published before it
lacks (application.knowledge.readiness): a JSON column never read beyond its keys, a field
no profile measured, a registered definition without the formula its document writes, each
with the step that brings it (2026-12-08 audit: solar's irradiance_types known as one list,
its fourth entry nowhere, though the compiler reads a tuple's positions). Synthetic tables."""

from datetime import UTC, datetime

from application.knowledge.readiness import (
    DOCUMENT_FORMULAS,
    JSON_FIELDS,
    REFRESHES,
    json_lacking,
    lacking,
)
from core.analysis.json_text import JsonField
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge


def _snapshot(*columns: ColumnKnowledge) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p", version=6, created_at=datetime(2026, 12, 8, tzinfo=UTC),
        analysis_runs=[], joins=[], code_domains=[], concepts=[], metrics=[],
        tables=[
            TableKnowledge(
                id="solar.environment", database="solar", name="environment",
                source_id="s", columns=list(columns),
            )
        ],
    )  # fmt: skip


TYPES = JsonField(path=["irradiance_types"], kind="array", seen=40)
MISFIT = JsonField(path=["specmisfac"], kind="number", seen=40, values_complete=True)


def test_a_json_column_read_by_its_keys_only_lacks_its_positions():
    before = ColumnKnowledge(
        name="irradiance_conditions", type="string", json_fields=[TYPES, MISFIT]
    )
    assert json_lacking(_snapshot(before)) == ["solar.environment.irradiance_conditions"]
    read = before.model_copy(update={"json_beyond_keys_read": True})
    assert json_lacking(_snapshot(read)) == []
    # A field no profile measured lacks its profile, read beyond keys or not.
    unmeasured = MISFIT.model_copy(update={"values_complete": None})
    profiled_not = read.model_copy(update={"json_fields": [TYPES, unmeasured]})
    assert json_lacking(_snapshot(profiled_not)) == ["solar.environment.irradiance_conditions"]
    plain = ColumnKnowledge(name="celltempc", type="double")
    assert json_lacking(_snapshot(plain)) == []


def test_each_refresh_says_what_lacks_it_and_its_step():
    before = ColumnKnowledge(name="irradiance_conditions", type="string", json_fields=[TYPES])
    found = lacking(_snapshot(before), lambda: 11)
    assert found == {
        JSON_FIELDS.name: ["solar.environment.irradiance_conditions"],
        DOCUMENT_FORMULAS.name: ["11 definition row(s)"],
    }
    assert lacking(None, lambda: 0) == {}
    assert {r.name for r in REFRESHES} == {JSON_FIELDS.name, DOCUMENT_FORMULAS.name}
    assert all("{project}" in r.step for r in REFRESHES)
