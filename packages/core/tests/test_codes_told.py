"""core/knowledge/codes_told.py: the codes a reading tells its rows apart by, and the definitions
that say what they are."""

from typing import Any

import pytest

from core.knowledge.codes_told import places_read, places_told
from core.knowledge.document_definitions import DocumentDefinition

KIND = {"table": "dw.lines", "column": "kind"}
PAID = {**KIND, "op": "=", "value": "P"}
LINES = ("dw.lines",)


def definition(**read: Any) -> DocumentDefinition:
    return DocumentDefinition(
        document_id="d", document_name="D", word="Line", meaning="-", kind="definition", **read
    )


@pytest.mark.parametrize(
    ("part", "places"),
    [
        (PAID, {LINES, ("dw.lines", "kind", "P")}),
        (
            {**KIND, "op": "not in", "value": ["P", "R"]},
            {LINES, ("dw.lines", "kind", "P"), ("dw.lines", "kind", "R")},
        ),
        # A number a structure writes as one, and what holds no value.
        ({**KIND, "op": "=", "value": 3}, {LINES, ("dw.lines", "kind", "3")}),
        ({**KIND, "op": "is null", "value": ""}, {LINES}),
        ({"table": "dw.lines", "aggregation": "count", "column": None}, {LINES}),
        # As deep as a calculation holds them, the table of what holds a part where it names none.
        (
            {
                "table": "dw.lines",
                "measures": [
                    {"conditions": [{"any": [PAID, {**PAID, "table": "dw.tills"}]}]},
                    {"filter": {"column": "kind", "value": "R"}},
                ],
            },
            {
                LINES,
                ("dw.tills",),
                ("dw.lines", "kind", "P"),
                ("dw.tills", "kind", "P"),
                ("dw.lines", "kind", "R"),
            },
        ),
        ([None, "dw.lines", {"column": "kind", "value": "P"}], set()),
        (None, set()),
    ],
)
def test_the_codes_and_tables_a_reading_as_stored_reads(part, places):
    assert {*places_read(part)} == places


@pytest.mark.parametrize("held", ["structure", "partial"])
def test_a_definition_tells_the_codes_it_labels_whole_or_in_part(held):
    labels = [{**KIND, "value": value, "label": "-"} for value in ("P", "R")]
    read = {"mapped": held == "structure", "table": "dw.lines", "code_labels": labels}
    told = {("dw.lines", "kind", "P"), ("dw.lines", "kind", "R")}
    assert places_told(definition(**{held: read})) == told


@pytest.mark.parametrize(
    ("read", "told"),
    [
        ({}, True),
        ({"aggregation": "count"}, True),
        # Of some of its rows, or of one column of them.
        ({"conditions": [PAID]}, False),
        ({"comparisons": [{**KIND, "op": ">", "other": "b"}]}, False),
        ({"related_rows": [{"table": "dw.tills"}]}, False),
        ({"column": "kind"}, False),
        ({"reads": [{"rows": "dw.lines", "table": "dw.tills", "column": "kind"}]}, False),
        # In part: what it leaves out may say which rows.
        ({"mapped": False}, False),
    ],
)
def test_a_definition_of_every_row_of_a_table_tells_the_table(read, told):
    structure = {"mapped": True, "table": "dw.lines", **read}
    assert places_told(definition(structure=structure)) == ({LINES} if told else set())


def test_one_in_words_alone_tells_nothing():
    assert places_told(definition()) == set()
