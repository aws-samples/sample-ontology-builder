"""Whether two readings of a document's definition mean one thing (core.query.definition_meaning):
by the rows they keep and the numbers they make of them, however each is written. Synthetic
tables: a harbour's calls and berths."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

from core.analysis.json_text import JsonField
from core.documents.given_rules import tables_read
from core.knowledge.codes_told import places_told
from core.knowledge.document_definitions import (
    DocumentDefinition,
    ReadCalculation,
    for_questions,
    held_in_view,
    scoped,
    with_document_labels,
)
from core.knowledge.model import MetricKnowledge
from core.query.definition_choice import document_terms, with_document_held
from core.query.definition_meaning import compared, forms_of, short_of_rules, tells_rows
from core.query.definitions_read import read_with
from core.query.document_held import document_id
from core.query.held import held_in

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
                column(
                    "sheet",
                    "string",
                    "attribute",
                    json_fields=[JsonField(path=["draft"], kind="number", seen=3)],
                ),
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


# ======================================================================================
# A sentence, and what its document rules of it elsewhere
# ======================================================================================

NOT_OFF = {"table": CALLS, "column": "state", "op": "!=", "value": "OFF"}
HOURS = {"aggregation": "avg", "table": CALLS, "column": "hours", "label": "hours"}
OPEN = {"why": "open", "lacks": [{"name": "-", "why": "no_column", "asks": "Which are they?"}]}


def ruled(structure, calculation, word="Long call", says="A call of over 12 hours."):
    """A definition its sentence was read to whole, and what was read of it with its rules."""
    of = {"id": document_id("rules", word), "term": word, "words": "-", "table": CALLS}
    if "kind" in (calculation or {}):
        calculation = {"held": {**of, "whole": True, **calculation}}
    d = DocumentDefinition(
        document_id="rules",
        document_name="Rules.pdf",
        word=word,
        meaning=says,
        citations=["document:rules#analysis-1/segment-1"],
        quotes=[says],
        usable=True,
        structure={"mapped": True, **structure} if structure else None,
    )
    d.calculation = ReadCalculation.model_validate(calculation) if calculation else None
    return d


def rows_of(*conditions):
    [first, *more] = conditions
    return {"kind": "condition", "condition": {"all_of": [first, *more]} if more else first}


@pytest.mark.parametrize(
    ("structure", "calculation", "is_short"),
    [
        # What the rules change, and what they leave as the sentence says it.
        (LONG, rows_of(over("12"), NOT_OFF), True),
        (LONG, rows_of(over("12.0")), False),
        (LONG | {"table": PAPERS}, rows_of(over("12")), False),
        # The rows of another table: of no one meaning that these rows tell.
        (LONG | {"table": SHIPS}, rows_of(over("12")), True),
        (COUNT | {"aggregation": "avg", "column": "hours"}, None, False),
        (
            COUNT | {"aggregation": "avg", "column": "hours"},
            {"kind": "measures", "measures": [HOURS | {"filters": [NOT_OFF]}]},
            True,
        ),
        (
            COUNT | {"aggregation": "avg", "column": "hours"},
            {"kind": "measures", "measures": [HOURS]},
            False,
        ),
        # The rows of the one code it names.
        ({"code_labels": [code("IN")]}, rows_of(over("IN", "state", "="), over("0")), True),
        # Read with them to nothing that could be held, for whatever reason, by this release or
        # by another.
        (LONG, OPEN, True),
        (LONG, {"why": "readings_apart"}, True),
        (LONG, {"why": "read_together"}, True),
        (LONG, {"held": {"kind": "of another release"}}, True),
        # No rule bears on it: what was not held is no more than its sentence says.
        (LONG, {"why": "readings_apart", "unruled": True}, False),
        (LONG, OPEN | {"unruled": True}, False),
        (LONG, {"held": {"kind": "of another release"}, "unruled": True}, True),
        # Not read with any: its sentence is all that is known of it.
        (LONG, None, False),
        # What codes are called, and which column a word is, stand whatever is counted.
        (STATES, rows_of(NOT_OFF), False),
        ({"table": CALLS, "column": "hours"}, rows_of(over("12")), False),
        ({"table": CALLS, "column": "hours"}, OPEN, False),
        # Read in part, or not at all, there is no structure to fall short.
        (LONG | {"mapped": False}, rows_of(over("12"), NOT_OFF), False),
        (None, OPEN, False),
    ],
)
def test_a_structure_falls_short_where_the_rules_make_it_another_thing(
    structure, calculation, is_short
):
    before = ruled(LONG, None, word="Other")
    d = ruled(structure, calculation)
    assert short_of_rules(PORT, [before, d]) == ({1} if is_short else set())
    assert short_of_rules(PORT, []) == short_of_rules(PORT, [before]) == set()
    # And so it is told from what is read of it later: by the calculation, or by nothing, never
    # by the sentence.
    if is_short:
        kind = {"condition": ["rows"], "measures": ["figure"]}.get(calculation.get("kind"), [])
        assert [f.kind for f in forms_of(PORT, [d], [])] == kind


def test_a_field_of_a_json_column_is_a_column_both_may_read():
    deep = over("9", "sheet.draft")
    sentence = COUNT | {"conditions": [deep]}
    assert short_of_rules(PORT, [ruled(sentence, rows_of(deep))]) == set()
    assert short_of_rules(PORT, [ruled(sentence, rows_of(deep, NOT_OFF))]) == {0}


SAID = {
    "en": ("Long call", "A call of over 12 hours."),
    "ko": ("긴 기항", "12시간을 넘게 머문 기항."),
    "ja": ("長い寄港", "12時間を超えた寄港。"),
}


@pytest.mark.parametrize("lang", SAID)
def test_a_question_is_given_what_was_read_of_all_the_document_says(lang):
    """2026-12-27: rows were counted by the one sentence that names them, with those that the
    same document leaves out a page on: 191 for 170."""
    word, says = SAID[lang]
    with_rules = rows_of(over("12"), NOT_OFF)
    for calculation in (with_rules, OPEN):
        d = ruled(LONG, calculation, word, says)
        [asked] = for_questions(PORT, [d])
        assert (asked.structure, asked.usable, asked.read_as_words) == (None, False, True)
        assert (asked.word, asked.meaning, asked.calculation) == (word, says, d.calculation)
    # One its rules leave as it is, and one of no rule, are what they were.
    for calculation in (rows_of(over("12")), None):
        d = ruled(LONG, calculation, word, says)
        assert for_questions(PORT, [d]) == [d]


MEAN = MetricKnowledge(
    id="port.calls.hours_mean",
    name="hours_mean",
    label="Hours on average",
    table=CALLS,
    aggregation="avg",
    target_column="hours",
    filters=[],
    time_column=None,
)
STAYS = {
    "en": ("Mean stay", "The average hours of a call.", "What is the mean stay?"),
    "ko": ("평균 체류", "기항 한 번의 평균 시간.", "평균 체류는 얼마야?"),
    "ja": ("平均滞在", "寄港一回の平均時間。", "平均滞在はいくらですか?"),
}


@pytest.mark.parametrize("whole", [True, False], ids=["of all of it", "of a part of it"])
@pytest.mark.parametrize("lang", STAYS)
def test_a_metric_its_sentence_is_keeps_no_question_from_what_its_rules_make_of_it(lang, whole):
    """2026-12-27: a figure whose sentence alone is a metric of the catalog, and which its
    document leaves rows out of a page on, was held against that metric for a person to tell
    apart: no question was given it, and the metric answered for it, 740 for 540."""
    word, says, question = STAYS[lang]
    port = PORT.model_copy(update={"metrics": [MEAN]})

    def given(*filters, **unheld):
        """What of it a question is given: how it stands, and what is computed of it."""
        figures = {"kind": "measures", "measures": [HOURS | {"filters": [*filters]}]}
        d = ruled(COUNT | {"aggregation": "avg", "column": "hours"}, unheld or figures, word, says)
        d = d.model_copy(update={"equivalent": [MEAN.id]})
        view, [asked] = held_in_view(port, [d], whole=whole, reads=lambda _document: True)
        view = view.model_copy()
        view._document_definitions = [asked]
        seen = view.model_copy(update={"terms": document_terms(view, question)})
        seen._document_definitions = [asked]
        held = held_in(with_document_held(seen, question)).values()
        return asked.pending, asked.equivalent, [h.measures[0].filters for h in held]

    [pending, equivalent, [filters]] = given(NOT_OFF)
    assert (pending, equivalent, [f.value for f in filters]) == ([], [], ["OFF"])
    # One its rules leave as it is, is that metric; one they are not read to, nobody can tell.
    assert given()[:2] == ([], [MEAN.id])
    assert given(**OPEN) == ([MEAN.id], [], [])


def test_what_a_code_is_called_stands_whatever_is_counted_of_its_rows():
    called = {"code_labels": [code("IN", "alongside")]}
    by_state = f"SELECT state, COUNT(*) AS n FROM {CALLS} GROUP BY 1"
    for calculation in (rows_of(over("IN", "state", "="), over("0")), OPEN, None):
        port = PORT.model_copy()
        d = ruled(called, calculation, says="It lies at the quay.")
        port._document_definitions = held = for_questions(PORT, [d])
        [state] = [c for c in with_document_labels(port).tables[0].columns if c.name == "state"]
        assert state.value_labels["IN"].meaning == "alongside"
        # So does which code and which table its document tells of, and the answers it named
        # the codes of were read with it.
        assert places_told(held[0]) == {(CALLS, "state", "IN")} and tables_read(held[0]) == {CALLS}
        assert len(read_with(port, held, "How many by state?", by_state)) == 1
    # What a reading in part puts beside a code is no name of it: a number each value takes.
    partial = {**called, "mapped": False}
    d = ruled(None, OPEN).model_copy(
        update={"partial": partial, "usable": False, "read_as_words": True}
    )
    port._document_definitions = for_questions(PORT, [d])
    [state] = [c for c in with_document_labels(port).tables[0].columns if c.name == "state"]
    assert not state.value_labels


@pytest.mark.parametrize(
    "says", ["It stays past noon, 12 hours or more.", "It stays past noon.", "It is a long stay."]
)
@pytest.mark.parametrize("calculation", [rows_of(over("12"), NOT_OFF), OPEN])
def test_one_given_in_its_words_is_still_of_the_columns_it_was_read_to(calculation, says):
    """A person kept from a column its sentence, or what was read of the rules with it, is of is
    given none of it; one kept from another table alone is given it as everyone is, whether or
    not its words name a column."""
    d = ruled(LONG, calculation, says=says)
    _, given = scoped(PORT, [d], lambda _document: True)
    assert [g.word for g in given] == [d.word]
    [calls, *others] = PORT.tables
    for kept in ("hours", "state"):
        left = [c for c in calls.columns if c.name != kept]
        view = PORT.model_copy(
            update={"tables": [calls.model_copy(update={"columns": left}), *others]}
        )
        _, given = scoped(view, [d], lambda _document: True)
        assert bool(given) is (kept == "state" and "kind" not in calculation)
    view = PORT.model_copy(update={"tables": [calls], "joins": []})
    _, given = scoped(view, [d], lambda _document: True)
    assert [g.word for g in given] == [d.word]


def test_one_read_in_part_is_given_to_no_one_kept_to_part_of_the_data():
    """Where the reading of its words is not whole and they name no column, nothing says what
    else they are of."""
    d = ruled(None, OPEN, says="It is a long stay.").model_copy(
        update={"partial": LONG | {"mapped": False}, "usable": False, "read_as_words": True}
    )
    assert d.read_to and not d.said_whole
    assert scoped(PORT, [d], lambda _document: True)[1] == []


def test_rows_are_told_by_a_whole_structure_alone():
    assert tells_rows(PORT, ruled(LONG, None))
    assert tells_rows(PORT, ruled(COUNT | {"aggregation": "avg", "column": "hours"}, None))
    assert tells_rows(PORT, ruled({"code_labels": [code("IN")]}, None))
    for other in (STATES, {"table": CALLS, "column": "hours"}, LONG | {"mapped": False}, None):
        assert not tells_rows(PORT, ruled(other, None))
