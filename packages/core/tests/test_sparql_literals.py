"""A value the SPARQL compares a column with, written as the column holds its values or
sent back: a text "1" for a number column matches nothing, a plain string for a DATE is
empty to Ontop, 2026-07-01T00:00:00 against text written 2026-07-01 13:00:00 leaves the
first day out, and a day alone bounds a time only from below or above."""

import pytest
from test_query_semantics import column, snapshot, table

from knoria_core.knowledge.rdf import column_property
from knoria_core.query.sparql import literal_mismatches, to_sparql

EVENTS = table(
    "dw.events",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("paid_at", "string", "time", values=["2026-07-01 13:00:00"]),
        column("seen_at", "string", "time"),  # its form not measured
        column("day", "date", "time"),
        column("flag", "bigint", "code"),
        column("code", "string", "code"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-29"},
)
SNAPSHOT = snapshot([EVENTS])


def _q(filter_: str) -> str:
    p = {c.name: f"<{column_property(SNAPSHOT, 'dw.events', c.name)}>" for c in EVENTS.columns}
    binds = " ".join(f"?r {p[c]} ?{c} ." for c in p)
    return f"SELECT (COUNT(?r) AS ?n) WHERE {{ {binds} FILTER({filter_}) }}"


@pytest.mark.parametrize(
    "filter_",
    [
        '?flag = "1"',
        "?code = 1",
        '?day >= "2026-07-01"',
        '?paid_at >= "2026-07-01T00:00:00"',
        '?paid_at <= "2026-07-31"',
        '?paid_at = "2026-07-01"',
        '?seen_at >= "2026-07-01T00:00:00"',
        '?seen_at <= "2026-07-31"',
        '?base_dt = "20260729"',
        '"2026-07-01T00:00:00" <= ?paid_at',
        '?flag IN ("1", "2")',
        '?base_dt = "2026-07-29"^^xsd:date',  # a text day: Ontop proves the typed one empty
        '?paid_at >= "2026-07-01T00:00:00"^^xsd:dateTime',
    ],
)
def test_a_value_not_written_as_its_column_holds_them_is_said(filter_):
    assert literal_mismatches(SNAPSHOT, _q(filter_))


@pytest.mark.parametrize(
    "filter_",
    [
        "?flag = 1",
        '?code = "1"',
        '?day >= "2026-07-01"^^xsd:date',
        '?paid_at >= "2026-07-01 00:00:00"',
        '?paid_at >= "2026-07-01" && ?paid_at < "2026-08-01"',
        '?seen_at >= "2026-07-01" && ?seen_at < "2026-08-01"',
        '?seen_at >= "2026-07-01 00:00:00"',
        '?base_dt = "2026-07-29"',
        'SUBSTR(?paid_at, 1, 10) >= "2026-07-01"',
    ],
)
def test_a_value_written_as_its_column_holds_them_passes(filter_):
    assert literal_mismatches(SNAPSHOT, _q(filter_)) == []


def test_a_mismatched_value_goes_back_once_with_how_the_column_writes_it():
    wrong, right = _q('?paid_at >= "2026-07-01T00:00:00"'), _q('?paid_at >= "2026-07-01"')
    sent: list = []

    class Model:
        def __init__(self):
            self.answers = [wrong, right]

        def converse(self, **request):
            sent.append(request["messages"])
            written = {"answerable": True, "sparql": self.answers.pop(0)}
            return {
                "output": {"message": {"content": [{"toolUse": {"input": written}}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    from datetime import date

    written, _ = to_sparql("7월 결제 건수", SNAPSHOT, Model(), "m", date(2026, 7, 30))
    assert written.sparql == right
    said = sent[1][-1]["content"][0]["text"]
    assert "2026-07-01 13:00:00" in said and "paid_at" in said


def test_a_class_written_as_a_property_goes_back():
    from knoria_core.knowledge.rdf import table_class
    from knoria_core.query.sparql import classes_as_properties

    cls = table_class(SNAPSHOT, "dw.events")
    assert classes_as_properties(SNAPSHOT, f"SELECT ?r WHERE {{ ?r <{cls}> ?x }}")
    assert classes_as_properties(SNAPSHOT, f"SELECT ?r WHERE {{ ?r a <{cls}> }}") == []
