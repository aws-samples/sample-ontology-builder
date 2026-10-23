"""Two link gaps (synthetic tables only): a child naming one parent key in two roles (a
trip's origin and destination places) joins it by both, and a table keyed by a time and
an entity column (a station's daily reading) is counted so, and joined from a table
holding both."""

import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import linkbench

from core.analysis import link

PLACES = 3_000


def joins(result):
    return {
        (r.child_table, tuple((p.child, p.parent) for p in r.pairs), r.parent_table): r
        for r in result.relationships
        if r.status == "join"
    }


def trips(*, numbered: bool = False):
    """Places coded P1..P2999; trips from one of three places to one of 1,000 others, a
    line number 1 to 7 beside. `numbered`: places keyed 1..N, trips naming them so."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    code = "CAST(i AS VARCHAR)" if numbered else "'P' || CAST(i AS VARCHAR)"
    db.execute(
        f"CREATE TABLE tpch.place AS SELECT {code} AS code, 'n' || CAST(i AS VARCHAR) AS label, "
        f"CAST(i % 50 AS VARCHAR) AS region FROM range(1, {PLACES}) t(i)"
    )
    ref = "CAST({} AS VARCHAR)" if numbered else "'P' || CAST({} AS VARCHAR)"
    db.execute(
        "CREATE TABLE tpch.trip AS SELECT 't' || CAST(j AS VARCHAR) AS trip_id, "
        f"{ref.format('1 + j % 3')} AS origin, {ref.format('100 + (j * 7) % 1000')} AS dest, "
        "CAST(1 + j % 7 AS VARCHAR) AS line_no FROM range(5000) t(j)"
    )
    return db


def test_a_child_naming_one_key_in_two_roles_joins_it_by_both():
    db = trips()
    found = joins(link.discover(linkbench.profiles(db), {}, linkbench.querier(db)))
    dest = ("tpch.trip", (("dest", "code"),), "tpch.place")
    origin = ("tpch.trip", (("origin", "code"),), "tpch.place")
    # The origin's three codes are too few to meet the places' sketch: looked up because
    # the destination beside it is found in the same key.
    assert dest in found and origin in found
    assert found[origin].measurement.child_matched_rows == 5000


def test_a_small_number_beside_a_key_is_not_looked_up_in_it():
    db = trips(numbered=True)
    found = joins(link.discover(linkbench.profiles(db), {}, linkbench.querier(db)))
    # 1 to 7 is in every key counted from 1: never joined for its sibling's sake.
    assert not [j for j in found if j[1][0][0] == "line_no"]


def readings(*, repeated: bool = False):
    """Daily readings of three stations (one a station and day, or a day read twice when
    `repeated`); flights naming a station and a day."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.reading AS SELECT s.code AS station, "
        "DATE '2000-01-01' + CAST(h AS INTEGER) AS read_day, "
        "CAST((h * 7 + length(s.code)) % 30 AS VARCHAR) AS temperature "
        "FROM (VALUES ('EAST'), ('WEST'), ('NORTH')) s(code), range(9000) t(h)"
        + (" UNION ALL SELECT 'EAST', DATE '2000-01-01', '1'" if repeated else "")
    )
    db.execute(
        "CREATE TABLE tpch.flight AS SELECT 'f' || CAST(j AS VARCHAR) AS flight_id, "
        "CASE j % 3 WHEN 0 THEN 'EAST' WHEN 1 THEN 'WEST' ELSE 'NORTH' END AS station, "
        "DATE '2000-01-01' + CAST((j * 13) % 900 AS INTEGER) AS read_day, "
        "CAST(j % 500 AS VARCHAR) AS seats FROM range(4000) t(j)"
    )
    return db


KEY = ("tpch.flight", (("read_day", "read_day"), ("station", "station")), "tpch.reading")


@pytest.mark.parametrize("repeated", [False, True], ids=["unique", "a day read twice"])
def test_a_time_and_entity_key_is_counted_and_joined(repeated):
    db = readings(repeated=repeated)
    found = joins(link.discover(linkbench.profiles(db), {}, linkbench.querier(db)))
    # A day read twice of 27,000 readings is a near-unique key: joined, its repeat counted.
    assert KEY in found
    assert found[KEY].cardinality == "N:1"
    assert found[KEY].measurement.child_matched_rows >= 4000
    assert found[KEY].measurement.parent_duplicate_keys == (1 if repeated else 0)


@pytest.mark.parametrize("twice", [30, 1], ids=["too many keys repeat", "a key thrice"])
def test_a_key_repeating_beyond_the_near_unique_bound_joins_nothing(twice):
    db = readings()
    extra = 3 if twice == 1 else 2
    for day in range(twice):
        for _ in range(extra - 1):
            db.execute(
                f"INSERT INTO tpch.reading VALUES ('EAST', DATE '2000-01-01' + {day * 13}, '1')"
            )
    found = joins(link.discover(linkbench.profiles(db), {}, linkbench.querier(db)))
    assert KEY not in found


def test_role_lookups_are_made_from_the_candidates_one_read_a_parent(monkeypatch):
    # The second role is looked for only beside a candidate already found, in one read of
    # each parent table: not by comparing every column with every key beside it.
    db = trips()
    asked: list[str] = []
    real = linkbench.querier(db)

    def query(sql):
        asked.append(sql)
        return real(sql)

    calls = []
    original = link.look_up_roles

    def counted(*args, **kwargs):
        before = len(asked)
        found = original(*args, **kwargs)
        calls.append(len(asked) - before)
        return found

    monkeypatch.setattr(link, "look_up_roles", counted)
    link.discover(linkbench.profiles(db), {}, query)
    assert calls == [1]
