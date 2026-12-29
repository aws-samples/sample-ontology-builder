"""Which columns of an answer are what the question asks for (asked_outputs.asked_at), by the record
its writer made of them before the query, kept with the answer: the others are beside them to read
them by. Nothing the answer shows is moved, renamed or left out for it."""

import json

import pytest
from test_asked_outputs import _through, out
from test_display_outputs import authored, get

from core.query.answer import Answer
from core.query.asked_outputs import AskedOutput, asked_at, unshown

COLUMNS = ["Station", "Batch", "Measured", "Share"]


@pytest.mark.parametrize(
    ("asked", "at"),
    [
        (["Measured", "Station"], [2, 0]),  # in the order asked
        (["Station"], [0]),
        (["measured", " Station "], [2, 0]),  # as SQL reads a name
        (["Measured", "Measured", "Batch"], [2, 1]),  # two asked, one column shows both
        (COLUMNS, []),  # every one as it stands: nothing to tell
        (COLUMNS[::-1], [3, 2, 1, 0]),
        ([], []),  # not recorded
        (["Measured", "Weight"], []),  # one of them is no column here: not known
        (["Measured", ""], []),
    ],
)
def test_the_columns_that_show_what_was_asked_in_the_order_it_was_asked(asked, at):
    assert asked_at([AskedOutput(asked=a, column=a) for a in asked], COLUMNS) == at


def test_one_left_out_and_said_so_leaves_the_rest_known():
    needs = AskedOutput(asked="the score", column="", needs="how it is computed")
    assert asked_at([out("the share", "Share"), needs], COLUMNS) == [3]
    twice = ["Station", "station", "Measured"]
    assert asked_at([out("the station", "Station"), out("it", "Measured")], twice) == []


@pytest.mark.parametrize(
    ("columns", "asked", "at"),
    [
        ([" a ", "A"], " a ", [0]),  # two names, each as it is written
        ([" a ", "A"], "A", [1]),
        ([" a ", "A"], "a", []),  # either of them
        ([" a ", "b"], "A", [0]),
        (["a", "A", "b"], "a", []),  # one name to SQL, whichever is written
        ([" ", "b"], " ", []),
    ],
)
def test_two_columns_told_apart_by_a_space_are_two(columns, asked, at):
    """SELECT 10 AS " a ", 99 AS "A": the first was asked and the second pointed at."""
    assert asked_at([out("the amount", asked)], columns) == at


def test_the_form_of_a_column_is_read_of_that_column():
    joined = {" a ": ", ", "a": None}
    for column, why in ((" a ", []), ("A", ["form"])):
        asked = [out("the names", column, "joined", separator=",")]
        missed = unshown(asked, [" a ", "A"], ("varchar", "varchar"), [["x, y", "x"]], joined)
        assert [u.why for u in missed] == why
    [other] = unshown([out("the names", " a ", "joined", separator=";")], [" a "], (), (), joined)
    assert (other.why, other.by) == ("separator", ", ")


def _asking(*columns):
    measures = authored()["measures"][:1]
    return authored(
        measures=measures, sort=None, outputs=[{"asked": c, "column": c} for c in columns]
    )


def test_a_spec_s_answer_says_which_of_its_columns_were_asked_and_shows_every_one():
    found, _, _ = get(_asking("Measured", "Station"), "How much was measured at each station?")
    assert found.status == "answered" and found.columns == ["Station", "Batch", "Measured"]
    assert found.asked_columns == [2, 0]
    kept = json.loads(found.model_dump_json())
    assert kept["asked_columns"] == [2, 0]
    assert Answer.model_validate(kept).asked_columns == [2, 0]
    # Nothing recorded: as an answer before this was kept, the field is not written.
    plain, _, _ = get(_asking(), "How much was measured at each station?")
    assert plain.columns == found.columns and plain.rows == found.rows and plain.sql == found.sql
    assert "asked_columns" not in json.loads(plain.model_dump_json())


def test_a_later_path_s_answer_says_so_by_its_own_record():
    given = _through([out("rentals", "rentals"), out("genre", "genre_id")])
    # A key's name, looked up after its SQL ran, is beside the genre it names.
    assert given.columns == ["genre_id", "장르 이름", "rentals"]
    assert given.asked_columns == [2, 0]


def test_positions_are_of_the_columns_they_were_told_of_alone():
    found, _, _ = get(_asking("Measured"), "How much was measured?")
    assert found.asked_columns == [2]
    assert found.model_copy(update={"message": "Measured."}).asked_columns == [2]
    assert found.model_copy(update={"columns": ["Measured"]}).asked_columns == []
    stored = found.model_dump(mode="json") | {"asked_columns": [2, 7]}
    assert Answer.model_validate(stored).asked_columns == []
