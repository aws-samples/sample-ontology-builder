"""A word read as a figure computed from other values, that nothing defines, is asked how
it is computed, never which column it is; answered without its formula, it is asked for it
once more, and asked so already, refused, said so (computed_terms). Before (2026-12-04,
BIRD-Interact lite), a score was asked "which column should I use? Options: three
columns", the person said "none, it is calculated", and it was refused for want of a
formula nobody had asked them for. Fake models return the structure; synthetic tables."""

from datetime import UTC, date, datetime

from test_document_formulas import SHOT
from test_query import FakeModel

from core.analysis.athena import QueryResult
from core.knowledge.model import TermKnowledge
from core.query.answer import answer
from core.query.asked_words import asked
from core.query.computed_terms import (
    ASKED_FORMULA,
    ASKED_MEANING,
    answered_word,
    as_asked,
    formula_asked,
)
from core.query.spec import Clarification, QuerySpec

QUESTION = "Which signals have the highest Signal Health Score?"
WORD = "Signal Health Score"
COLUMNS = [
    {"label": "SnrDb", "refers": [{"table": "lab.signals", "column": "SnrDb"}]},
    {"label": "DecodeConf", "refers": [{"table": "lab.signals", "column": "DecodeConf"}]},
]


def _taught(term, meaning):
    return TermKnowledge(
        term=term, meaning=meaning, source="conversation:c", added_by="u",
        added_at=datetime(2026, 12, 4, tzinfo=UTC),
    )  # fmt: skip


def _clarify(reads_as, options=COLUMNS):
    return {
        "answerable": False,
        "clarify": {
            "kind": "term",
            "term": WORD,
            "question": f"Which column should I use for {WORD}?",
            "options": options,
            "reads_as": reads_as,
        },
    }


def _answer(spec, answered=None):
    model = FakeModel(spec)
    found = answer(
        QUESTION, SHOT, client=model, model_id="m",
        run_sql=lambda *a: QueryResult(["m0"], [["1"]], 0), today=date(2026, 12, 4),
        later=(), answered=answered,
    )  # fmt: skip
    return found, model


def test_a_computed_figure_is_asked_how_it_is_computed_never_which_column():
    found, _ = _answer(_clarify("computed"))
    assert found.status == "needs_clarification", found.message
    assert found.clarification is not None
    assert found.clarification.reads_as == "computed"
    assert found.clarification.term == WORD
    # Columns offered for a calculation are none of them: none are offered.
    assert found.clarification.options == []
    assert (
        found.message
        == found.clarification.question
        == asked("formula", options="", word=WORD, language="en")
    )


def test_a_computed_figure_offered_nothing_is_asked_in_the_writer_s_words():
    spec = _clarify("computed", options=[])
    spec["clarify"]["question"] = whole = f"How is {WORD} computed, and above which value is it?"
    found, _ = _answer(spec)
    assert found.status == "needs_clarification"
    assert found.message == found.clarification.question == whole
    spec["clarify"]["question"] = " "  # nothing written: the code asks
    found, _ = _answer(spec)
    assert found.message == asked("formula", options="", word=WORD, language="en")


def test_a_stored_field_is_still_offered_the_columns_it_could_be():
    found, _ = _answer(_clarify("stored"))
    assert found.status == "needs_clarification"
    assert [o.label for o in found.clarification.options] == ["SnrDb", "DecodeConf"]
    assert found.message == f"Which column should I use for {WORD}?"


def test_a_word_asked_back_before_reads_as_existed_keeps_its_options():
    # The field is new: a question back written without it reads as a stored field.
    spec = _clarify("stored")
    del spec["clarify"]["reads_as"]
    found, _ = _answer(spec)
    assert len(found.clarification.options) == 2


def test_answered_without_its_formula_and_never_asked_for_it_it_is_asked_once_more():
    said = [{"term": WORD, "meaning": "a calculated score, not a column", "asked": ASKED_MEANING}]
    found, model = _answer(_clarify("computed"), said)
    assert found.status == "needs_clarification"
    assert found.message == asked("formula", options="", word=WORD, language="en")
    # The model read what the person was asked of the word.
    sent = model.calls[0]["messages"][0]["content"][0]["text"]
    assert '"asked": "meaning"' in sent


def test_asked_for_its_formula_already_it_is_refused_never_asked_again():
    said = [{"term": WORD.lower(), "meaning": "I don't know the formula", "asked": ASKED_FORMULA}]
    found, _ = _answer(_clarify("computed"), said)
    assert found.status == "not_answerable"
    assert found.clarification is None
    assert found.message == asked("formula_unsaid", options="", word=WORD, language="en")


def test_only_a_computed_term_question_changes_form():
    choice = QuerySpec(
        answerable=False,
        clarify=Clarification(kind="choice", term="w", question="q?", reads_as="computed"),
    )
    assert as_asked(choice, None) == choice
    answered_spec = QuerySpec(answerable=True)
    assert as_asked(answered_spec, None) == answered_spec


def test_each_answered_word_says_whether_it_was_asked_for_its_formula():
    back = [
        Clarification(term=WORD, question="How?", reads_as="computed"),
        Clarification(term="good signals", question="Which?", reads_as="condition"),
        Clarification(kind="choice", term="Lab", question="Which lab?", reads_as="computed"),
    ]
    terms = formula_asked(back)
    assert terms == {WORD.casefold()}
    taught = _taught(WORD, "SnrDb times DecodeConf")
    other = _taught("good signals", "SnrDb above 3")
    assert answered_word(taught, terms) == {
        "term": WORD,
        "meaning": "SnrDb times DecodeConf",
        "asked": ASKED_FORMULA,
    }
    assert answered_word(other, terms)["asked"] == ASKED_MEANING


def test_the_intent_schema_offers_what_a_word_reads_as():
    clarification = QuerySpec.model_json_schema()["$defs"]["Clarification"]["properties"]
    assert clarification["reads_as"]["enum"] == ["stored", "computed", "condition", "mapping"]
