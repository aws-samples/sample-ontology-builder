"""Which chain of joins a figure follows to another table.

Only a unique shortest chain can be followed. Coverage and ordering cannot choose the
meaning of a relationship; the refusal names the competing paths.
"""

from datetime import UTC, date, datetime

import pytest

from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
)
from core.query.plan import PlanRefusal
from core.query.plan.resolve_tables import join_path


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


@pytest.mark.parametrize("coverage", [(0.75, 1.0), (0.9991, 0.9993), (0.0, 1.0)])
def test_two_roles_into_one_table_are_ambiguous_regardless_of_coverage_or_order(coverage):
    weak = join("line", "customer", "b", coverage[0])
    strong = join("line", "customer", "c", coverage[1])
    for order in ((weak, strong), (strong, weak)):
        with pytest.raises(PlanRefusal) as refused:
            join_path(snapshot(*order), "d.line", "d.customer")
        assert refused.value.code == "path.ambiguous"


def test_two_chains_measured_alike_are_not_chosen_between():
    via_order = [join("line", "order", "b", 1.0), join("order", "customer", "b", 1.0)]
    via_part = [join("line", "part", "c", 1.0), join("part", "customer", "c", 1.0)]
    with pytest.raises(PlanRefusal) as refused:
        join_path(snapshot(*via_order, *via_part), "d.line", "d.customer")
    assert refused.value.code == "path.ambiguous"
    assert refused.value.params["start"] == "d.line"
    assert refused.value.params["goal"] == "d.customer"


def test_multistep_relationships_are_not_chosen_by_the_weakest_joins_coverage():
    via_order = [join("line", "order", "b", 1.0), join("order", "customer", "b", 0.6)]
    via_part = [join("line", "part", "c", 0.9), join("part", "customer", "c", 0.9)]
    with pytest.raises(PlanRefusal) as refused:
        join_path(snapshot(*via_order, *via_part), "d.line", "d.customer")
    assert refused.value.code == "path.ambiguous"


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


def test_an_ambiguous_relationship_neither_retries_the_model_nor_falls_back_to_sql():
    from core.query.answer import answer
    from core.query.engines import Authored
    from core.query.path import Path
    from core.query.spec import Dimension, Measure, QuerySpec

    known = snapshot(
        join("flights", "airports", "b", 0.9991),
        join("flights", "airports", "c", 0.9993),
    )
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="d.flights", aggregation="count", label="항공편")],
        dimensions=[Dimension(table="d.airports", column="a", label="출발 주")],
    )

    class Engine:
        name = "scripted"
        calls = 0

        def author(self, _request):
            self.calls += 1
            return Authored(spec, {})

    def forbidden(*_args, **_kwargs):
        pytest.fail("An ambiguous relationship must not execute a query or a later path")

    engine = Engine()
    result = answer(
        "출발 주별 항공편 수를 알려줘",
        known,
        client=None,
        model_id="unused",
        engine=engine,
        run_sql=forbidden,
        today=date(2026, 11, 5),
        later=[Path("direct", forbidden)],
    )
    assert result.status == "needs_clarification"
    assert result.clarification is not None
    assert len(result.clarification.options) == 2
    assert all(option.join_path is not None for option in result.clarification.options)
    assert not result.sql and not result.rows
    assert engine.calls == 1
