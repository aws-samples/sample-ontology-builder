"""Whether two readings of a document's definition mean one thing (core.query.definition_meaning):
by the rows they keep and the numbers they make of them, however each is written. Synthetic
tables: a harbour's calls and berths."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

from core.knowledge.document_definitions import DocumentDefinition
from core.query.definition_meaning import compared, forms_of

CALLS, PAPERS, SHIPS = "port.calls", "port.papers", "port.ships"
PORT = snapshot(
    [
        table(
            CALLS,
            [
                column("call_id", "string", "identifier"),
                column("ship_id", "string", "identifier"),
                column("hours", "double", "measure"),
                column("planned", "double", "measure"),
                column("state", "string", "code", values=["IN", "OUT", "OFF"]),
            ],
            grain_columns=["call_id"],
        ).model_copy(update={"key_columns": ["call_id"]}),
        table(
            PAPERS,
            [column("call_id", "string", "identifier"), column("state", "string", "code")],
        ),
        table(
            SHIPS, [column("ship_id", "string", "identifier"), column("size", "double", "measure")]
        ),
    ],
    joins=[
        join(PAPERS, CALLS, ("call_id", "call_id")).model_copy(update={"cardinality": "1:1"}),
        join(CALLS, SHIPS, ("ship_id", "ship_id")),
    ],
)
COUNT = {"table": CALLS, "aggregation": "count"}


def over(value, name="hours", op=">", of=CALLS):
    return {"table": of, "column": name, "op": op, "value": value}


def code(value, label="-", of="state"):
    return {"table": CALLS, "column": of, "value": value, "label": label}


def read(*structures, **more):
    """What the statements of one word are computed by, each read as a structure."""
    stated = [
        DocumentDefinition(
            document_id="rules",
            document_name="Rules.pdf",
            word="Long call",
            meaning=f"said {i}",
            kind="definition",
            citations=[f"document:rules#analysis-1/segment-{i}"],
            quotes=[f"said {i}"],
            usable=True,
            structure={"mapped": True, **s},
            **more,
        )
        for i, s in enumerate(structures)
    ]
    return forms_of(PORT, stated, [])


LONG = COUNT | {"conditions": [over("12")]}
STATES = {"table": CALLS, "column": "state", "code_labels": [code("IN"), code("OUT")]}


@pytest.mark.parametrize(
    ("now", "before", "means"),
    [
        # The rows of a condition: counted, by their keys, or only told; a number as it is.
        (LONG, COUNT | {"conditions": [over("12.0")]}, "same"),
        (LONG, LONG | {"aggregation": "count_distinct", "column": "call_id"}, "same"),
        (LONG, {"table": CALLS, "conditions": [over("12")]}, "same"),
        (LONG, COUNT | {"conditions": [over("24")]}, "apart"),
        (LONG, COUNT | {"conditions": [over("12"), over("IN", "state", "=")]}, "apart"),
        # Counted of the papers each call has one of, or of the ships of many calls.
        (LONG, LONG | {"table": PAPERS}, "same"),
        (LONG, LONG | {"table": SHIPS}, "untold"),
        # The one code a word names, and the rows that hold it.
        ({"code_labels": [code("IN")]}, COUNT | {"conditions": [over("IN", "state", "=")]}, "same"),
        (
            {"code_labels": [code("IN")]},
            COUNT | {"conditions": [over("OFF", "state", "=")]},
            "apart",
        ),
        # A figure of rows is not of all of them, nor of others.
        (COUNT | {"aggregation": "avg", "column": "hours"}, LONG, "apart"),
        (
            LONG | {"aggregation": "avg", "column": "hours"},
            COUNT | {"aggregation": "avg", "column": "hours"},
            "apart",
        ),
        (
            LONG | {"aggregation": "avg", "column": "hours"},
            LONG | {"aggregation": "sum", "column": "hours"},
            "apart",
        ),
        # One column held to another of the row, and by how much.
        (
            COUNT | {"comparisons": [{**over(None), "other": "planned", "factor": 1.5}]},
            COUNT | {"comparisons": [{**over(None), "other": "planned", "factor": 1.5}]},
            "same",
        ),
        (
            COUNT | {"comparisons": [{**over(None), "other": "planned", "factor": 1.5}]},
            COUNT | {"comparisons": [{**over(None), "other": "planned", "factor": 2}]},
            "apart",
        ),
        (
            LONG | {"comparisons": [{**over(None), "other": "planned", "factor": 1}]},
            LONG,
            "apart",
        ),
        # Rows of another table that must be there.
        (
            LONG
            | {"related_rows": [{"table": SHIPS, "conditions": [over("9", "size", of=SHIPS)]}]},
            LONG,
            "apart",
        ),
        # A column alone says no more than its codes, or than a limit on it.
        ({"table": CALLS, "column": "state"}, STATES, "fewer"),
        (STATES, {"table": CALLS, "column": "state"}, "more"),
        ({"table": CALLS, "column": "hours"}, LONG, "fewer"),
        ({"table": CALLS, "column": "planned"}, LONG, "apart"),
        ({"table": CALLS, "column": "state"}, {"table": CALLS, "column": "state"}, "same"),
        # What these rows do not tell is never taken for a second meaning.
        (
            LONG,
            LONG | {"related_rows": [{"table": PAPERS, "absent": True}]},
            "untold",
        ),
    ],
)
def test_two_readings_mean_one_thing_by_what_they_compute(now, before, means):
    assert compared(PORT, read(now), read(before)) == means
    other = {"more": "fewer", "fewer": "more"}.get(means, means)
    assert compared(PORT, read(before), read(now)) == other


def test_a_word_of_several_statements_means_what_all_of_them_say():
    both = read(LONG, STATES)
    assert len(both) == 2 and len(read(LONG, LONG)) == 1
    assert compared(PORT, both, read(LONG)) == "more"
    assert compared(PORT, read(LONG), both) == "fewer"
    assert compared(PORT, both, read(STATES, LONG)) == "same"
    assert read() == [] and forms_of(PORT, [], []) == []
