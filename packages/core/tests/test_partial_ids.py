"""An identifier the person cut short ("…") read as the values it begins
(query/partial_ids.py): said; several values matched in the rows read, asked back."""

import pytest

from core.query.partial_ids import cut_ids, prefix_reading, prefixes_read

QUESTION = "시리얼 해시가 Qx7pLm…인 기기의 상태는?"


def test_a_cut_identifier_is_what_was_written_before_the_ellipsis():
    assert cut_ids(QUESTION) == ["Qx7pLm"]
    assert cut_ids("hash Qx7pLm... and Zz99aa…") == ["Qx7pLm", "Zz99aa"]
    assert cut_ids("잠시만요… 단말 수") == []  # no identifier's characters before it


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT v FROM t WHERE v LIKE 'Qx7pLm%'",
        "SELECT v FROM t WHERE LOWER(v) LIKE LOWER('Qx7pLm%')",
        "SELECT v FROM t WHERE SUBSTR(v, 1, LENGTH('Qx7pLm')) = 'Qx7pLm'",
        "SELECT v FROM t WHERE starts_with(v, 'Qx7pLm')",
    ],
)
def test_each_way_a_path_reads_a_prefix_is_found(sql):
    assert prefixes_read(sql, ["Qx7pLm"]) == ["Qx7pLm"]


def test_an_exact_or_contained_reading_is_no_prefix():
    assert prefixes_read("SELECT v FROM t WHERE v = 'Qx7pLm'", ["Qx7pLm"]) == []
    assert prefixes_read("SELECT v FROM t WHERE v LIKE '%Qx7pLm%'", ["Qx7pLm"]) == []


def test_one_value_matched_is_said_several_are_asked_back():
    sql = "SELECT v, state FROM t WHERE v LIKE 'Qx7pLm%'"
    notes, asked = prefix_reading(QUESTION, sql, [["Qx7pLmAAAA", "ok"], ["Qx7pLmAAAA", "x"]])
    assert asked is None and [n.code for n in notes] == ["answer.prefix_read_one"]
    assert "Qx7pLmAAAA" in notes[0].text
    notes, asked = prefix_reading(QUESTION, sql, [])
    assert asked is None and [n.code for n in notes] == ["answer.prefix_read"]
    notes, asked = prefix_reading(QUESTION, sql, [["Qx7pLmAAAA", "ok"], ["Qx7pLmBBBB", "ok"]])
    assert notes == [] and asked is not None and asked.term == "Qx7pLm…"
    assert [o.label for o in asked.options] == ["Qx7pLmAAAA", "Qx7pLmBBBB"]
    # Picked before in the conversation: said, not asked again.
    notes, asked = prefix_reading(
        QUESTION, sql, [["Qx7pLmAAAA"], ["Qx7pLmBBBB"]], frozenset({"Qx7pLm…"})
    )
    assert asked is None and [n.code for n in notes] == ["answer.prefix_read"]
    # The question writes it whole: nothing said.
    assert prefix_reading("Qx7pLmAAAA 기기의 상태", sql, [["Qx7pLmAAAA"]]) == ([], None)
