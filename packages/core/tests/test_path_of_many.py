"""A relationship under a condition that leads back to rows which belong to one of its own
(definition table path.of_many, D78): a driver's one express trip, of all the driver's trips.

The analysis may measure it so: among the express trips each driver is named once. A question of
the drivers whose trips had a claim was answered by it with nothing said: of the express trips
alone, a tenth of the drivers there were."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.resolve_tables import nearest
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from test_query_semantics import _plain, _ran, column, join, loaded, snapshot, table

DRIVERS, TRIPS, CLAIMS, PLACES = "d.drivers", "d.trips", "d.claims", "d.places"


def _keyed(name: str, *columns, role: str = "event"):
    key = [column("id", "bigint", "identifier"), *columns]
    return table(name, key, role=role, key_columns=["id"], key_verified=True, label=name[2:])


TABLES = [
    _keyed(DRIVERS, column("region", "varchar", "attribute"), role="dimension"),
    _keyed(
        TRIPS,
        column("driver_id", "bigint", "identifier"),
        column("kind", "varchar", "attribute"),
        column("km", "bigint", "measure"),
        column("ends_at", "bigint", "identifier"),
    ),
    _keyed(
        CLAIMS,
        column("trip_id", "bigint", "identifier"),
        column("level", "varchar", "attribute"),
    ),
    _keyed(PLACES, column("sort", "varchar", "attribute"), role="dimension"),
]


def _under(child: str, parent: str, pair, condition, name: str):
    """A relationship that holds of the parent's rows a condition keeps."""
    held = join(child, parent, pair)
    return held.model_copy(update={"id": name, "parent_conditions": [condition]})


OF_DRIVER = join(TRIPS, DRIVERS, ("driver_id", "id"))
OF_TRIP = join(CLAIMS, TRIPS, ("trip_id", "id"))
EXPRESS = _under(DRIVERS, TRIPS, ("id", "driver_id"), ("kind", "express"), "express")
GRAVE = _under(TRIPS, CLAIMS, ("id", "trip_id"), ("level", "grave"), "grave")
DEPOT = _under(TRIPS, PLACES, ("ends_at", "id"), ("sort", "depot"), "depot")
KNOWN = snapshot(TABLES, [OF_DRIVER, OF_TRIP, EXPRESS, GRAVE, DEPOT])
ROWS = {
    DRIVERS: [(1, "north"), (2, "north"), (3, "south"), (4, "south")],
    TRIPS: [
        (11, 1, "express", 10, 7),
        (12, 1, "local", 20, 8),
        (13, 2, "local", 40, 7),
        (14, 3, "express", 80, 8),
        (15, 3, "local", 160, 7),
        (16, None, "local", 320, None),
    ],
    # The claims of drivers 1, 2 and 3; one alone is grave, of an express trip.
    CLAIMS: [(21, 11, "grave"), (22, 13, "light"), (23, 15, "light"), (24, 12, "light")],
    PLACES: [(7, "depot"), (8, "shop")],
}


def spec(**said) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, **said})


def number(table_id: str, label: str = "수", **extra) -> dict:
    return {"table": table_id, "aggregation": "count", "label": label, **extra}


def where(table_id: str, name: str, value: str, op: str = "=", **extra) -> dict:
    return {"table": table_id, "column": name, "op": op, "value": value, **extra}


def answered(asked: QuerySpec, known=KNOWN) -> list[tuple]:
    plan = compile_plan(known, asked, today_is=date(2026, 12, 3))
    got, _ = answer_rows(plan, [list(r) for r in _ran(loaded(known, ROWS), plan.sql)])
    assert differ(known, asked, ROWS).kind == "match"
    return [tuple(_plain(v) for v in r) for r in got]


def refused(asked: QuerySpec, known=KNOWN) -> str:
    with pytest.raises(PlanRefusal) as caught:
        compile_plan(known, asked, today_is=date(2026, 12, 3))
    assert differ(known, asked, ROWS).kind == "uncovered"  # nor does the definition say what it is
    return caught.value.code


DRIVEN = {"table": DRIVERS, "column": "id", "aggregation": "count_distinct", "label": "기사 수"}


def test_drivers_kept_by_what_their_trips_are_are_not_kept_by_one_of_them():
    """The drivers of a light claim are three: read by their one express trip, none."""
    light = where(CLAIMS, "level", "light")
    for asked in (
        spec(measures=[DRIVEN], filters=[light]),
        spec(measures=[DRIVEN], filters=[where(TRIPS, "kind", "local")]),
        spec(measures=[DRIVEN], dimensions=[{"table": TRIPS, "column": "kind", "label": "종류"}]),
    ):
        assert refused(asked) in {"path.none", "across.unreachable", "condition.unreachable"}
    # Beside the claims, a driver is asked for by those of the driver's own, of every trip (D80).
    beside = spec(measures=[DRIVEN, number(CLAIMS, "사고")], filters=[light])
    assert answered(beside) == [(3, 3)]
    # What is asked is told of the trips, or by whether there is such a trip.
    of_trips = DRIVEN | {"table": TRIPS, "column": "driver_id"}
    assert answered(spec(measures=[of_trips], filters=[where(TRIPS, "kind", "local")])) == [(3,)]
    local = {"table": TRIPS, "filters": [where(TRIPS, "kind", "local")], "within": "ever"}
    assert answered(spec(measures=[DRIVEN], rows_in=[local])) == [(3,)]


def test_one_of_many_is_followed_where_it_is_named():
    """The drivers by how far their express trip went: asked of that trip, it is what is meant."""
    far = {"table": TRIPS, "column": "km", "label": "거리", "via": ["express"]}
    found = answered(spec(measures=[DRIVEN], dimensions=[far]))
    assert sorted(found, key=str) == [(10, 1), (80, 1), (None, 2)]


def test_a_row_belongs_to_its_own_as_before():
    by_region = {"table": DRIVERS, "column": "region", "label": "지역"}
    km = {"table": TRIPS, "column": "km", "aggregation": "sum", "label": "거리"}
    found = answered(spec(measures=[km], dimensions=[by_region]))
    assert sorted(found, key=str) == [("north", 70), ("south", 240), (None, 320)]
    # A claim's driver, by way of its trip.
    north = where(DRIVERS, "region", "north")
    assert answered(spec(measures=[number(CLAIMS)], filters=[north])) == [(3,)]


def test_a_reference_that_names_one_sort_of_a_table_is_followed_as_before():
    """The depot a trip ends at: a place names no trip back, and is one of nobody's many."""
    depot = where(PLACES, "sort", "depot")
    assert answered(spec(measures=[number(TRIPS)], filters=[depot])) == [(3,)]
    assert nearest(KNOWN)[TRIPS] == {DRIVERS: (1, 1), PLACES: (1, 1)}
    assert DRIVERS not in nearest(KNOWN)


def test_it_is_one_of_many_only_by_the_very_columns_that_name_it():
    """The trip a driver is on now is the driver's own word for it, and no pick of their many."""
    drivers = TABLES[0].model_copy(
        update={"columns": [*TABLES[0].columns, column("now_on", "bigint", "identifier")]}
    )
    now = _under(DRIVERS, TRIPS, ("now_on", "id"), ("kind", "local"), "now")
    known = snapshot([drivers, *TABLES[1:]], [OF_DRIVER, OF_TRIP, now])
    assert nearest(known)[DRIVERS] == {TRIPS: (1, 1)}
    # Nor is it one where the way back holds of some rows alone, or leads to a key that repeats.
    some = OF_DRIVER.model_copy(update={"parent_conditions": [("region", "north")]})
    assert TRIPS in nearest(snapshot(TABLES, [some, EXPRESS]))[DRIVERS]
    repeats = OF_DRIVER.model_copy(update={"parent_unique": False})
    assert TRIPS in nearest(snapshot(TABLES, [repeats, EXPRESS]))[DRIVERS]
