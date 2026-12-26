"""What says that a definition is computed (core.query.document_calculation): the clause that
tells how its number is made, or which rows it means, is quoted and is in the words. A thing, a
piece of work or another figure said in passing has none, in whatever language it is written.
Synthetic tables and definitions; the models are fakes."""

import json

import pytest
from figure_sql import as_written
from test_calculation_reading import PLANT, READ_STRAIN, STRAIN, Writes, definition, figure
from test_calculation_rules import HOTEL, over, quoted, uses, where

from core.documents.definition_rules import Rule
from core.knowledge.document_definitions import ReadCalculation
from core.query import document_calculation as dc

HOT = definition("Hot check", "A check is hot where its heat is over 80.")
OVER = {"kind": "condition", "condition": "checks.heat > 80"}
EVERY = {"kind": "measures", "measures": [{"label": "Checks", "sql": "COUNT(checks.*)"}]}


def codes_of(found) -> list[str]:
    return [] if isinstance(found, ReadCalculation) and found.held else [f.code for f in found]


def read_as(d, wrote, *rules, view=PLANT, named=()):
    return dc.held_to_words(view, d, named, wrote, rules)


# A piece of work, a thing, and a figure told only so that it is not taken for this one.
NONE = {
    "work": {
        "en": ("Oiling", "Oiling is going round the machines at night with a can of oil."),
        "ko": ("기름칠", "기름칠은 밤마다 기계를 돌며 기름을 바르는 일입니다."),
        "ja": ("給油", "給油とは、夜ごとに機械を回って油をさす仕事のことです。"),
    },
    "another": {
        "en": ("Turning", "What the fitters call turning is how hard a belt runs, not its strain."),
        "ko": ("돌림", "기사들이 말하는 돌림은 벨트가 얼마나 세게 도는지이고 부하와는 다릅니다."),
        "ja": ("回り", "整備士の言う回りはベルトの勢いのことで、負荷とは別です。"),
    },
}


@pytest.mark.parametrize("language", ["en", "ko", "ja"])
@pytest.mark.parametrize("what", NONE)
def test_words_that_say_no_calculation_hold_none(what, language):
    word, said = NONE[what][language]
    d = definition(word, said)
    assert codes_of(read_as(d, EVERY)) == ["how_unsaid"]
    assert codes_of(read_as(d, EVERY | {"says_how": word})) == ["how_unsaid"]
    aside = {"left_out": [{"quote": said, "why": "note"}]}
    assert codes_of(read_as(d, EVERY | aside | {"says_how": said[:12]})) == ["how_left_out"]
    assert codes_of(read_as(d, EVERY | {"says_how": "the number of checks"})) == ["how_misquoted"]


def test_it_is_told_once_and_what_is_then_said_to_be_open_is_asked():
    word, said = NONE["work"]["en"]
    lack = {"name": word, "why": "other", "asks": "What is counted of the oiling?"}
    none = {"kind": "none", "missing": [lack]}
    # Written as a model does: the fakes of other tests quote the words for theirs.
    model = Writes()
    model.records = [EVERY | {"says_how": None}, none]
    found = dc.read(model, "m", PLANT, definition(word, said), [], "the catalog")
    assert (found.held, found.why) == (None, "open")
    assert [x.asks for x in found.lacks] == ["What is counted of the oiling?"]
    [told] = model.asked[1][2]["content"]
    assert "says_how" in told["toolResult"]["content"][0]["text"]


@pytest.mark.parametrize(
    "clause",
    [
        "A check is hot where its heat is over 80.",
        "its heat is over 80",
        "Its  heat is OVER \u201c80\u201d",
        "A check is hot ... over 80",
        "A check is hot \u2026 is over 80.",
    ],
)
def test_a_clause_is_the_words_whatever_marks_and_spaces_it_is_copied_with(clause):
    assert codes_of(read_as(HOT, OVER | {"says_how": clause})) == []


@pytest.mark.parametrize(
    "clause", ["its heat was over 80", "A check is cold ... over 80", "...", ""]
)
def test_a_clause_no_words_write_is_none(clause):
    code = "how_misquoted" if any(map(str.isalpha, clause)) else "how_unsaid"
    assert codes_of(read_as(HOT, OVER | {"says_how": clause})) == [code]


def test_a_rule_says_it_where_it_is_carried_out():
    hot = definition("Hot check", "What the round looks at first.")
    rule = Rule("A check whose heat is over 80 is hot.")
    wrote = OVER | {"says_how": rule.says}
    assert codes_of(read_as(hot, wrote | {"rules": uses("computed")}, rule)) == []
    found = read_as(hot, wrote | {"rules": uses("unchanged")}, rule)
    assert "how_misquoted" in codes_of(found)
    # Another definition its words name says it as well.
    named = definition("Hot", "Hot is a heat over 80.")
    assert codes_of(read_as(hot, OVER | {"says_how": named.meaning}, named=[named])) == []


def test_a_formula_and_the_names_of_classes_say_it_themselves():
    d = definition("Strain", "How worn a machine is.", formula="Strain = heat + 0.5 noise")
    assert (
        codes_of(read_as(d, {"kind": "figure", "figure": "checks.heat + 0.5 * checks.noise"})) == []
    )
    bands = [
        {"name": "low", "condition": "checks.heat < 3"},
        {"name": "high", "condition": "checks.heat >= 3"},
    ]
    named = definition("Heat", "Heat below 3 is low, 3 and more is high.")
    assert codes_of(read_as(named, {"kind": "classes", "classes": bands})) == []
    # Said by nothing, a figure is held to it as well.
    bare = figure(READ_STRAIN, left_out=[{"quote": "Above 40 is worn.", "why": "note"}])
    assert codes_of(read_as(STRAIN, as_written(bare))) == ["how_unsaid"]


def test_a_word_the_catalog_calls_a_code_says_which_rows_it_means():
    off = definition("called off", "The guest never came.")
    said = as_written({"kind": "measures", "measures": [over("count", "n", where("=", "X"))]}) | {
        "codes": [quoted("X", "called off")],
        "says_how": "Called off",
    }
    named = definition("Stay states", "Called off is a state of a stay.")
    assert codes_of(read_as(off, said, view=HOTEL, named=[named])) == []
    # Of a calculation that reads no such code, the word alone says nothing.
    other = as_written({"kind": "measures", "measures": [over("count", "n")]})
    found = read_as(off, other | {"says_how": "Called off"}, view=HOTEL, named=[named])
    assert codes_of(found) == ["how_unsaid"]


# ---- a column by itself ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("condition", "code"),
    [
        ("checks.machine_id IS NOT NULL", "only_filled"),
        ("checks.machine_id IS NULL", None),
        ("checks.machine_id IS NOT NULL AND checks.heat > 80", None),
        ("checks.heat > 80", None),
    ],
)
def test_rows_with_something_in_a_column_are_no_rows_told_apart(condition, code):
    d = definition(
        "Round", "What the fitters check on a machine: its heat over 80, or nothing yet."
    )
    wrote = {"kind": "condition", "condition": condition, "says_how": "What the fitters check"}
    if "80" not in condition:
        wrote["left_out"] = [{"quote": "its heat over 80", "why": "note"}]
    assert codes_of(read_as(d, wrote)) == ([code] if code else [])


def test_a_number_of_each_thing_held_to_a_limit_is_no_filled_column():
    d = definition("Tried machine", "A machine checked at least once.")
    wrote = {
        "kind": "condition",
        "condition": "machines.machine_id IS NOT NULL "
        "AND EACH(checks.machine_id, COUNT(checks.*)) >= 1",
        "says_how": "checked at least once",
    }
    assert "only_filled" not in codes_of(read_as(d, wrote))


@pytest.mark.parametrize(
    ("then", "alone"),
    [
        ("checks.noise END", True),
        ("checks.noise WHEN checks.heat > 90 THEN checks.noise END", True),
        ("checks.noise WHEN checks.heat > 90 THEN checks.heat END", False),
        ("checks.noise ELSE checks.heat END", False),
        ("checks.noise + checks.heat END", False),
        ("80 END", False),
    ],
)
def test_one_column_of_the_rows_a_rule_leaves_in_is_that_column_alone(then, alone):
    sql = f"CASE WHEN checks.heat > 80 THEN {then}"
    said = "The noise is what the fitter hears at a heat over 80, and what is heard over 90."
    wrote = {"kind": "figure", "figure": sql, "says_how": "what the fitter hears"}
    if "90" not in sql:
        wrote["left_out"] = [{"quote": "what is heard over 90", "why": "note"}]
    assert codes_of(read_as(definition("Noise", said), wrote)) == (["column"] if alone else [])
    # A figure of a document is one, whatever it reads.
    metric = definition("Noise", said, kind="metric")
    assert codes_of(read_as(metric, wrote)) == []


def test_what_is_asked_first_is_the_clause():
    fields = dc.tool_spec()["toolSpec"]["inputSchema"]["json"]["properties"]
    assert next(iter(fields)) == "says_how"
    assert json.dumps(fields["says_how"]).count("null") >= 1
