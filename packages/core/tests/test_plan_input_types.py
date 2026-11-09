"""An inner result's output types do not replace a joined parent's column types.

QuerySpec.over currently binds no outer joins. The IR and lowerer do accept an
N:1 join above InnerRows, so exercise that boundary with a checked plan rather
than populating the lowerer's private type dictionary directly.
"""

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from sqlglot import exp
from test_query_semantics import column, loaded, snapshot, table
from trino_duckdb import to_duckdb

from core.query.plan import compile_plan
from core.query.plan.bound import BoundJoin, JoinEvidence
from core.query.plan.check import check_i11, check_i14, check_plan
from core.query.plan.lower import lower
from core.query.plan.nodes import Aggregate, InnerRows, JoinN1, Project, walk
from core.query.plan.resolve import resolve
from core.query.plan.resolve_tables import bound_column, bound_table
from core.query.spec import Dimension, InnerQuery, Measure, QuerySpec
from core.sqltree import render


@pytest.mark.parametrize(
    ("inner_type", "parent_type", "cast_parent"),
    [
        ("double", "decimal(5,0)", True),
        ("decimal(5,0)", "double", False),
    ],
)
def test_a_parent_average_keeps_its_type_when_an_inner_figure_has_the_same_name(
    inner_type, parent_type, cast_parent
):
    facts = table(
        "d.facts",
        [column("member", "bigint", "identifier"), column("amount", inner_type, "measure")],
    )
    parents = table(
        "d.parents",
        [column("member", "bigint", "identifier"), column("m0", parent_type, "measure")],
        role="dimension",
        key_columns=["member"],
        key_verified=True,
    )
    known = snapshot([facts, parents])
    asked = QuerySpec(
        answerable=True,
        over=InnerQuery(
            measures=[Measure(table=facts.id, column="amount", aggregation="sum", label="total")],
            dimensions=[Dimension(table=facts.id, column="member", label="member")],
        ),
        measures=[Measure(table="over", column="m0", aggregation="avg", label="average")],
    )
    today = date(2026, 9, 27)
    compiled = compile_plan(known, asked, today_is=today)
    shown = next(node for node in walk(compiled.plan) if isinstance(node, Project))
    assert isinstance(shown.input, Aggregate)
    inner = next(node for node in walk(shown.input.input) if isinstance(node, InnerRows))
    joined = BoundJoin(
        id="parent",
        child=inner.table.id,
        parent=bound_table(parents),
        pairs=(("d0", "member"),),
        parent_conditions=(),
        aligned_on=None,
        evidence=JoinEvidence("N:1", 1.0, True, False),
    )
    previous = shown.input.measures[0]
    measure = replace(
        previous,
        measure=replace(previous.measure, target=bound_column(parents, "m0", (joined,))),
    )
    plan = replace(
        shown,
        input=replace(
            shown.input,
            input=JoinN1(input=inner, via=(joined,)),
            measures=(measure,),
        ),
    )
    # The same checks used before and after lowering accept this IR.
    check_plan(plan, resolve(known, asked, today=today))
    result = lower(plan)
    check_i11(known, result, None, None)
    check_i14(plan, result)
    [average] = list(result.tree.find_all(exp.Avg))
    assert isinstance(average.this, exp.Cast) == cast_parent
    ref = average.this.this if cast_parent else average.this
    parent = next(t for t in result.tree.find_all(exp.Table) if t.name == "parents")
    assert isinstance(ref, exp.Column) and (ref.table, ref.name) == (parent.alias, "m0")
    if cast_parent:
        assert average.this.to.this == exp.DataType.Type.DOUBLE

    with loaded(
        known,
        {
            facts.id: [(1, Decimal(4)), (2, Decimal(8))],
            parents.id: [(1, Decimal(0)), (2, Decimal(1))],
        },
    ) as db:
        assert db.execute(to_duckdb(render(result.tree))).fetchall() == [(0.5,)]
