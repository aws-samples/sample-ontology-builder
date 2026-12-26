"""Every word the answer still needs is asked in one question back, never one a turn
(computed_terms.as_asked, Clarification.also): a question has few asks back, and words asked
one a turn ran out of them before the last definition came (2026-12-06, BIRD-Interact
s2o/s2p). The API's schema of a question back is unchanged (the field is the model's and the
code's); its question says every word. Fake models return the structure; synthetic tables."""

import json
from datetime import date

import pytest
from test_computed_asked import _answer
from test_document_formulas import SHOT
from test_query import FakeModel

from core.analysis.athena import QueryResult
from core.query.answer import Answer, answer
from core.query.asked_words import asked
from core.query.computed_terms import (
    ASKED_FORMULA,
    ASKED_MEANING,
    ASKED_TOGETHER,
    as_asked,
    formula_asked,
    words_asked,
)
from core.query.intent import tool_spec
from core.query.proposals import asked_again
from core.query.spec import AlsoAsked, Clarification, QuerySpec

WORD, OTHER, THIRD = "Signal Health Score", "Drift Index", "steady signals"


def _clarify(also, reads_as="computed", kind="term", options=()):
    return {
        "answerable": False,
        "clarify": {
            "kind": kind,
            "term": WORD,
            "question": f"How are {WORD} and the others computed?",
            "options": list(options),
            "reads_as": reads_as,
            "also": also,
        },
    }


def test_two_computed_figures_are_asked_in_one_question_back_holding_both():
    found, model = _answer(_clarify([{"term": OTHER, "reads_as": "computed"}]))
    assert found.status == "needs_clarification", found.message
    asking = found.clarification
    assert asking is not None
    assert asking.term == WORD and [w.term for w in asking.also] == [OTHER]
    assert asking.options == []
    # In the writer's own words, then the one they leave out: a figure, by its formula.
    assert found.message == asking.question
    left_out = asked("formula", options="", word=OTHER, language="en")
    assert asking.question == f"How are {WORD} and the others computed? {left_out}"
    assert len(model.calls) == 1  # one reading, one question back


def test_the_writer_s_question_is_asked_whole_with_what_else_it_asks():
    # The order, the day and how many are no words to define: only its own text asks them.
    raw = _clarify([{"term": OTHER, "reads_as": "computed"}])
    raw["clarify"]["question"] = whole = (
        f"(1) How is {WORD} computed? (2) How is {OTHER} computed? (3) Which day is current? "
        "(4) How many signals, and in which order?"
    )
    found, _ = _answer(raw)
    assert found.message == found.clarification.question == whole
    alone = _clarify([])
    alone["clarify"]["question"] = whole
    found, _ = _answer(alone)
    assert found.message == found.clarification.question == whole


def test_figures_offered_columns_are_asked_how_they_are_computed_in_the_code_s_sentence():
    columns = [{"label": "SnrDb", "refers": [{"table": "lab.signals", "column": "SnrDb"}]}] * 2
    raw = _clarify([{"term": OTHER, "reads_as": "computed"}], options=columns)
    found, _ = _answer(raw)
    listed = f"'{WORD}', '{OTHER}'"
    assert found.clarification.options == []
    assert found.message == asked("formulas", options="", words=listed, language="en")
    # A word of another reading asked with them is named after that sentence.
    raw = _clarify([{"term": THIRD, "reads_as": "condition"}], options=columns)
    found, _ = _answer(raw)
    alone = asked("formula", options="", word=WORD, language="en")
    assert found.message == f"{alone} Please also clarify what you mean by '{THIRD}'."


def test_words_of_other_readings_are_asked_together_by_the_writer_s_question_with_no_options():
    column = [{"label": "SnrDb", "refers": [{"table": "lab.signals", "column": "SnrDb"}]}] * 2
    found, _ = _answer(
        _clarify([{"term": THIRD, "reads_as": "condition"}], reads_as="stored", options=column)
    )
    assert found.status == "needs_clarification"
    assert [w.term for w in found.clarification.also] == [THIRD]
    # An option answers one word: asking several, each is answered in words.
    assert found.clarification.options == []
    assert found.message == (
        f"How are {WORD} and the others computed? Please also clarify what you mean by '{THIRD}'."
    )


def test_mixed_question_keeps_terms_already_named_and_adds_missing_terms_once():
    raw = _clarify([{"term": THIRD}, {"term": OTHER, "reads_as": "computed"}])
    original = f"How is {WORD} measured for STEADY   SIGNALS?"
    raw["clarify"]["question"] = original
    found = as_asked(QuerySpec.model_validate(raw), None)
    assert found.clarify.question.startswith(original)
    assert found.clarify.question.count(OTHER) == 1
    assert found.clarify.question.casefold().count("steady") == 1
    assert as_asked(found, None).clarify.question == found.clarify.question


def test_a_choice_and_a_proposal_are_asked_alone():
    choice = QuerySpec.model_validate(
        _clarify([{"term": OTHER, "reads_as": "computed"}], kind="choice")
    )
    assert as_asked(choice, None).clarify.also == []
    mapping = QuerySpec.model_validate(_clarify([{"term": OTHER}], reads_as="mapping"))
    assert as_asked(mapping, None).clarify.also == []


def test_a_word_is_asked_once_an_answered_one_never_again_and_at_most_a_few_together():
    also = [
        {"term": WORD.lower()},  # the term itself
        {"term": OTHER, "reads_as": "computed"},
        {"term": OTHER.upper(), "reads_as": "computed"},  # the same word again
        {"term": THIRD, "reads_as": "condition"},  # answered already
        *({"term": f"w{i}"} for i in range(10)),
    ]
    said = [{"term": THIRD, "meaning": "status is steady", "asked": ASKED_MEANING}]
    spec = as_asked(QuerySpec.model_validate(_clarify(also)), said)
    kept = [w.term for w in spec.clarify.also]
    assert kept[0] == OTHER and THIRD not in kept and WORD.lower() not in kept
    assert len(kept) == ASKED_TOGETHER - 1


def test_a_figure_asked_its_formula_already_among_those_asked_together_is_refused_by_name():
    said = [{"term": OTHER, "meaning": "I don't know", "asked": ASKED_FORMULA}]
    written = QuerySpec.model_validate(_clarify([{"term": OTHER, "reads_as": "computed"}]))
    spec = as_asked(written, said)
    assert spec.clarify is None
    assert spec.reason == asked("formula_unsaid", options="", word=OTHER)
    # The rest of the question is then answered with that one named (proposals.asked_again).
    assert asked_again(SHOT, written, spec, said) == OTHER


def test_every_word_asked_how_it_is_computed_counts_as_asked_so():
    back = Clarification(
        term=WORD,
        question="How?",
        reads_as="computed",
        also=[AlsoAsked(term=OTHER, reads_as="computed"), AlsoAsked(term=THIRD)],
    )
    assert [w.term for w in words_asked(back)] == [WORD, OTHER, THIRD]
    assert formula_asked([back]) == {WORD.casefold(), OTHER.casefold()}


@pytest.mark.parametrize("membership", [False, True])
def test_the_model_is_shown_the_field_and_the_api_schema_is_not(membership):
    # Either writer is told to name the other words there (the prompt is one): shown to one
    # alone, the other's 239 questions back named none (2026-12-26).
    model_schema = tool_spec(membership=membership)["toolSpec"]["inputSchema"]["json"]
    also = model_schema["$defs"]["Clarification"]["properties"]["also"]
    assert also["items"] == {"$ref": "#/$defs/AlsoAsked"}
    assert model_schema["$defs"]["AlsoAsked"]["additionalProperties"] is False
    assert "also" not in json.dumps(Answer.model_json_schema()["$defs"]["Clarification"])
    # Served when it holds words, absent when it holds none: an answer stored before reads
    # as it did.
    one = Clarification(term=WORD, question="How?")
    assert "also" not in one.model_dump(mode="json")
    both = one.model_copy(update={"also": [AlsoAsked(term=OTHER)]})
    assert both.model_dump(mode="json")["also"] == [{"term": OTHER, "reads_as": "stored"}]


def test_a_spec_asking_one_word_is_unchanged():
    spec = QuerySpec.model_validate(_clarify([], reads_as="stored"))
    assert as_asked(spec, None) is spec
    model = FakeModel(_clarify([], reads_as="stored"))
    found = answer(
        "q", SHOT, client=model, model_id="m",
        run_sql=lambda *a: QueryResult(["m0"], [["1"]], 0), today=date(2026, 12, 4), later=(),
    )  # fmt: skip
    assert found.clarification is not None and found.clarification.also == []
