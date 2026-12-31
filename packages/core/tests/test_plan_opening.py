"""What a period opens with (definition table shift.period, Measure.opening): the figure of the one
day before its first. The share of the water there at the start of May that was let out in it is of
two figures counted over two periods, and only the second of them could be asked. Made-up tables."""

from datetime import date
from typing import Any

import pytest
from oracle.engine import differ
from test_beside_a_state import _READ, DAM, LEVELS, RELEASES

from core.knowledge.model import KnowledgeSnapshot
from core.query.intent import tool_spec
from core.query.plan import PlanRefusal, compile_plan
from core.query.spec import Derived, Dimension, Measure, Period, QuerySpec

TODAY = date(2026, 12, 24)
MAY = Period(start=date(2026, 5, 1), end=date(2026, 5, 31), quote="May 2026")
LET_OUT = Measure(table=RELEASES.id, aggregation="sum", column="litres", label="let out")
THERE = Measure(
    table=LEVELS.id, aggregation="sum", column="litres", label="there at first", opening=True
)
SHARE = Measure(label="share", derive=Derived(op="ratio", of=0, other=1), decimals=4)
BY_MONTH = Dimension(table=LEVELS.id, column="read_on", time_grain="month", label="month")
BY_TANK = Dimension(table="dam.tanks", column="tank_id", label="tank")
ROWS: dict[str, list[tuple]] = {
    "dam.tanks": [("a", None), ("b", None), ("c", None)],
    LEVELS.id: [
        *((date.fromisoformat(day), tank, litres) for day, tank, litres in _READ),
        (date(2026, 4, 30), "b", 30),
        (date(2026, 3, 31), "a", 100),
        (date(2026, 3, 31), "b", 20),
        (date(2026, 4, 29), "a", 95),
    ],
    RELEASES.id: [
        ("r1", "a", date(2026, 5, 2), 30),
        ("r2", "a", date(2026, 5, 31), 6),
        ("r3", "b", date(2026, 5, 9), 12),
        ("r4", "b", date(2026, 4, 30), 9),
        ("r5", "a", date(2026, 4, 3), 60),
        ("r6", "a", date(2026, 6, 1), 7),
    ],
}


def asked(*measures: Measure, **more: Any) -> QuerySpec:
    return QuerySpec(answerable=True, measures=list(measures), **({"period": MAY} | more))


def answered(spec: QuerySpec) -> list[tuple]:
    out = differ(DAM, spec, ROWS)
    assert out.kind == "match", (out.kind, out.detail, out.refusal, out.undefined)
    assert out.actual is not None
    return sorted(out.actual, key=repr)


def test_a_month_s_figure_is_divided_by_what_the_month_opened_with():
    assert answered(asked(LET_OUT, THERE, SHARE)) == [(48, 120, 0.4)]
    # Of each tank its own; one with no water that evening has none to be a share of.
    each = answered(asked(LET_OUT, THERE, SHARE, dimensions=[BY_TANK]))
    assert each == [("a", 36, 90, 0.4), ("b", 12, 30, 0.4)]
    said = compile_plan(DAM, asked(LET_OUT, THERE, SHARE), today_is=TODAY).notes
    assert {n.code: n.params for n in said}["shift.opening"] == {
        "start": "2026-04-30",
        "end": "2026-04-30",
    }


def test_the_month_before_opened_with_its_own():
    """The share of April beside that of May: 69 of the 120 of 31 March, and 48 of 120."""
    april = LET_OUT.model_copy(update={"period_shift": "previous", "label": "let out in April"})
    there = THERE.model_copy(update={"period_shift": "previous", "label": "there on 31 March"})
    spec = asked(LET_OUT, THERE, april, there)
    assert answered(spec) == [(48, 120, 69, 120)]
    said = {n.code: n.params for n in compile_plan(DAM, spec, today_is=TODAY).notes}
    assert said["shift.previous_opening"]["start"] == "2026-03-31"
    assert (there.moved, THERE.moved, april.moved, LET_OUT.moved) == (
        "previous_opening",
        "opening",
        "previous",
        None,
    )


@pytest.mark.parametrize(
    ("more", "code"),
    [
        ({"period": None}, "opening.period"),
        ({"dimensions": [BY_MONTH]}, "opening.time_dimension"),
    ],
)
def test_it_is_of_one_period_and_of_no_bucket_of_time(more: dict[str, Any], code: str):
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(DAM, asked(THERE, **more), today_is=TODAY)
    assert refused.value.code == code


def _fields(snapshot: KnowledgeSnapshot | None) -> dict[str, Any]:
    schema = tool_spec(snapshot)["toolSpec"]["inputSchema"]["json"]
    return schema["$defs"]["Measure"]["properties"]


def test_a_writer_is_told_of_it_where_a_table_keeps_each_day_s_state():
    assert "opening" in _fields(DAM)
    events = DAM.model_copy(update={"tables": [t for t in DAM.tables if t.role != "snapshot"]})
    for without in (events, None):
        assert "opening" not in _fields(without)
    # The rest of a writer's words are the same with it and without.
    told = {k: v for k, v in _fields(DAM).items() if k != "opening"}
    assert told == _fields(events)


def test_an_answer_that_holds_none_is_stored_as_before():
    assert "opening" not in LET_OUT.model_dump(mode="json")
    assert THERE.model_dump(mode="json")["opening"] is True
    assert Measure.model_validate(THERE.model_dump(mode="json")) == THERE
