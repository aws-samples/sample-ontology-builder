"""A child column that matches two columns of one parent holding the same values is one
reference found twice: it reads as one join, and joins never share an id."""

from datetime import UTC, datetime

from core.knowledge.model import ColumnKnowledge, JoinKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.twin_joins import distinct_joins


def table(id, *columns):
    return TableKnowledge(
        id=id,
        name=id,
        label=id,
        source_id="s",
        database="db",
        columns=[ColumnKnowledge(name=c, label=c, type="string") for c in columns],
    )


TABLES = [table("devices", "profile_id"), table("profiles", "id", "name", "qr_profile_id")]


def join(parent_column, coverage=0.77, conditions=(), id="devices->profiles:profile_id"):
    return JoinKnowledge(
        id=id,
        child_table="devices",
        parent_table="profiles",
        pairs=[("profile_id", parent_column)],
        parent_conditions=list(conditions),
        cardinality="N:1",
        inner_safe=False,
        coverage=coverage,
    )


def test_twins_keep_the_join_onto_the_parents_earliest_column():
    kept = distinct_joins([join("qr_profile_id"), join("id")], TABLES)
    assert [j.pairs for j in kept] == [[("profile_id", "id")]]
    assert kept[0].id == "devices->profiles:profile_id"


def test_joins_that_differ_still_get_distinct_ids():
    kept = distinct_joins([join("id"), join("qr_profile_id", coverage=0.4)], TABLES)
    assert len(kept) == 2
    assert kept[0].id == "devices->profiles:profile_id"
    assert kept[1].id == "devices->profiles:profile_id=qr_profile_id"


def test_a_conditional_join_beside_the_plain_one_is_told_apart_by_its_condition():
    kept = distinct_joins([join("id"), join("id", conditions=[("name", "a")])], TABLES)
    assert [j.id for j in kept] == [
        "devices->profiles:profile_id",
        "devices->profiles:profile_id=id|name=a",
    ]


def test_unmeasured_joins_are_never_twins():
    kept = distinct_joins([join("id", coverage=None), join("qr_profile_id", coverage=None)], TABLES)
    assert len(kept) == 2 and len({j.id for j in kept}) == 2


def test_a_snapshot_read_back_has_one_id_per_join():
    snapshot = KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime.now(UTC), analysis_runs=[],
        tables=TABLES, joins=[join("qr_profile_id"), join("id")], code_domains=[],
        concepts=[], metrics=[],
    )  # fmt: skip
    assert [j.pairs for j in snapshot.joins] == [[("profile_id", "id")]]
