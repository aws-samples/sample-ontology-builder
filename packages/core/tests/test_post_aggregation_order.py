"""After the rows are aggregated, one order (D11, decided 2026-10-02): every derived figure
over every group, then compare keeps groups, then the first n per group, then top/offset,
then the rows shown. A group whose best row fails a compare keeps its best row that holds
("the top year per country among years of at most X"), as SQL's HAVING comes before its
window. Both compilers answer so, and the plan's check refuses a plan of another order
(I16), so a node added later has to be given its place."""

import dataclasses
import inspect
import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.query.plan import compile_plan, nodes
from knoria_core.query.plan.check import PLACE, check_i16
from knoria_core.query.plan.errors import PlanBug
from knoria_core.query.spec import (
    Derived,
    Dimension,
    Measure,
    MeasureCompare,
    QuerySpec,
    TopPerGroup,
)

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from oracle.generator import RandomChooser, _col, _join, _table, world
from oracle.interpreter import interpret

PAY = _table(
    "o.pay",
    [
        _col("player_id", "string", "identifier"),
        _col("platform", "string", "attribute"),
        _col("amt", "double", "measure"),
    ],
)
PLAYERS = _table(
    "o.players",
    [_col("player_id", "string", "identifier"), _col("country", "string", "attribute")],
    role="dimension",
    key_columns=["player_id"],
    key_verified=True,
)
SNAPSHOT = world(RandomChooser(0)).snapshot.model_copy(
    update={
        "tables": [PLAYERS, PAY],
        "joins": [_join("o.pay", "o.players", [("player_id", "player_id")], False)],
        "metrics": [],
    }
)
# KR's best platform (ios, 5) fails "at most 2"; its aos (1) holds. JP's both hold.
ROWS = {
    "o.players": [("p1", "KR"), ("p2", "JP")],
    "o.pay": [
        ("p1", "ios", 5.0),
        ("p1", "aos", 1.0),
        ("p2", "ios", 2.0),
        ("p2", "aos", 1.5),
    ],
}
BY_COUNTRY_AND_PLATFORM = [
    Dimension(table="o.players", column="country", label="국가"),
    Dimension(table="o.pay", column="platform", label="플랫폼"),
]
SUM = Measure(table="o.pay", aggregation="sum", column="amt", label="합")


def _answers(spec: QuerySpec, want: list[tuple]) -> None:
    assert sorted(r.values for r in interpret(SNAPSHOT, spec, ROWS).rows) == sorted(want)
    for compiler in ("phase1", "plan"):
        out = differ(SNAPSHOT, spec, ROWS, compiler)
        assert out.kind == "match", (compiler, out.kind, out.detail)


def test_compare_keeps_the_groups_before_the_first_n_of_each_is_taken():
    spec = QuerySpec(
        answerable=True,
        measures=[SUM],
        dimensions=BY_COUNTRY_AND_PLATFORM,
        top_per_group=TopPerGroup(dimension=0, n=1),
        compare=[MeasureCompare(measure=0, op="<=", value=2.0)],
    )
    _answers(spec, [("KR", "aos", 1.0), ("JP", "ios", 2.0)])


def test_a_compare_of_a_derived_figure_reads_it_derived_over_every_group_first():
    # Each row's share of all four rows' 9.5: the share is of every group, then kept.
    spec = QuerySpec(
        answerable=True,
        measures=[SUM, Measure(label="비중", derive=Derived(op="share", of=0))],
        dimensions=BY_COUNTRY_AND_PLATFORM,
        top_per_group=TopPerGroup(dimension=0, n=1),
        compare=[MeasureCompare(measure=1, op="<", value=0.5)],
    )
    _answers(spec, [("KR", "aos", 1.0, 1.0 / 9.5), ("JP", "ios", 2.0, 2.0 / 9.5)])


def _top(plan: nodes.Part) -> list[nodes.Part]:
    chain = []
    while isinstance(plan, nodes.Part):
        chain.append(plan)
        plan = getattr(plan, "input", None)
    return chain


def test_the_plan_refuses_a_step_below_one_it_comes_after():
    spec = QuerySpec(
        answerable=True,
        measures=[SUM],
        dimensions=BY_COUNTRY_AND_PLATFORM,
        top_per_group=TopPerGroup(dimension=0, n=1),
        compare=[MeasureCompare(measure=0, op="<=", value=2.0)],
    )
    plan = compile_plan(SNAPSHOT, spec, today_is=date(2026, 8, 5)).plan
    chain = _top(plan)
    rank = next(p for p in chain if isinstance(p, nodes.Rank))
    keep = rank.input
    assert isinstance(keep, nodes.Keep)  # compare below the first n per group
    check_i16(plan)
    # The other order: the first n per group taken before compare keeps the groups.
    swapped = dataclasses.replace(keep, input=dataclasses.replace(rank, input=keep.input))
    with pytest.raises(PlanBug) as refused:
        check_i16(swapped)
    assert refused.value.code == "bug.order"


def test_every_plan_node_has_its_place_in_the_order():
    parts = {
        cls
        for _, cls in inspect.getmembers(nodes, inspect.isclass)
        if issubclass(cls, nodes.Part)
        and cls is not nodes.Part
        and cls.__module__ == nodes.__name__
    }
    assert parts - PLACE.keys() == set()
