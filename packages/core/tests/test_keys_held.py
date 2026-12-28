"""The columns that hold another table's keys under a name that does not say so (core.analysis.
keys_held), and how their table's interpreter is told of those named for its things. Synthetic:
a carrier's parcels and its depots."""

import json

import pytest

from core.analysis.interpret import evidence, interpret
from core.analysis.keys_held import (
    COLUMNS_A_TABLE,
    COLUMNS_SHOWN,
    TABLES_A_COLUMN,
    VALUE_LENGTH,
    VALUES_SHOWN,
    held_keys,
)
from core.analysis.link_relationships import (
    BESIDE_KEY,
    CODES_ALONE,
    DENSE_KEYS,
    LOW_CARDINALITY_PARENT,
    PARENTS_ALIKE,
    SHORT_NAME,
    Condition,
    Measurement,
    Pair,
    Relationship,
)
from core.analysis.profile import ColumnProfile, TableProfile, ValueCount
from core.sources.catalog import Column, Table

LONG = "x" * (VALUE_LENGTH + 1)


def profiled(table, *columns):
    """`columns`: (name, how many different values, those shown)."""
    return TableProfile(
        database="d", table=table, status="profiled",
        columns=[
            ColumnProfile(
                name=name, type="string", non_null=60, distinct=distinct, values_complete=False,
                values=[ValueCount(value=v, count=1) for v in values],
            )
            for name, distinct, values in columns
        ],
    )  # fmt: skip


DEPOT = profiled(
    "depot",
    ("depot_nm", 6, ["Harbour", "Airport", LONG, "North", "South", "East"]),
    ("dp_no", 6, ["D1", "D2", "D3", "D4", "D5", "D6"]),
)
PARCEL = profiled("parcel", ("no", 60, ["9001"]), ("dp", 4, ["D1", "D4"]), ("gd", 3, ["D1"]))
PROFILES = {"d.parcel": PARCEL, "d.depot": DEPOT}


def measured(found=60, rows_a_key=1):
    """Of sixty parcels with a value, `found` have a depot by it."""
    return Measurement(
        child_rows=75, child_null_key_rows=15, child_matched_rows=found, parent_rows=6,
        parent_matched_rows=4, joined_rows=found, max_parent_rows_per_child_key=1,
        max_child_rows_per_parent_key=20, max_rows_per_parent_key=rows_a_key,
    )  # fmt: skip


def pair(child, parent="depot", key="dp_no", why=LOW_CARDINALITY_PARENT, **said):
    return Relationship(
        **{
            "child_table": "d.parcel",
            "parent_table": f"d.{parent}",
            "pairs": [Pair(child=child, parent=key)],
            "evidence": [],
            "status": "shared_domain",
            "why": why,
            "measurement": measured(),
        }
        | said
    )


def test_a_column_is_told_of_the_table_its_values_are_the_keys_of():
    [held] = held_keys([pair("dp", measurement=measured(54))], PROFILES)["d.parcel"]
    assert (held.column, held.table, held.key) == ("dp", "d.depot", "dp_no")
    # Of the rows holding a value; the keys there are, and the values the column has.
    assert (held.found, held.keys, held.values) == (0.9, 6, 4)
    # The key first, a few values of each, the long one left out.
    assert VALUES_SHOWN == 4
    assert list(held.shown.items()) == [
        ("dp_no", ["D1", "D2", "D3", "D4"]),
        ("depot_nm", ["Harbour", "Airport", "North", "South"]),
    ]


@pytest.mark.parametrize("why", [CODES_ALONE, SHORT_NAME, LOW_CARDINALITY_PARENT, PARENTS_ALIKE])
def test_only_what_the_names_leave_unsaid_is_told(why):
    assert held_keys([pair("dp", why=why)], PROFILES).keys() == {"d.parcel"}


@pytest.mark.parametrize(
    "said",
    [
        {"why": "", "status": "join"},  # joined already: the evidence says it
        {"why": DENSE_KEYS},  # two tables numbering their own rows
        {"why": BESIDE_KEY},
        {"measurement": None},
        {"measurement": measured(rows_a_key=2)},  # several rows hold it: no thing a value names
        {"parent_conditions": [Condition(column="grp", value="A")]},
        {"pairs": [Pair(child="dp", parent="dp_no"), Pair(child="no", parent="depot_nm")]},
        {"pairs": [Pair(child="gone", parent="dp_no")]},
        {"parent_table": "d.gone"},
        {"child_table": "d.gone"},
    ],
)
def test_anything_else_is_not(said):
    assert held_keys([pair("dp", **said)], PROFILES) == {}


def test_a_parent_measured_before_its_keys_were_counted_is_told():
    assert held_keys([pair("dp", measurement=measured(rows_a_key=None))], PROFILES)


def test_the_most_found_come_first_and_a_table_is_told_of_no_more_than_it_can_weigh():
    lists = [f"list{n}" for n in range(TABLES_A_COLUMN + 2)]
    wide = profiled("wide", *((f"c{n:02}", 3, ["D1"]) for n in range(COLUMNS_A_TABLE + 3)))
    profiles = {"d.parcel": wide} | {
        f"d.{name}": profiled(name, ("dp_no", 6, ["D1"])) for name in lists
    }
    every = [
        pair(c.name, parent, measurement=measured(30 + i + j))
        for i, c in enumerate(wide.columns)
        for j, parent in enumerate(lists)
    ]
    told = held_keys(every, profiles)["d.parcel"]
    assert len({h.column for h in told}) == COLUMNS_A_TABLE
    assert [h.table for h in told[:TABLES_A_COLUMN]] == ["d.list4", "d.list3", "d.list2"]
    assert len(told) == COLUMNS_A_TABLE * TABLES_A_COLUMN
    assert told[0].column == wide.columns[-1].name


def test_a_wide_table_shows_its_key_and_the_columns_beside_it():
    wide = profiled(
        "depot", *((f"c{n}", 6, ["1"]) for n in range(COLUMNS_SHOWN + 5)), ("dp_no", 6, ["D1"])
    )
    [held] = held_keys([pair("dp")], PROFILES | {"d.depot": wide})["d.parcel"]
    assert list(held.shown) == ["dp_no", *(f"c{n}" for n in range(COLUMNS_SHOWN - 1))]


TABLE = Table(
    database="d", name="parcel", columns=[Column(name=c, type="string") for c in ("no", "dp", "gd")]
)


def test_the_interpreter_of_that_table_alone_is_told_how_to_read_them():
    plain = evidence(TABLE, PARCEL, [], {})
    assert "keys_held" not in plain
    held = held_keys([pair("dp")], PROFILES)["d.parcel"]
    told = evidence(TABLE, PARCEL, [], {}, held)
    said = told.pop("keys_held")
    assert told == plain
    assert said["columns"] == [h.model_dump() for h in held]
    assert "names a row of another table" in said["how_to_read"]


def test_the_model_is_shown_them_each_time_it_is_asked():
    seen = []

    def invoke(payload):
        seen.append(json.dumps(payload))
        return {
            "stopReason": "end_turn",
            "usage": {"inputTokens": 1, "outputTokens": 1},
            "output": {"message": {"content": [{"text": "no"}]}},
        }

    held = held_keys([pair("dp")], PROFILES)["d.parcel"]
    interpret(TABLE, PARCEL, [], {}, invoke, "model", held)
    assert len(seen) == 2 and all("keys_held" in one and "d.depot" in one for one in seen)
