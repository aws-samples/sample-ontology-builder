from datetime import UTC, datetime

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.edit import EditError, JoinAdd, apply_changes, recorded, replay
from core.knowledge.human_joins import measure
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge

NOW = datetime(2026, 11, 20, tzinfo=UTC)


def table(id, name, *columns):
    return TableKnowledge(
        id=id, source_id="s", database="dw", name=name, role="event",
        columns=[ColumnKnowledge(name=c, type="string", role="identifier") for c in columns],
    )  # fmt: skip


SNAPSHOT = KnowledgeSnapshot(
    project_id="p", version=2, created_at=NOW, analysis_runs=[],
    tables=[table("dw.orders", "orders", "id", "shop"), table("dw.shops", "shops", "code")],
    joins=[], code_domains=[], concepts=[], metrics=[],
)  # fmt: skip
ASKED = JoinAdd(child_table="dw.orders", parent_table="dw.shops", pairs=[("shop", "code")])


def measured_as(*row):
    """A query answering the link stage's measurement with `row` (fanout_sql's columns:
    child rows, parent rows, child matched, parent matched, joined, max parents per child
    key, max children per parent key, child null keys, max rows per parent key, parent
    duplicate keys)."""
    asked = []

    def query(sql):
        asked.append(sql)
        return QueryResult([f"c{i}" for i in range(len(row))], [[str(v) for v in row]], 0)

    return query, asked


def test_a_join_the_data_bears_out_is_kept_as_measured():
    query, asked = measured_as(1000, 40, 990, 38, 990, 1, 70, 0, 1, 0)
    kept = measure(SNAPSHOT, ASKED, query, NOW)
    assert '"dw"."orders"' in asked[0] and '"dw"."shops"' in asked[0]
    assert kept.measured and (kept.measured.cardinality, kept.measured.coverage) == ("N:1", 0.99)
    [join] = apply_changes(SNAPSHOT, [kept]).joins
    assert (join.id, join.pairs, join.coverage, join.parent_unique) == (
        "dw.orders->dw.shops:shop",
        [("shop", "code")],
        0.99,
        True,
    )


def test_a_join_most_rows_find_no_parent_for_is_refused_with_its_numbers():
    query, _ = measured_as(1000, 40, 300, 12, 300, 1, 70, 0, 1, 0)
    with pytest.raises(EditError, match=r"\[join.not_found\].*1,000개 중 300개"):
        measure(SNAPSHOT, ASKED, query, NOW)


def test_a_join_whose_parent_key_repeats_is_refused():
    query, _ = measured_as(1000, 40, 990, 38, 1980, 2, 70, 0, 2, 5)
    with pytest.raises(EditError, match=r"\[join.parent_repeats\]"):
        measure(SNAPSHOT, ASKED, query, NOW)


def test_a_join_is_never_kept_unmeasured_twice_or_on_a_column_it_does_not_have():
    with pytest.raises(EditError, match=r"\[join.unmeasured\]"):
        apply_changes(SNAPSHOT, [ASKED])
    query, _ = measured_as(1000, 40, 990, 38, 990, 1, 70, 0, 1, 0)
    kept = measure(SNAPSHOT, ASKED, query, NOW)
    with pytest.raises(EditError, match=r"\[join.exists\]"):
        apply_changes(apply_changes(SNAPSHOT, [kept]), [kept])
    with pytest.raises(EditError, match=r"\[join.column\]"):
        measure(SNAPSHOT, ASKED.model_copy(update={"pairs": [("nope", "code")]}), query, NOW)


def test_a_re_analysis_keeps_a_person_s_join_unless_it_found_the_same_one():
    query, _ = measured_as(1000, 40, 990, 38, 990, 1, 70, 0, 1, 0)
    kept = measure(SNAPSHOT, ASKED, query, NOW)
    edited = recorded(SNAPSHOT, [kept])
    assert edited.edits, "a person's join is recorded to be replayed"
    reanalysed = SNAPSHOT.model_copy(update={"edits": edited.edits})
    replayed, skipped = replay(reanalysed)
    assert [j.id for j in replayed.joins] == ["dw.orders->dw.shops:shop"] and skipped == []
    _, skipped = replay(edited)
    assert [s.split(":")[0] for s in skipped] == ["join.add"]


def test_columns_of_types_that_cannot_be_compared_are_refused_before_a_query():
    dated = SNAPSHOT.model_copy(
        update={
            "tables": [
                SNAPSHOT.tables[0],
                SNAPSHOT.tables[1].model_copy(
                    update={"columns": [ColumnKnowledge(name="code", type="date", role="time")]}
                ),
            ]
        }
    )
    query, asked = measured_as(1000, 40, 990, 38, 990, 1, 70, 0, 1, 0)
    with pytest.raises(EditError, match=r"\[join.types\].*shop\(string\) → code\(date\)"):
        measure(dated, ASKED, query, NOW)
    assert asked == []
