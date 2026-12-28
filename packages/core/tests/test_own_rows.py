"""The columns of a table that name another row of it, measured without their names (core.analysis.
own_rows), asked about and told as what they are. Synthetic: a music school's bookings of its
rooms, one of which may take the place of an earlier one, in DuckDB; no model."""

import json
import random
import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import linkbench

from core.analysis import own_rows as measuring
from core.analysis.athena import QueryFailed
from core.analysis.held_names import named_things, request
from core.analysis.interpret import evidence, interpret_table
from core.analysis.keys_held import HeldKeys
from core.analysis.link_relationships import Pair, Relationship
from core.analysis.own_rows import own_rows, own_rows_sql, with_own_rows
from core.prompts import text
from core.sources.catalog import Column, Table

PEOPLE = {
    "ko": ["김하늘", "이바다", "박가람", "최나무", "정이슬", "한누리"],
    "en": ["Ana", "Ben", "Cleo", "Dov", "Eve", "Finn"],
    "ja": ["佐藤", "鈴木", "高橋", "田中", "伊藤", "渡辺"],
}


def bookings(n=1200, every=14, seed=3, **columns):
    """`n` bookings in the order they came, eight a day. One in `every` takes the place of an
    earlier one that takes no other's place: `moved` is that one, and the person and the room are
    its own. `columns`: more of them, each by what it holds of a row (a dict) and of those before
    it, `None` for none."""
    chance, rows = random.Random(seed), []
    for i in range(1, n + 1):
        row = {
            "bk_no": i, "moved": None, "person": f"P{chance.randrange(150)}",
            "room": f"R{chance.randrange(12)}", "day": f"day {1 + i // 8:04}",
            "state": "kept" if chance.random() < 0.9 else "called off",
        }  # fmt: skip
        free = [r for r in rows[-60:-2] if r["moved"] is None]
        if free and i % every == 0:
            of = chance.choice(free)
            row |= {"moved": of["bk_no"], "person": of["person"], "room": of["room"]}
        for name, value in columns.items():
            row[name] = value(row, rows, chance)
        rows.append(row)
    return rows


def lake(**tables):
    """Tables of rows in the bench's schema, a column of whole numbers a bigint, else text."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    for name, rows in tables.items():
        kinds = {
            c: "BIGINT" if all(isinstance(r[c], int | None) for r in rows) else "VARCHAR"
            for c in rows[0]
        }
        put(db, name, rows, kinds)
    return db


def put(db, name, rows, kinds):
    read = "SELECT unnest(from_json(?, ?), recursive := true)"
    db.execute(f"CREATE TABLE tpch.{name} AS {read}", [json.dumps(rows), json.dumps([kinds])])


def measured(db, relationships=(), filters=None, only=None):
    """What is told of the tables of `db`, and the queries that took."""
    asked, run = [], linkbench.querier(db)

    def query(sql):
        asked.append(sql)
        return run(sql)

    of = [p for p in linkbench.profiles(db) if only is None or p.table in only]
    return own_rows(of, filters or {}, query, relationships), asked


def told(**columns):
    """The columns told of a table of bookings that holds these besides."""
    found, _ = measured(lake(booking=bookings(**columns)))
    return [h.column for h in found.get("tpch.booking", [])]


def test_a_column_that_names_an_earlier_row_is_told_with_what_the_two_are_alike_in():
    rows = bookings()
    found, asked = measured(lake(booking=rows))
    [held] = found["tpch.booking"]
    moved = [r["moved"] for r in rows if r["moved"]]
    assert (held.column, held.table, held.key) == ("moved", "tpch.booking", "bk_no")
    assert (held.keys, held.rows, held.values) == (1200, len(moved), len(set(moved)))
    # The person and the room are the earlier one's. The day is not, and the state is of most.
    assert held.alike == ["person", "room"]
    assert (held.found, held.shown, len(asked)) == (1.0, {}, 1)
    # Of what is read of the two, neither their numbers nor what each has of its own.
    assert not any(f'"{name}" AS d' in asked[0] for name in ("bk_no", "moved"))


def test_each_such_column_of_each_table_is_told():
    twice = [r | {"moved_2": r["moved"]} for r in bookings()]
    found, asked = measured(lake(booking=twice, lesson=bookings(seed=5)))
    assert {t: [h.column for h in held] for t, held in found.items()} == {
        "tpch.booking": ["moved", "moved_2"], "tpch.lesson": ["moved"],
    }  # fmt: skip
    assert len(asked) == 3


@pytest.mark.parametrize(
    ("trap", "holds"),
    [
        # Its place among the day's, a floor, how many come: numbers there are rows of.
        ("turn", lambda r, rows, c: 1 + r["bk_no"] % 8 if c.random() < 0.8 else None),
        ("fl", lambda r, rows, c: c.randrange(1, 7) if c.random() < 0.7 else None),
        ("heads", lambda r, rows, c: c.randrange(1, 41) if c.random() < 0.9 else 0),
        # Another table's number, numbered from one as these are.
        ("ord_no", lambda r, rows, c: c.randrange(1, r["bk_no"]) if r["bk_no"] > 9 else None),
        # One that grows as these do, for all of them and for one in a hundred: the row that has
        # that number is of the same day, and so is the row before it.
        ("inv_no", lambda r, rows, c: r["bk_no"] - 1 - c.randrange(2) if r["bk_no"] > 9 else None),
        ("few_inv", lambda r, rows, c: r["bk_no"] - 1 if r["bk_no"] % 100 == 50 else None),
        # A number of several rows, of a list of its own.
        ("batch", lambda r, rows, c: 1 + r["bk_no"] // 9 if c.random() < 0.6 else None),
        # Another day's: a number no row has.
        ("card", lambda r, rows, c: 5000 + c.randrange(900) if c.random() < 0.5 else None),
    ],
)  # fmt: skip
def test_a_number_that_a_row_happens_to_have_is_not_told(trap, holds):
    assert told(**{trap: holds}) == ["moved"]


def of_the_moved(change):
    """A column that holds what `change` makes of the booking each takes the place of."""
    return lambda row, rows, chance: change(row, rows) if row["moved"] else None


def test_a_group_s_number_that_its_first_row_bears_as_well_is_not_told():
    rows = bookings()
    named = {r["moved"] for r in rows}
    for r in rows:
        r["grp"] = r["moved"] or (r["bk_no"] if r["bk_no"] in named else None)
    found, _ = measured(lake(booking=rows))
    assert [h.column for h in found["tpch.booking"]] == ["moved"]


def test_rows_that_name_one_another_or_a_later_one_are_not_told():
    rows = bookings()
    by = {r["bk_no"]: r for r in rows}
    for r in rows:
        r["other"] = r["later"] = None
    for r in rows:
        if r["moved"]:
            r["other"], by[r["moved"]]["other"] = r["moved"], r["bk_no"]
            by[r["moved"]]["later"] = r["bk_no"]
    found, _ = measured(lake(booking=rows))
    assert [h.column for h in found["tpch.booking"]] == ["moved"]


@pytest.mark.parametrize("wrong", ["none has it", "its own", "a later one"])
def test_one_value_that_names_no_earlier_row_and_the_column_is_not_told(wrong):
    rows = bookings()
    last = [r for r in rows if r["moved"]][-1]
    last["moved"] = {"none has it": 9999, "its own": last["bk_no"], "a later one": 1200}[wrong]
    assert last["bk_no"] < 1200
    assert measured(lake(booking=rows))[0] == {}


def test_the_two_must_be_alike_in_something_other_rows_are_not():
    apart = of_the_moved(lambda row, rows: row["moved"] - 1 if row["moved"] > 1 else None)
    assert told(near=apart) == ["moved"]
    # In what most rows hold alike, two of any are.
    rows = bookings()
    for r in rows:
        r |= {"person": f"Q{r['bk_no']}", "room": "R1" if r["bk_no"] % 10 else "R2"}
    assert measured(lake(booking=rows))[0] == {}


def alone(rows, **columns):
    """What is told where the two are alike in none of what a booking has: `columns` are all that
    may say it, each by what it holds of a row."""
    for r in rows:
        r |= {"person": f"Q{r['bk_no']}", "room": "R1", "day": f"day {r['bk_no']}"}
        r |= {name: value(r) for name, value in columns.items()}
    return [h.column for h in measured(lake(booking=rows))[0].get("tpch.booking", [])]


def naming(back, every=14, n=1200):
    """Bookings each of which, one in `every`, takes the place of the one `back` before it."""
    rows = bookings(n)
    for r in rows:
        r["moved"] = r["bk_no"] - back if r["bk_no"] % every == 0 else None
    return rows


def test_what_the_row_before_is_alike_in_as_often_as_not_says_nothing():
    """Three rows a bill, its last naming the second of them, or one in five times the first: the
    row before the one it names is of the same bill too, more often than not."""
    rows = naming(1, every=3)
    for r in rows[2::15]:
        r["moved"] -= 1
    assert alone(rows, bill=lambda r: f"B{(r['bk_no'] - 1) // 3}") == []
    # Where it is of another bill, that is what the two rows are alike in.
    assert alone(naming(2, every=3), bill=lambda r: f"B{(r['bk_no'] - 1) // 3}") == ["moved"]


def test_a_column_the_row_before_never_has_a_value_of_says_nothing():
    """Nothing tells whether it is as any row near the two would have it."""
    of = {n - 5 * at for n in range(14, 1201, 14) for at in (0, 1)}
    pair = lambda r: f"T{r['bk_no'] - 5 * (r['bk_no'] % 14 == 0)}"  # noqa: E731
    assert alone(naming(5), tag=lambda r: pair(r) if r["bk_no"] in of else None) == []
    assert alone(naming(5), tag=lambda r: pair(r)) == ["moved"]


def test_a_column_few_of_the_pairs_have_a_value_of_says_nothing():
    def tag(share):
        return lambda r: (
            None if r["moved"] and r["bk_no"] % 100 > share else f"T{r['moved'] or r['bk_no']}"
        )

    assert (alone(naming(5), tag=tag(40)), alone(naming(5), tag=tag(60))) == ([], ["moved"])


def test_as_few_pairs_as_would_be_alike_by_chance_say_nothing():
    """Six pairs, all on one side of the river, as two of five are."""
    side = lambda r: "NSEWM"[r["bk_no"] % 5]  # noqa: E731
    assert alone(naming(5, every=200), side=side) == []
    assert alone(naming(5, every=20), side=side) == ["moved"]


def test_columns_that_tell_every_row_apart_leave_room_for_those_that_tell():
    apart = {f"u{n}": lambda row, rows, c, n=n: f"{n}-{row['bk_no']}" for n in range(8)}
    assert told(**apart) == ["moved"]


def test_too_few_rows_named_say_nothing():
    found, asked = measured(lake(booking=bookings(every=300)))
    assert (found, asked) == ({}, [])
    # Many that name the same few: asked of where the values are not known to be few.
    rows = bookings()
    for r in rows:
        r["moved"] = r["moved"] and 1 + r["moved"] % 4
    assert measured(lake(booking=rows))[0] == {}
    # Four, and a zero for none: five different values.
    rows = bookings()
    for r in rows:
        of = rows[r["bk_no"] % 4 * 5]
        r["moved"] = of["bk_no"] if r["bk_no"] > 40 and r["bk_no"] % 9 == 0 else 0
        r |= {"person": of["person"]} if r["moved"] else {}
    found, asked = measured(lake(booking=rows))
    assert (found, len(asked)) == ({}, 1)


def test_a_column_whose_values_could_be_no_keys_is_not_asked_of():
    past = lambda r, rows, c: 5000 + c.randrange(900) if c.random() < 0.5 else None  # noqa: E731
    _, asked = measured(lake(booking=bookings(card=past)))
    assert len(asked) == 1
    written = [
        r | {"bk_no": f"B-{r['bk_no']:05}", "moved": r["moved"] and f"B-{r['moved']:05}"}
        | {"card": r["card"] and f"{r['card']}/2"}
        for r in bookings(card=past)
    ]  # fmt: skip
    _, asked = measured(lake(booking=written))
    assert len(asked) == 1


def test_where_every_key_is_known_one_value_that_is_none_is_enough():
    """And where a sample was read, a key it does not show may be one."""
    rows = bookings(n=240, every=6)
    named = sorted({r["moved"] for r in rows if r["moved"]})
    wrong = [r | {"moved": 239.5 if r["moved"] == named[3] else r["moved"]} for r in rows]
    wrong = [r | {"moved": 9999 if r["moved"] == 239.5 else r["moved"]} for r in wrong]
    assert measured(lake(booking=wrong)) == ({}, [])
    db = lake(booking=rows)
    [sample] = linkbench.profiles(lake(b=[r for r in rows if r["bk_no"] not in named[::3]]))
    sample = sample.model_copy(update={"table": "booking", "sample_percent": 90.0})
    [held] = own_rows([sample], {}, linkbench.querier(db))["tpch.booking"]
    assert (held.column, held.values) == ("moved", len(named))


def test_a_table_s_own_number_and_a_calendar_s_days_are_not_asked_of():
    """A key counted from zero, that a column of numbers may say none by; and the days another day
    is held as, which name no record."""
    rows = [r | {"bk_no": r["bk_no"] - 1, "moved": r["moved"] and r["moved"] - 1}
            for r in bookings(n=240, every=9)]  # fmt: skip
    found, asked = measured(lake(booking=rows))
    assert ([h.column for h in found["tpch.booking"]], len(asked)) == (["moved"], 1)
    days = [int(f"2025{m:02}{d:02}") for m in range(1, 13) for d in range(1, 29)]
    of = {i: days[i - 9] for i in range(20, len(days), 11)}
    calendar = [
        {"day": d, "held_as": of.get(i), "season": f"S{(i - 9 * (i in of)) % 40}"}
        for i, d in enumerate(days)
    ]
    assert measured(lake(calendar=calendar)) == ({}, [])


def test_a_column_every_row_has_a_value_of_is_not_asked_of():
    rows = bookings()
    for r in rows:
        r["moved"] = r["moved"] or max(1, r["bk_no"] - 1)
    assert measured(lake(booking=rows)) == ({}, [])


@pytest.mark.parametrize("n", [240, 1200])
@pytest.mark.parametrize("none", [0, None])
def test_the_number_a_column_says_none_by_is_no_row(none, n):
    rows = [r | {"moved": r["moved"] or none} for r in bookings(n)]
    [held] = measured(lake(booking=rows))[0]["tpch.booking"]
    assert held.rows == sum(bool(r["moved"]) for r in rows)


KEYS = {
    "ko": lambda n: f"예약-{n:05}",
    "en": lambda n: f"B-{n:05}",
    "ja": lambda n: f"予約-{n:05}",
    "unpadded": lambda n: f"M{n}",
}


@pytest.mark.parametrize("none", [None, "-"])
@pytest.mark.parametrize("written", KEYS)
def test_a_key_written_as_text_is_named_in_any_script(written, none):
    key, people = KEYS[written], PEOPLE.get(written, PEOPLE["en"])
    rows = [
        r
        | {
            "bk_no": key(r["bk_no"]),
            "moved": key(r["moved"]) if r["moved"] else none,
            "person": people[int(r["person"][1:]) % 6] + r["person"][1:],
        }
        for r in bookings()
    ]
    [held] = measured(lake(booking=rows))[0]["tpch.booking"]
    assert (held.column, held.key, held.alike) == ("moved", "bk_no", ["person", "room"])
    assert held.rows == sum(r["moved"] not in (None, "-") for r in rows)


def test_keys_written_without_zeros_are_in_the_order_of_their_numbers():
    """Each of M11 to M99 beside the one before it, of the same day as the one before that is:
    M49 comes after M48, and not after M489."""
    rows = bookings(n=999)
    for r in rows:
        n = r["bk_no"]
        r |= {"moved": f"M{n - 1}" if 10 < n < 100 and n % 8 else None, "bk_no": f"M{n}"}
    assert measured(lake(booking=rows))[0] == {}


def test_a_large_table_is_asked_of_by_what_its_sample_shows():
    """The sample shows some of the keys: neither the first nor the last, nor those named."""
    found, asked = measured(lake(booking=bookings(n=9000, every=20)))
    [held] = found["tpch.booking"]
    assert (held.column, held.keys, len(asked)) == ("moved", 9000, 1)


def test_a_table_of_no_key_or_an_unread_one_is_not_asked_of():
    twice = bookings()
    twice[7]["bk_no"] = twice[6]["bk_no"]
    assert measured(lake(booking=twice)) == ({}, [])
    of = [p.model_copy(update={"status": "failed"}) for p in linkbench.profiles(lake(b=bookings()))]
    assert own_rows(of, {}, pytest.fail) == {}


def test_a_key_said_twice_past_the_sample_is_no_key():
    """A row more to join by it than there are."""
    rows = bookings()
    naming = [r["moved"] for r in rows if r["moved"]]
    named = next(n for n in naming if naming.count(n) == 1)
    db = lake(booking=rows)
    of = linkbench.profiles(db)
    db.execute(f"INSERT INTO tpch.booking SELECT * FROM tpch.booking WHERE bk_no = {named}")
    assert own_rows(of, {}, linkbench.querier(db)) == {}
    # Nor where a row that names none makes up for the one too many.
    last = max(r["bk_no"] for r in rows if r["moved"] not in (None, named))
    db.execute(f"UPDATE tpch.booking SET moved = 9999 WHERE bk_no = {last}")
    assert own_rows(of, {}, linkbench.querier(db)) == {}


def test_each_partition_is_read_alone():
    """The rows of another day name others there: what is read is what the profile was of."""
    rows = [r | {"ymd": "20260301"} for r in bookings()]
    rows += [r | {"ymd": "20260302", "bk_no": 5000 + r["bk_no"]} for r in bookings(seed=4)]
    db = lake(booking=rows)
    [profile] = linkbench.profiles(lake(booking=rows[:1200]))
    where = {"tpch.booking": " WHERE \"ymd\" = '20260301'"}
    [held] = own_rows([profile], where, linkbench.querier(db))["tpch.booking"]
    assert (held.column, held.rows) == ("moved", sum(bool(r["moved"]) for r in rows[:1200]))


def test_a_join_of_the_table_with_itself_is_not_told_again():
    said = Relationship(
        child_table="tpch.booking", parent_table="tpch.booking", evidence=[], status="join",
        pairs=[Pair(child="moved", parent="bk_no")],
    )  # fmt: skip
    db = lake(booking=bookings())
    assert measured(db, [said]) == ({}, [])
    for other in (
        said.model_copy(update={"status": "shared_domain"}),
        said.model_copy(update={"child_table": "tpch.lesson", "parent_table": "tpch.lesson"}),
        said.model_copy(update={"parent_table": "tpch.lesson"}),
        said.model_copy(update={"pairs": [*said.pairs, Pair(child="room", parent="room")]}),
    ):
        assert [h.column for h in measured(db, [other])[0]["tpch.booking"]] == ["moved"]


def test_a_query_that_fails_leaves_its_column_untold_and_the_others_told():
    db = lake(booking=bookings(), lesson=[r | {"ls_no": r["bk_no"]} for r in bookings(seed=5)])
    run = linkbench.querier(db)

    def query(sql):
        if '"booking"' in sql:
            raise QueryFailed("the engine is away")
        return run(sql)

    assert own_rows(linkbench.profiles(db), {}, query).keys() == {"tpch.lesson"}


def test_what_is_no_failed_query_is_not_taken_for_one():
    """A round that has too little time left for another read stops here."""

    class OutOfTime(Exception):
        pass

    def query(sql):
        raise OutOfTime

    with pytest.raises(OutOfTime):
        own_rows(linkbench.profiles(lake(booking=bookings())), {}, query)


def test_no_more_is_read_than_a_table_may_be(monkeypatch):
    db = lake(booking=bookings())
    [profile] = linkbench.profiles(db)
    size = measuring.MOST_BYTES
    asked = linkbench.querier(db)
    for bytes_, told_ in ((size // 2, True), (size // 2 + 1, False)):
        whole = profile.model_copy(update={"partition_bytes": bytes_})
        assert bool(own_rows([whole], {}, asked)) is told_
        # Of a columnar one, the columns read alone.
        apart = {"bk_no": bytes_, "moved": 0, "person": 0, "room": 0, "state": size}
        for one in ("bk_no", "moved", "person"):
            of = apart | {"bk_no": 0, one: bytes_}
            by_column = whole.model_copy(update={"partition_bytes": 9 * size, "column_bytes": of})
            assert bool(own_rows([by_column], {}, asked)) is told_
    monkeypatch.setattr(measuring, "COLUMNS_A_TABLE", 1)
    again = [r | {"moved_2": r["moved"]} for r in bookings()]
    assert [h.column for h in measured(lake(b=again))[0]["tpch.b"]] == ["moved"]


def test_the_most_telling_of_what_the_two_are_alike_in_are_shown(monkeypatch):
    rows = bookings()
    by = {r["bk_no"]: r for r in rows}
    for r in rows:
        of = by.get(r["moved"], r)
        r |= {f"c{n}": f"{hash((of['bk_no'], n)) % (3 + n)}" for n in range(6)}
    [held] = measured(lake(booking=rows))[0]["tpch.booking"]
    assert held.alike == ["person", "room", "c5", "c4"]
    monkeypatch.setattr(measuring, "COMPARED", 2)  # the day, which is not, and the person
    [held] = measured(lake(booking=rows))[0]["tpch.booking"]
    assert held.alike == ["person"]


HELD = HeldKeys(
    column="moved", table="d.booking", key="bk_no", found=1.0, keys=1200, values=80, rows=85,
    alike=["person", "room"],
)  # fmt: skip
ROOM = HeldKeys(
    column="room", table="d.room", key="rm_cd", found=0.97, keys=6, values=5,
    shown={"rm_cd": ["R1", "R2"]},
)  # fmt: skip
BOOKING = Table(
    database="d", name="booking",
    columns=[Column(name=n, type="string") for n in ("bk_no", "moved", "person", "room")],
)  # fmt: skip
ITSELF = {
    "key": "bk_no", "rows_of_the_table": 1200, "rows_with_a_value": 85, "rows_named": 80,
    "alike": ["person", "room"],
}  # fmt: skip


def profile_of(table):
    return linkbench.profiles(lake(b=bookings(n=40)))[0].model_copy(
        update={"database": table.database, "table": table.name}
    )


def given(asked):
    return json.loads(asked["messages"][0]["content"][0]["text"])


def test_a_column_s_own_rows_are_asked_about_with_what_was_measured_of_them():
    asked = request(BOOKING, profile_of(BOOKING), [ROOM, HELD], "m")
    room, moved = given(asked)["asked"]
    assert moved["tables"] == [{"id": "T0", "table": "booking", "itself": ITSELF}]
    assert (moved["column"]["name"], moved["different_values"]) == ("moved", 80)
    # How to weigh it stands after what is said of every column, before the data's own rule.
    [every, own, _] = asked["system"]
    assert every == {"text": text("analysis/held-names/system")}
    assert own == {"text": text("analysis/held-names/own-rows")}
    # Where no column names its own table's rows, what is asked is what was asked before.
    alone = request(BOOKING, profile_of(BOOKING), [ROOM], "m")
    assert given(alone)["asked"] == [room]
    assert alone["system"] == [every, asked["system"][2]]
    assert list(room["tables"][0]) == [
        "id", "table", "key", "keys_there_are", "rows_found", "shown",
    ]  # fmt: skip


def test_a_column_measured_to_name_its_own_rows_is_asked_about_those_alone():
    """The other tables whose keys it holds are numbered as they are."""
    moved = ROOM.model_copy(update={"column": "moved", "table": "d.lesson"})
    asked = with_own_rows({"d.booking": [ROOM, moved], "d.lesson": [ROOM]}, {"d.booking": [HELD]})
    assert asked == {"d.booking": [ROOM, HELD], "d.lesson": [ROOM]}
    assert with_own_rows({}, {"d.booking": [HELD]}) == {"d.booking": [HELD]}


def test_the_interpreter_is_told_of_its_own_rows_apart_from_another_table_s_keys():
    profile = profile_of(BOOKING)
    both = evidence(BOOKING, profile, [], {}, [ROOM, HELD])
    assert both["own_rows"] == {
        "how_to_read": text("analysis/interpret/own-rows"),
        "columns": [{"column": "moved"} | ITSELF],
    }
    assert both["keys_held"]["columns"] == [ROOM.model_dump()]
    # Another table's keys are written as they were, in what is kept of the stage too.
    assert list(ROOM.model_dump()) == [
        "column", "table", "key", "found", "keys", "values", "shown",
    ]  # fmt: skip
    # Each alone, and neither: what the interpreter reads is what it read before.
    none = evidence(BOOKING, profile, [], {})
    assert evidence(BOOKING, profile, [], {}, [HELD]) == none | {"own_rows": both["own_rows"]}
    assert evidence(BOOKING, profile, [], {}, [ROOM]) == none | {"keys_held": both["keys_held"]}


class Model:
    """Says each time whether the name is an earlier booking's, then interprets the table."""

    def __init__(self, *says):
        self.says, self.asked = list(says), []

    def converse(self, **asked):
        self.asked.append(asked)
        name = asked["toolConfig"]["tools"][0]["toolSpec"]["name"]
        if name == "record_names":
            of = self.says.pop(0)
            made = {"names": [{"id": "C0", "name_is": "moved", "lists": "one", "table": of}]}
        else:
            made = {
                "label": "Bookings", "description": "", "role": "event", "grain": "a booking",
                "grain_columns": ["bk_no"], "concepts": [], "columns": [], "metrics": [],
            }  # fmt: skip
        return {
            "output": {"message": {"content": [{"toolUse": {"name": name, "input": made}}]}},
            "stopReason": "tool_use", "usage": {"inputTokens": 10, "outputTokens": 2},
        }  # fmt: skip


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
@pytest.mark.parametrize(
    ("says", "named"), [(["T0", "T0"], True), (["T0", ""], False), ([""], False)]
)
def test_only_a_name_read_twice_as_an_earlier_row_s_is_told(says, named, language):
    model, profile = Model(*says), profile_of(BOOKING)
    made = interpret_table(BOOKING, profile, [], {}, model, "m", language=language, held=[HELD])
    assert (made.status, model.says) == ("interpreted", [])
    alone = Model()
    interpret_table(BOOKING, profile, [], {}, alone, "m", language=language)
    if named:
        assert given(model.asked[-1])["own_rows"]["columns"] == [{"column": "moved"} | ITSELF]
        assert model.asked[-1]["system"] == alone.asked[-1]["system"]
    else:
        assert model.asked[-1] == alone.asked[-1]


def test_what_is_measured_is_what_is_asked_about():
    """From the rows to the question, with nothing of the test's own between."""
    db = lake(booking=bookings())
    [profile] = linkbench.profiles(db)
    held = own_rows([profile], {}, linkbench.querier(db))["tpch.booking"]
    table = Table(
        database="tpch", name="booking",
        columns=[Column(name=c.name, type=c.type) for c in profile.columns],
    )  # fmt: skip
    model = Model("T0", "T0")
    assert named_things(table, profile, held, model, "m").held == held
    [one] = given(model.asked[0])["asked"]
    assert one["tables"][0]["itself"]["alike"] == ["person", "room"]


def test_the_table_is_read_twice_and_each_column_named_as_it_is_written():
    """One statement, each name of the source's quoted, however it is written."""
    rows = [{'b"k': r["bk_no"], "moved to": r["moved"], "who": r["person"]} for r in bookings()]
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    put(db, "b", rows, {'b"k': "BIGINT", "moved to": "BIGINT", "who": "VARCHAR"})
    [profile] = linkbench.profiles(lake(b=bookings()))
    names = {"bk_no": 'b"k', "moved": "moved to", "person": "who"}
    columns = [
        c.model_copy(update={"name": names[c.name]}) for c in profile.columns if c.name in names
    ]
    profile = profile.model_copy(update={"columns": columns})
    asked = []
    run = linkbench.querier(db)
    [held] = own_rows([profile], {}, lambda sql: asked.append(sql) or run(sql))["tpch.b"]
    assert (held.column, held.key, held.alike) == ("moved to", 'b"k', ["who"])
    assert asked[0].count('FROM "tpch"."b"') == 2 and "SELECT *" in asked[0]
    [one] = measuring._to_ask(profile, set())
    assert own_rows_sql(profile, one, "") == asked[0]
