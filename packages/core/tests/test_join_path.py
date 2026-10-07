"""Which chain of joins a figure follows to another table.

The shortest, and among the shortest the one whose weakest join was measured strongest:
never the one that happens to sort first. Two chains that stand equal are not chosen
between; the refusal names them.
"""

from datetime import UTC, datetime

import pytest

from knoria_core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
)
from knoria_core.query.plan import PlanRefusal
from knoria_core.query.plan.resolve_tables import join_path


def table(name):
    return TableKnowledge(
        id=f"d.{name}",
        source_id="s",
        database="d",
        name=name,
        columns=[ColumnKnowledge(name=c, type="string") for c in ("a", "b", "c")],
    )


def join(child, parent, column, coverage):
    return JoinKnowledge(
        id=f"d.{child}->d.{parent}:{column}",
        child_table=f"d.{child}",
        parent_table=f"d.{parent}",
        pairs=[(column, "a")],
        cardinality="N:1",
        inner_safe=True,
        coverage=coverage,
    )


def snapshot(*joins):
    names = {n for j in joins for n in (j.child_table, j.parent_table)}
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[table(n.split(".")[1]) for n in sorted(names)],
        joins=list(joins),
        code_domains=[],
        concepts=[],
        metrics=[],
    )


def test_of_two_joins_into_one_table_the_better_measured_is_followed_whatever_sorts_first():
    # 'b' sorts before 'c': the measurement, not the name, decides.
    weak = join("line", "customer", "b", 0.75)
    strong = join("line", "customer", "c", 1.0)
    for order in ((weak, strong), (strong, weak)):
        assert [j.id for j in join_path(snapshot(*order), "d.line", "d.customer")] == [strong.id]


def test_two_chains_measured_alike_are_not_chosen_between():
    via_order = [join("line", "order", "b", 1.0), join("order", "customer", "b", 1.0)]
    via_part = [join("line", "part", "c", 1.0), join("part", "customer", "c", 1.0)]
    with pytest.raises(PlanRefusal) as refused:
        join_path(snapshot(*via_order, *via_part), "d.line", "d.customer")
    assert refused.value.code == "path.ambiguous"
    assert refused.value.params["start"] == "d.line"
    assert refused.value.params["goal"] == "d.customer"


def test_a_chain_is_as_strong_as_its_weakest_join():
    via_order = [join("line", "order", "b", 1.0), join("order", "customer", "b", 0.6)]
    via_part = [join("line", "part", "c", 0.9), join("part", "customer", "c", 0.9)]
    found = join_path(snapshot(*via_order, *via_part), "d.line", "d.customer")
    assert [j.parent.id for j in found] == ["d.part", "d.customer"]


def test_a_shorter_chain_is_followed_before_a_longer_one():
    direct = join("line", "customer", "b", 0.8)
    longer = [join("line", "order", "b", 1.0), join("order", "customer", "b", 1.0)]
    assert [j.id for j in join_path(snapshot(direct, *longer), "d.line", "d.customer")] == [
        direct.id
    ]


def test_a_table_reached_two_ways_alike_is_said_to_be_so_not_to_be_unreached():
    via_order = [join("line", "order", "b", 1.0), join("order", "customer", "b", 1.0)]
    via_part = [join("line", "part", "c", 1.0), join("part", "customer", "c", 1.0)]
    with pytest.raises(PlanRefusal) as alike:
        join_path(snapshot(*via_order, *via_part), "d.line", "d.customer")
    assert alike.value.code == "path.ambiguous"
    with pytest.raises(PlanRefusal) as unreached:
        join_path(snapshot(*via_order), "d.customer", "d.line")
    assert unreached.value.code == "path.none"
