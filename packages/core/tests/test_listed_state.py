"""Rows listed, with no figure of them, asked as they stood on a day (settle.by_sense, D29): "the
names of the tanks that were too full that day". Of a table kept by the day, the rows of one day
are that state, as a figure of them is; the listing was sent past the first path all the same,
for the sense of time it was asked in. Made-up tables only."""

from datetime import date

import pytest
from test_beside_a_state import DAM, ROWS, TODAY, _asked, _on
from test_query_semantics import on_duck

from core.query.answer import _compiled
from core.query.plan import PlanRefusal, compile_plan
from core.query.settle import by_sense
from core.query.spec import QuerySpec

LAST = {"start": "2026-05-31", "end": "2026-05-31", "quote": "May 31, 2026"}
MAY = {"start": "2026-05-01", "end": "2026-05-31", "quote": "May 2026"}
FULL = _on("levels.litres", ">", "50")


def _listing(of: str, *names: str, sense: str = "day_state", **more) -> QuerySpec:
    place = f"dam.{of}"
    return QuerySpec.model_validate(
        {
            "answerable": True,
            "records_from": {"table": place},
            "dimensions": [{"table": place, "column": n, "label": n} for n in names],
            "time_sense": sense,
        }
        | more
    )


def _rows(spec: QuerySpec) -> list[list[str | None]]:
    """What a listing gives, read by its sense of time; as where it states none."""
    reading = by_sense(DAM, spec)
    assert not reading.refused and reading.spec.time_sense == "unstated"
    assert (reading.notes, reading.read, reading.apart) == ((), (), ())
    asked = spec.period.quote if spec.period else ""
    made = _compiled(DAM, reading.spec, asked, TODAY, sense_read=reading.read)
    assert made.ready is not None, made.said
    unstated = spec.model_copy(update={"time_sense": "unstated"})
    assert made.ready.sql == compile_plan(DAM, unstated, today_is=TODAY).sql
    return sorted(on_duck(DAM, ROWS)("", made.ready.sql).rows)


def _left(spec: QuerySpec) -> None:
    """Its sense of time is left to the plan, which plans none of a listing."""
    assert by_sense(DAM, spec).spec == spec and not by_sense(DAM, spec).refused
    with pytest.raises(PlanRefusal) as error:
        compile_plan(DAM, spec, today_is=TODAY)
    assert (error.value.code, error.value.params["field"]) == ("plan.unplanned", "time_sense")


def test_the_tanks_too_full_on_a_day_are_listed():
    """a held 60 litres on the last of May, and b 40; the day before a held 70."""
    on = {"table": "dam.levels", "column": "read_on"}
    for period in (LAST, LAST | {"column": on}):
        spec = _listing("levels", "tank_id", "litres", filters=[FULL], period=period)
        assert _rows(spec) == [["a", "60"]]


def test_the_day_may_be_said_by_a_condition():
    day = _on("levels.read_on", "=", "2026-05-31")
    assert _rows(_listing("levels", "tank_id", filters=[day])) == [["a"], ["b"]]


def test_the_newest_day_of_a_table_with_a_partition_for_each():
    assert _rows(_listing("gauges", "tank_id", "litres")) == [["a", "55"]]
    of_may = _listing("gauges", "tank_id", "litres", period=LAST)
    assert _rows(of_may) == [["a", "60"], ["b", "40"]]


def test_things_as_they_are_now():
    assert _rows(_listing("pumps", "pump_id")) == [["p1"], ["p2"]]


def test_what_happened_in_a_month_is_listed_as_what_happened():
    of_may = _listing("releases", "release_id", sense="period", period=MAY)
    assert _rows(of_may) == [["r1"], ["r2"]]


@pytest.mark.parametrize(
    "spec",
    [
        # A tank would be listed for each day of the month it was full on.
        _listing("levels", "tank_id", filters=[FULL], period=MAY),
        _listing("levels", "tank_id", filters=[FULL]),
        _listing("levels", "tank_id", sense="to_date", period=LAST),
        _listing("levels", "tank_id", sense="period", period=LAST),
        _listing("pumps", "pump_id", period=LAST),
        # What was let out on a day is no state of that day, and a tank's row is of no day.
        _listing("releases", "release_id", period=LAST),
        _listing("tanks", "tank_id"),
        _listing("tanks", "tank_id", sense="period", period=MAY),
    ],
    ids=[
        "of a month",
        "of every day",
        "to date",
        "over a period",
        "as they are now, on a day",
        "events",
        "things of no day",
        "things over a period",
    ],
)
def test_a_listing_of_another_sense_goes_to_the_next_path(spec):
    _left(spec)


def test_what_came_to_be_so_that_day_is_no_state_of_it():
    """The tanks that filled past it on the day, not those that were past it."""
    filled = FULL | {"reading": "entries"}
    spec = _listing("levels", "tank_id", filters=[filled], period=LAST)
    assert by_sense(DAM, spec).spec == spec


def test_a_listing_that_does_not_say_whose_rows_it_lists_is_left_as_it_was():
    """One stored before it was asked (RecordSource)."""
    spec = _listing("levels", "tank_id", filters=[FULL], period=LAST)
    _left(spec.model_copy(update={"records_from": None}))


def test_a_question_of_the_names_is_answered_at_once():
    spec = _listing("levels", "tank_id", filters=[FULL], period=LAST)
    found, model = _asked("Which tanks held more than 50 litres on May 31, 2026?", spec)
    assert (found.status, found.rows, len(model.calls)) == ("answered", [["a"]], 1)
    assert date.fromisoformat(LAST["end"]) < TODAY
