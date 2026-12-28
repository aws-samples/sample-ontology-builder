"""A key few of a JSON column's rows hold is one of its fields: a value holding it is read, when
none of the few chosen by hash does."""

import hashlib
import json
import re

import duckdb
import pytest

from core.analysis.json_text import (
    JSON_COLUMNS_PER_QUERY,
    JSON_RARE_VALUES,
    JSON_VALUES_PER_COLUMN,
    MAX_FIELDS,
    MAX_JSON_LENGTH,
    json_fields,
    sampled,
)
from core.analysis.profile import SAMPLE_ROWS, json_sample_sql
from core.sources.catalog import Column, Table

from test_own_k_and_v import _read  # isort: skip

ORDER = Table(
    database="d", name="orders", columns=[Column(name=n, type="string") for n in ("extras", "note")]
)


def _sampled(extras: list[str | None], note: str | None = "left at the door"):
    """What the sample's query answers of a table of these rows."""
    con = duckdb.connect()
    con.execute("CREATE SCHEMA d; CREATE TABLE d.orders (extras TEXT, note TEXT)")
    con.executemany("INSERT INTO d.orders VALUES (?, ?)", [(e, note) for e in extras])
    found = _read(con, json_sample_sql(ORDER, "", ["extras", "note"], 100.0))
    con.close()
    return found.rows


def _names(extras: list[str | None]) -> dict[str, int]:
    """The fields of the column, with how many of the values read whole hold each."""
    found = sampled(_sampled(extras))
    return {f.name: f.seen for f in json_fields(*found["extras"])} if found else {}


def _orders(rare: dict[str, int], rows: int = 400) -> list[str | None]:
    """Orders of a wrapping fee each, the first few of them with each `rare` key besides."""
    return [
        json.dumps({"wrap": i, **{key: i for key, held in rare.items() if i < held}})
        for i in range(rows)
    ]


def test_a_key_few_rows_hold_is_a_field():
    # 3 of 400 rows: 40 of them hold it about once in 4 tables.
    for key in ("piano", "attic", "crane", "ferry", "night"):
        assert _names(_orders({key: 3})).keys() == {"wrap", key}
    # Wherever in the object it is held, and whatever its name is written with.
    rare = 'the "big": one'
    nested = [{"wrap": {"fee": i} | ({rare: 2} if i == 7 else {})} for i in range(300)]
    found = _names([json.dumps(order) for order in nested])
    assert found.keys() == {"wrap.fee", f"wrap[{json.dumps(rare)}]"}
    # A number too, and in as many rows as the columns' own sample reads.
    assert _names([*_orders({}, SAMPLE_ROWS - 1), json.dumps({"7": 1})]).keys() == {"wrap", "7"}


def test_one_value_is_read_for_the_keys_it_holds():
    orders = _orders({"piano": 1, "attic": 1, "crane": 1})
    by_hash = sorted(orders, key=lambda order: hashlib.md5(order.encode()).hexdigest())
    chosen, others = by_hash[:JSON_VALUES_PER_COLUMN], by_hash[JSON_VALUES_PER_COLUMN:]
    assert orders[0] in others
    rows = _sampled(orders)
    assert [row[3] for row in rows] == [*chosen, orders[0]]  # those chosen by hash first
    assert {tuple(row[:3]) for row in rows} == {("extras", "400", "400")}


def test_two_keys_first_held_by_one_value_are_both_read():
    pairs = [
        order
        for n in range(8)
        for order in ({f"in {n}": 1, f"out {n}": 2}, {f"in {n}": 3}, {f"out {n}": 4})
    ]
    found = _names([*_orders({}, 2000), *map(json.dumps, pairs)])
    assert found.keys() == {"wrap", *(f"{way} {n}" for n in range(8) for way in ("in", "out"))}


def test_those_most_rows_hold_are_read_when_there_are_more_than_are_read():
    # 60 keys, the first held by one row and the last by 60, each by rows of its own.
    rare = [json.dumps({"wrap": 0, f"extra {n:02}": n}) for n in range(60) for _ in range(n + 1)]
    plain = [json.dumps({"wrap": n}) for n in range(2000)]
    # One row that names a key 99 times holds it once.
    plain.append(json.dumps({"wraps": [{"again": 1}] * 99}))
    found = _names([*plain, *rare])
    named = {int(name.split()[1]) for name in found if name.startswith("extra")}
    by_hash = _sampled([*plain, *rare])[:JSON_VALUES_PER_COLUMN]
    shown = {int(n) for row in by_hash for n in re.findall(r"extra (\d\d)", row[3])}
    missed = [n for n in range(59, -1, -1) if n not in shown]
    assert named == shown | set(missed[:JSON_RARE_VALUES])
    assert not any("again" in row[3] for row in _sampled([*plain, *rare]))


def test_an_object_that_names_its_keys_by_its_data_is_read_as_before():
    # Each row's key is a customer's: none of them is an attribute of the rows.
    keyed = [json.dumps({f"customer {n}": 1}) for n in range(MAX_FIELDS + 1)]
    assert len(_sampled(keyed)) == JSON_VALUES_PER_COLUMN
    assert len(_sampled(keyed[:-1])) == JSON_VALUES_PER_COLUMN + JSON_RARE_VALUES


def test_a_text_held_as_a_value_names_no_key():
    # A JSON text and a sentence with a colon after a quoted word, each in one row.
    said = [json.dumps({"wrap": i}) for i in range(300)]
    held = json.dumps({"wrap": 1, "memo": json.dumps({"inner": "x"}) + ' "so": they said'})
    assert held in [row[3] for row in _sampled([*said, held])]
    assert _names([*said, held]).keys() == {"wrap", "memo"}
    worded = [json.dumps({"wrap": text}) for text in ('"by hand": yes', "none")]
    assert len(_sampled([*said, *worded])) == JSON_VALUES_PER_COLUMN


def test_only_objects_that_can_be_read_whole_are():
    long = json.dumps({"wrap": 1, "piano": "x" * MAX_JSON_LENGTH})
    broken = '{"wrap": 1, "attic": '
    rows = _sampled([*_orders({}), long, broken, None, "", " "])
    assert rows[0][1:3] == ["403", "402"]  # a text of a space is a value, and opens none
    assert not any("piano" in row[3] for row in rows)
    # A value that is no JSON gives no field, and does not make the column one of no objects.
    assert _names([*_orders({}), broken]).keys() == {"wrap"}
    many = [f'{{"wrap": 1, "attic {n}": ' for n in range(JSON_RARE_VALUES)]
    chosen = _orders({}, JSON_VALUES_PER_COLUMN)
    assert [f.name for f in json_fields(400, 400, [*chosen, *many])] == ["wrap"]
    assert json_fields(400, 400, [*chosen[:31], *many[:9]]) == []
    # As many are read whatever share of them is too long to be.
    assert len(_sampled([*_orders({}), *[long] * 400])) == JSON_VALUES_PER_COLUMN
    assert len(_sampled([*_orders({}, 80), *["a note"] * 20])) == JSON_VALUES_PER_COLUMN
    assert _sampled([*_orders({}, 79), *["a note"] * 21]) == []


def test_a_query_reads_the_sample_once_and_answers_within_its_rows():
    sql = json_sample_sql(ORDER, "", ["extras", "note"], 12.5)
    assert sql.count('"d"."orders"') == 1 and "TABLESAMPLE BERNOULLI (12.5)" in sql
    for name in ("s", "u", "r", "h", "w"):
        assert len(re.findall(rf"FROM {name}\b", sql)) == 1
    assert JSON_COLUMNS_PER_QUERY * (JSON_VALUES_PER_COLUMN + JSON_RARE_VALUES) <= 5000


@pytest.mark.parametrize("rows", [2, 39, 40, 41])
def test_a_table_of_few_rows_is_read_so_too(rows):
    values = _orders({"piano": 1}, rows)
    assert _names(values).keys() == {"wrap", "piano"}
    assert len(_sampled(values)) in (min(rows, JSON_VALUES_PER_COLUMN), rows)
