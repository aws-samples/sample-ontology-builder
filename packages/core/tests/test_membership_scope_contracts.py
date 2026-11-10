"""Membership keeps the applied side of a default scope and rejects unknown reads."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from test_plan_membership import (
    ITEMS,
    J_FI,
    TODAY,
    E,
    F,
    asked,
    changed_join,
    counts,
    ran,
    rows,
    world,
)
from test_query_semantics import loaded
from trino_duckdb import to_duckdb

from core.knowledge.model import TermKnowledge, TermRef
from core.knowledge.scope_coverage import coverage_query, scope_key
from core.query import plan
from core.query.plan import PlanRefusal, compile_plan
from core.query.spec import Condition


def default_term(*references):
    return TermKnowledge(
        term="our-organization",
        meaning="The organization's rows on each source",
        refers=list(references),
        default_filter=True,
        source="synthetic",
        added_by="synthetic",
        added_at=datetime(2026, 8, 1, tzinfo=UTC),
    )


def test_membership_ignores_an_unheld_parent_default_scope():
    known, data = world(), rows()
    child_scope = TermRef(table=F, column="eligible", values=["Y"])
    parent_scope = TermRef(table=ITEMS, column="excluded", values=["N"])
    term = default_term(child_scope, parent_scope)
    known = known.model_copy(update={"terms": [term]})
    known = changed_join(
        known,
        J_FI,
        scope_coverage={scope_key(child_scope): 1.0, scope_key(parent_scope): 0.0},
    )
    # Every scoped fact finds its item. The parent's different default scope contains
    # only i3, which no fact references. The two coverage measurements can both hold.
    data[ITEMS] = [("i1", "e1", "Y"), ("i2", "e2", "Y"), ("i3", "e3", "N")]
    data[E].append(("e3", "alias-three", "N"))
    edge = next(edge for edge in known.joins if edge.id == J_FI)
    with loaded(known, data) as db:
        assert db.execute(to_duckdb(coverage_query(known, edge, child_scope))).fetchone() == (3, 3)
        assert db.execute(to_duckdb(coverage_query(known, edge, parent_scope))).fetchone() == (1, 0)
    spec = asked(
        defaulted=[term.term],
        filters=[Condition(table=F, column="eligible", op="=", value="Y")],
    )
    assert counts(ran(known, spec, data)[1]) == {"a": 3, "b": 2}


def test_membership_refuses_an_applied_default_scope_that_meets_no_parent():
    known, data = world(), rows()
    scope = TermRef(table=F, column="eligible", values=["Y"])
    term = default_term(scope)
    known = known.model_copy(update={"terms": [term]})
    known = changed_join(
        known,
        J_FI,
        coverage=2 / 3,
        inner_safe=False,
        scope_coverage={scope_key(scope): 0.0},
    )
    data[F] = [
        (*data[F][0][:3], "N", "N"),
        (*data[F][1][:3], "N", "N"),
        ("f3", "missing-item", data[F][2][2], "Y", "N"),
    ]
    edge = next(edge for edge in known.joins if edge.id == J_FI)
    with loaded(known, data) as db:
        assert db.execute(to_duckdb(coverage_query(known, edge, scope))).fetchone() == (1, 0)
    spec = asked(
        defaulted=[term.term],
        filters=[Condition(table=F, column="eligible", op="=", value="Y")],
    )
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, spec, today_is=TODAY)
    assert error.value.code == "data.join_unmet_scope"


def test_membership_rejects_an_unknown_lowered_read_with_a_coded_refusal(monkeypatch):
    """An unexpected execution read must not reach later SQL/table lookups or crash."""
    lower = plan.lower

    def with_unknown_read(*args, **kwargs):
        result = lower(*args, **kwargs)
        return replace(result, reads=result.reads | {"unregistered.execution_table"})

    monkeypatch.setattr(plan, "lower", with_unknown_read)
    with pytest.raises(PlanRefusal) as error:
        compile_plan(world(), asked(), today_is=TODAY)
    assert error.value.code == "membership.unverified"
