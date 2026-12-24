"""What the deployed code expects of a project's knowledge that a version published before it
lacks (application.knowledge.readiness): a JSON column never read beyond its keys, a field
no profile measured, a registered definition without the formula its document writes, a
version that does not say which documents gave its texts, relationships between two tables
that no read compared, each with the step that brings it
(2026-12-08 audit: solar's irradiance_types known as one list, its fourth entry nowhere,
though the compiler reads a tuple's positions). Synthetic tables."""

from datetime import UTC, datetime

from application.knowledge.readiness import (
    DOCUMENT_FORMULAS,
    DOCUMENT_WORDS,
    JSON_FIELDS,
    REFRESHES,
    SAME_ROWS,
    json_lacking,
    lacking,
)
from core.analysis.json_text import JsonField
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
)
from core.knowledge.same_rows import VERSION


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


def _two_ways() -> KnowledgeSnapshot:
    """Two relationships from one table to another, of which nothing says they are one."""
    ends = ("measured_by", "kept_by")
    known = _snapshot(*(ColumnKnowledge(name=c, type="string") for c in ends))
    station = TableKnowledge(
        id="solar.station", database="solar", name="station", source_id="s",
        columns=[ColumnKnowledge(name="id", type="string")], key_columns=["id"],
    )  # fmt: skip
    joins = [
        JoinKnowledge(
            id=c, child_table="solar.environment", parent_table=station.id, pairs=[(c, "id")],
            cardinality="N:1", coverage=1.0, parent_unique=True, inner_safe=True,
        )
        for c in ends
    ]  # fmt: skip
    return known.model_copy(update={"tables": [*known.tables, station], "joins": joins})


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
    found = lacking(_snapshot(before), lambda: 11, says_whose=False)
    assert found == {
        JSON_FIELDS.name: ["solar.environment.irradiance_conditions"],
        DOCUMENT_FORMULAS.name: ["11 definition row(s)"],
        DOCUMENT_WORDS.name: ["v6"],
    }
    # A project with no knowledge has no text to say it of.
    assert lacking(None, lambda: 0, says_whose=False) == {}
    read = before.model_copy(update={"json_beyond_keys_read": True, "json_fields": [MISFIT]})
    assert lacking(_snapshot(read), lambda: 0, says_whose=True) == {}
    unread = lacking(_two_ways(), lambda: 0, says_whose=True)
    assert unread == {SAME_ROWS.name: ["1 pair(s) of tables of s"]}
    was_read = _two_ways().model_copy(update={"same_rows_read": {"s": VERSION}})
    assert lacking(was_read, lambda: 0, says_whose=True) == {}
    assert {r.name for r in REFRESHES} == {*found, *unread}
    assert all("{project}" in r.step for r in REFRESHES)
