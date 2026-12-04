"""Selected paths keep endpoint, logical-parent and filter identity contracts."""

import pytest
from test_join_choices import ask, world
from test_join_roles import counted, dictionaries, flights

from core.query.join_choice import apply
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.resolve_tables import join_path
from core.query.spec import Condition, Dimension


def test_connected_via_must_end_at_the_referenced_table():
    known, _ = flights()
    # Both tables have an id. A real origin join must not silently turn a
    # breakdown by flight id into a breakdown by airport id.
    spec = counted(
        dimensions=[Dimension(table="d.flights", column="id", label="flight", via=["origin"])]
    )
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, spec)
    assert refused.value.code == "path.invalid"
    assert refused.value.params == {
        "start": "d.flights",
        "goal": "d.flights",
        "start_label": "d.flights",
        "goal_label": "d.flights",
        "field": "dimensions.0",
    }


def test_selected_path_must_reach_the_requested_logical_parent():
    known = dictionaries()
    # A valid kind relationship does not reach the status dictionary even
    # though the physical parent table is the same.
    selected = join_path(
        known,
        "d.visits",
        "d.codes",
        via=["visit-status"],
        parent_conditions=[("domain", "status")],
    )
    assert [join.id for join in selected] == ["visit-status"]
    with pytest.raises(PlanRefusal) as refused:
        join_path(
            known,
            "d.visits",
            "d.codes",
            via=["visit-kind"],
            parent_conditions=[("domain", "status")],
        )
    assert refused.value.code == "path.invalid"
    assert refused.value.params == {
        "start": "d.visits",
        "goal": "d.codes",
        "start_label": "d.visits",
        "goal_label": "d.codes",
    }


def test_invalid_filter_role_asks_for_and_updates_only_that_filter():
    known, spec, _ = world()
    origin = Condition(table="d.airports", column="state", op="=", value="CA", via=["origin"])
    invalid_destination = Condition(
        table="d.airports", column="state", op="=", value="WA", via=["missing"]
    )
    invalid = spec.model_copy(update={"dimensions": [], "filters": [origin, invalid_destination]})
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, invalid)
    assert refused.value.code == "path.invalid"
    assert refused.value.params == {
        "start": "d.flights",
        "goal": "d.airports",
        "start_label": "d.flights",
        "goal_label": "d.airports",
        "field": "filters.1",
    }
    result = ask(known, invalid, lambda *_: pytest.fail("an invalid filter must not run"))
    assert result.status == "needs_clarification"
    assert result.clarification is not None
    assert {option.join_path.field for option in result.clarification.options} == {"filters.1"}
    choice = next(
        option.join_path
        for option in result.clarification.options
        if option.join_path.via == ["destination"]
    )
    fixed = apply(known, result.spec, choice)
    assert fixed.filters[0] == origin
    assert fixed.filters[1].via == ["destination"]
    assert invalid.filters[1].via == ["missing"]
