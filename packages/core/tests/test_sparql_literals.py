"""A value the SPARQL compares a column with, written as the column holds its values or
sent back: a text "1" for a number column matches nothing, a plain string for a DATE is
empty to Ontop, 2026-07-01T00:00:00 against text written 2026-07-01 13:00:00 leaves the
first day out, and a day alone bounds a time only from below or above."""

import pytest
from test_query_semantics import column, snapshot, table

from core.knowledge.rdf import column_property
from core.query.sparql import literal_mismatches, to_sparql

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
    from core.knowledge.rdf import table_class
    from core.query.sparql import classes_as_properties

    cls = table_class(SNAPSHOT, "dw.events")
    assert classes_as_properties(SNAPSHOT, f"SELECT ?r WHERE {{ ?r <{cls}> ?x }}")
    assert classes_as_properties(SNAPSHOT, f"SELECT ?r WHERE {{ ?r a <{cls}> }}") == []


def test_a_class_written_as_a_property_in_a_not_exists_list_goes_back_as_written_alone():
    """rdflib keeps a FILTER (NOT) EXISTS's pattern as parsed: one subject's `;` list is one
    run of its terms (?r <flag> ?f ; <class> ?x: r flag f r class x). Read as its triples,
    the class is found there as in a block of that triple alone."""
    from core.knowledge.rdf import table_class
    from core.query.sparql import classes_as_properties

    cls = table_class(SNAPSHOT, "dw.events")
    flag = column_property(SNAPSHOT, "dw.events", "flag")

    def written(block: str) -> str:
        return f"SELECT ?r WHERE {{ ?r a <{cls}> FILTER NOT EXISTS {{ {block} }} }}"

    alone = classes_as_properties(SNAPSHOT, written(f"?r <{cls}> ?x"))
    assert len(alone) == 1 and f"<{cls}>" in alone[0]
    assert classes_as_properties(SNAPSHOT, written(f"?r <{flag}> ?f ; <{cls}> ?x")) == alone
    assert classes_as_properties(SNAPSHOT, written(f"?r <{flag}> ?f , ?g")) == []


def test_a_value_in_a_not_exists_list_is_read_as_with_its_triples_one_per_line():
    code = f"<{column_property(SNAPSHOT, 'dw.events', 'code')}>"
    flag = f"<{column_property(SNAPSHOT, 'dw.events', 'flag')}>"
    lines = (
        f"SELECT (COUNT(?r) AS ?n) WHERE {{ ?r {code} ?c "
        f'FILTER NOT EXISTS {{ ?r {code} ?d . ?r {flag} "1" }} }}'
    )
    listed = lines.replace(" . ?r ", " ; ")
    said = literal_mismatches(SNAPSHOT, listed)
    assert said == literal_mismatches(SNAPSHOT, lines)
    assert len(said) == 1 and said[0].startswith('flag = "1"')


def test_an_answer_with_no_sparql_goes_back_with_a_turn_that_is_never_empty():
    """Answerable with an empty SPARQL: sent back once, its own turn said as "(빈 SPARQL)"
    rather than an empty block, which Bedrock refuses (model.empty_block)."""
    right = _q('?paid_at >= "2026-07-01"')
    sent: list = []

    class Model:
        def __init__(self):
            self.answers = ["", right]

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
    turns = sent[1]
    assert all(block.get("text", "x").strip() for turn in turns for block in turn["content"])
    assert "비어 있습니다" in turns[-1]["content"][0]["text"]


def test_the_sql_and_the_spec_written_again_never_send_an_empty_turn_either():
    """The SQL the model writes sent back after an empty one, and a spec answer that was
    no QuerySpec with no words: each turn is said, never an empty block."""
    import contextlib
    from datetime import date

    from core.query.direct import write_sql
    from core.query.intent import IntentError, to_spec

    sent: list = []

    class Model:
        def converse(self, **request):
            sent.append(request["messages"])
            written = {"answerable": True, "sql": "SELECT 1"}
            return {
                "output": {"message": {"content": [{"toolUse": {"input": written}}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    write_sql("질문", SNAPSHOT, Model(), "m", date(2026, 7, 30), failed=("", "비었습니다"))
    with contextlib.suppress(IntentError):
        to_spec("질문", SNAPSHOT, Model(), "m", date(2026, 7, 30), failed=(None, ""))
    for turns in sent:
        assert all(b.get("text", "x").strip() for t in turns for b in t["content"])
