"""What may be said of a result beyond its rows is computed from them (core.query.result_facts)."""

import random
from decimal import Decimal

from core.query.result_facts import column_extremes, value_counts

STORES = [
    ["Harbor", "120", "0.31", "late"],
    ["Mill", "480", "0.31", "on time"],
    ["Quay", "480", None, "late"],
    ["Station", "75", "0.02", ""],
]
COLUMNS = ["store", "orders", "return_rate", "delivery"]


def test_a_tie_is_said_as_one_and_an_empty_cell_is_counted_not_a_reason_to_say_nothing():
    orders, returns = column_extremes(COLUMNS, STORES)
    assert orders == {
        "column": "orders", "highest": "480", "highest_row": "Mill",
        "highest_tied": {"rows": 2, "named": ["Mill", "Quay"]},
        "lowest": "75", "lowest_row": "Station", "rows": 4,
    }  # fmt: skip
    # One store has no rate: the highest is of those that have one, and how many do not is said.
    assert returns["highest_tied"] == {"rows": 2, "named": ["Harbor", "Mill"]}
    assert (returns["lowest_row"], returns["empty"], returns["rows"]) == ("Station", 1, 4)


def test_a_long_tie_says_how_many_and_names_a_few():
    rows = [[f"R{i:02}", "7"] for i in range(9)] + [["R99", "3"]]
    (facts,) = column_extremes(["route", "stops"], rows)
    assert facts["highest_tied"]["rows"] == 9
    assert facts["highest_tied"]["named"] == ["R00", "R01", "R02", "R03", "R04"]
    assert "lowest_tied" not in facts


def test_a_column_all_rows_share_a_value_in_has_no_highest_row():
    rows = [["Harbor", "5"], ["Mill", "5"]]
    assert column_extremes(["store", "branches"], rows) == []
    # The one row of a result is what it holds.
    assert column_extremes(["branches"], [["5"]])[0]["highest"] == "5"


def test_a_row_is_named_by_as_many_columns_as_tell_it_apart():
    rows = [["2024-01", "Harbor", "3"], ["2024-01", "Mill", "9"], ["2024-02", "Harbor", "4"]]
    (facts,) = column_extremes(["month", "store", "orders"], rows)
    assert facts["highest_row"] == "2024-01 · Mill" and facts["lowest_row"] == "2024-01 · Harbor"


def test_how_many_rows_each_value_of_a_short_column_has():
    assert value_counts(COLUMNS, STORES) == [
        {"column": "delivery", "counts": {"late": 2, "on time": 1}, "empty": 1}
    ]
    # Neither what names the rows, nor numbers, nor a column of too many values.
    many = [[f"S{i}", str(i), f"note {i % 13}"] for i in range(40)]
    assert value_counts(["store", "orders", "note"], many) == []


def test_the_facts_are_what_every_row_gives():
    """Against a plain count of the rows, over results of every shape."""
    draw = random.Random(20261222)
    for _ in range(200):
        rows = [
            [
                f"N{i:03}",
                draw.choice([None, str(draw.randint(0, 6)), str(draw.randint(0, 6))]),
                draw.choice(["a", "b", "c", None]),
            ]
            for i in range(draw.randint(2, 40))
        ]
        held = {r[0]: Decimal(r[1]) for r in rows if r[1] is not None}
        facts = column_extremes(["name", "n", "kind"], rows)
        if len(set(held.values())) < 2:
            assert facts == []
        else:
            (found,) = facts
            for side, value in (("highest", max(held.values())), ("lowest", min(held.values()))):
                holding = [name for name, n in held.items() if n == value]
                assert Decimal(found[side]) == value and found[f"{side}_row"] == holding[0]
                tied = found.get(f"{side}_tied", {"rows": 1})
                assert tied["rows"] == len(holding)
            assert found["rows"] == len(rows) and found.get("empty", 0) == len(rows) - len(held)
        for each in value_counts(["name", "n", "kind"], rows):
            assert sum(each["counts"].values()) + each.get("empty", 0) == len(rows)
            assert all(n == sum(1 for r in rows if r[2] == v) for v, n in each["counts"].items())
