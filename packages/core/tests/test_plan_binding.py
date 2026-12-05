"""Where a spec writes each number of a definition held in parts (plan/binding.py)."""

import pytest
from test_plan_held import COUNT, SNAP, SOURCE, avg_of, col, num, plus, spec, times

from core.query.held import HeldDefinition
from core.query.plan.binding import misbound, repair, said
from core.query.plan.held import minted, placed
from core.query.spec import Condition, ConditionTree, Expression


def parts(
    figure: dict | None = None, condition: dict | None = None, words: str = ""
) -> HeldDefinition:
    """A definition held in parts: its words write one number more than it uses."""
    found = minted(
        SNAP,
        term="t",
        source=SOURCE,
        words=words + " and 99",
        table="bank.risk",
        figure=Expression.model_validate(figure) if figure else None,
        condition=(
            ConditionTree.model_validate(condition)
            if condition and "table" not in condition
            else Condition.model_validate(condition)
            if condition
            else None
        ),
        others={},
    )
    assert found is not None and not found.whole and found.parts
    return found


def threshold(op: str = ">", on: str = "overdue_ratio") -> dict:
    return {"table": "bank.risk", "column": on, "op": op, "value": "0.3"}


HIGH = parts(condition=threshold(), words="overdue ratio over 0.3")
WEIGHTS = parts(
    figure=plus(times(num(0.6), col("behaviour")), times(num(0.4), col("relation"))),
    words="0.6 behaviour 0.4 relation",
)


def test_a_threshold_on_its_column_by_its_op_is_bound():
    assert misbound(spec(measures=COUNT, filters=[threshold()]), [HIGH]) == []
    compared = {"compared": {"expression": col("overdue_ratio"), "op": ">", "value": 0.3}}
    assert misbound(spec(measures=COUNT, filters=[compared]), [HIGH]) == []
    # Under a tree of the question's own.
    tree = {
        "any_of": [
            threshold(),
            {"table": "bank.risk", "column": "segment", "op": "=", "value": "B"},
        ]
    }
    assert misbound(spec(measures=COUNT, filters=[tree]), [HIGH]) == []


@pytest.mark.parametrize(
    "written",
    [
        threshold(on="utilization_ratio"),
        threshold(op=">="),
        {"none_of": [threshold(op="<=")]},
    ],
    ids=["other column", "other op", "complement"],
)
def test_a_threshold_elsewhere_is_misbound_and_said_where(written):
    found = misbound(spec(measures=COUNT, filters=[written]), [HIGH])
    assert [(m.part.number, m.part.role) for m in found] == [("0.3", "threshold")]
    assert "overdue_ratio > 0.3" in found[0].told()
    told = repair(found)
    assert "[told.misbound]" in told and found[0].written in told
    [n] = said(found)
    assert n.code == "told.misbound" and n.params["number"] == "0.3"


def test_a_number_written_nowhere_is_left_to_the_presence_check():
    assert misbound(spec(measures=COUNT), [HIGH]) == []


def test_weights_bound_in_either_order_and_swapped_weights_misbound():
    turned = plus(times(col("relation"), num(0.4)), times(col("behaviour"), num(0.6)))
    assert misbound(spec(measures=[avg_of(turned)]), [WEIGHTS]) == []
    swapped = plus(times(num(0.4), col("behaviour")), times(num(0.6), col("relation")))
    found = misbound(spec(measures=[avg_of(swapped)]), [WEIGHTS])
    assert sorted(m.part.number for m in found) == ["0.4", "0.6"]


def test_a_divisor_an_addend_and_a_mapped_value_are_bound_by_their_shape():
    mapped = {
        "mapped": {
            "table": "bank.risk",
            "column": "segment",
            "numbers": [{"value": "A", "number": 2}, {"value": "B", "number": 1}],
        }
    }
    told = parts(
        figure={"op": "-", "left": {"op": "/", "left": mapped, "right": num(4)}, "right": num(3)},
        words="A is 2, B is 1, divided by 4, less 3",
    )
    same = {"op": "-", "left": {"op": "/", "left": mapped, "right": num(4)}, "right": num(3)}
    assert misbound(spec(measures=[avg_of(same)]), [told]) == []
    turned = {
        "mapped": {
            "table": "bank.risk",
            "column": "segment",
            "numbers": [{"value": "A", "number": 1}, {"value": "B", "number": 2}],
        }
    }
    other = {"op": "-", "left": {"op": "/", "left": num(4), "right": turned}, "right": num(3)}
    found = {m.part.number for m in misbound(spec(measures=[avg_of(other)]), [told])}
    # Its 3 is taken from another figure than the told one: misbound too.
    assert found == {"1", "2", "3", "4"}


def test_the_code_s_own_nodes_and_whole_definitions_are_not_read():
    whole = HIGH.model_copy(update={"whole": True, "id": "d00000001", "term": "w"})
    kept = placed(spec(measures=COUNT, filters=[{"definition": whole.id}]), {whole.id: whole})
    # The code wrote 0.3 on overdue_ratio; the part on utilization is not misbound by it.
    other = HIGH.model_copy(
        update={
            "parts": [
                HIGH.parts[0].model_copy(
                    update={"operand": Expression.model_validate(col("utilization_ratio"))}
                )
            ]
        }
    )
    assert misbound(kept.spec, [other, whole]) == []
