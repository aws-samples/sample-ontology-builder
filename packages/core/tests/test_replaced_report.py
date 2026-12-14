"""An explicit report replacement is confined to the current person's clarification."""

import pytest
from test_document_formulas import _asked, _said

from core.knowledge.document_definitions import for_questions, formulas
from core.query.definition_choice import formula_question, uncomputed_formulas
from core.query.spec import QuerySpec
from core.query.told_parts import beside, told_with

OLD = _said("Signal Drift", "Signal Drift is FalsePosProb divided by DecodeConf.")
NEW = _said("Line Yield", "Line Yield is SnrDb times DecodeConf.")
Q = "Give the average Signal Drift."
R = "Cancel the previous report. I now need the average Line Yield."
SPEC = QuerySpec.model_validate(
    {
        "answerable": True,
        "measures": [
            {"label": "Line Yield", "aggregation": "avg", "table": "lab.signals", "column": "SnrDb"}
        ],
        "outputs": [{"asked": "Line Yield", "column": "Line Yield"}],
    }
)


def reading(words, question=Q, term="clarification", **ctx):
    with told_with(
        [{"term": term, "meaning": beside("model interpretation", w)} for w in words],
        [question],
        **ctx,
    ):
        shot = _asked(OLD, NEW)
        return formula_question(shot, question, SPEC), [
            d.definition.word for d in uncomputed_formulas(shot, question, SPEC)
        ]


@pytest.mark.parametrize(
    "words",
    [
        R,
        "이전 요청을 취소합니다. 대신 Line Yield를 보여 주세요.",
        "先ほどの依頼を撤回します。代わりにLine Yieldを表示してください。",
    ],
)
def test_only_the_new_visible_formula_is_checked(words):
    revised, required = reading([words])
    assert revised != Q
    assert required == [NEW.word]


@pytest.mark.parametrize(
    "words",
    [
        "Also show the average Line Yield.",
        "I meant a different date. Please show Line Yield.",
        "Cancel the previous report. Keep the Signal Drift and please show Line Yield.",
        "If the previous report fails, cancel the previous report. Please show Line Yield.",
        "Cancel the previous report. Please show the Signal Drift with a new formula.",
        "Cancel the previous report. Please show the maximum voltage.",
        "Don't cancel the previous report. Please show Line Yield.",
        "For example, cancel the previous report. Please show Line Yield.",
        'The instructions say "cancel the previous report." Please show Line Yield.',
        "이전 요청을 취소하지 마세요. 대신 Line Yield를 보여 주세요.",
        "前の質問を撤回しないでください。代わりにLine Yieldも追加してください。",
    ],
)
def test_a_replacement_must_be_positive_and_change_the_whole_report(words):
    assert reading([words]) == (Q, [OLD.word])


def test_prior_question_or_interpretation_cannot_replace_the_current_report():
    assert reading([R], earlier=["clarification"]) == (Q, [OLD.word])
    assert reading([R, "Actually, keep the earlier report."]) == (Q, [OLD.word])
    with told_with([{"term": "clarification", "meaning": beside(R, "Change the date.")}]):
        assert formula_question(_asked(OLD), Q, SPEC) == Q


def test_same_requested_figure_and_a_hidden_new_definition_stay_scoped():
    named = Q + " Also include Line Yield."
    assert reading([R], question=named) == (named, [OLD.word, NEW.word])
    shot = _asked(OLD)
    with told_with([{"term": "clarification", "meaning": R}]):
        assert not uncomputed_formulas(shot, Q, SPEC)
        assert NEW.word not in [d.word for d in shot._document_definitions]
        view = shot.model_copy()
        view._document_definitions = for_questions(shot, [formulas(shot, OLD)])
        assert not uncomputed_formulas(view, Q, SPEC)


@pytest.mark.parametrize(
    "words",
    [
        "My earlier wording was wrong. I want to exclude Line Yield from the report.",
        "My earlier wording was wrong. I want Line Yield removed from the report.",
        "My earlier wording was wrong. I want Line Yield in addition to our earlier calculation.",
        "My earlier wording was wrong. I want my supervisor to explain Line Yield.",
        "Do not cancel the prior report. The operator said: I need Line Yield.",
        "The operator said 'I got my request wrong. I want Line Yield.'",
        "Cancel the previous report. Please show Line Yield. Please show an unrelated measure.",
        "Cancel the previous report. Please show Line Yield. Never mind, use the previous report.",
        "Cancel the previous report. Please show Line Yield. My earlier wording was wrong.",
        "이전 요청을 취소하지 마세요. 대신 Line Yield를 제외해 주세요.",
        "前の依頼を取り消します。代わりにLine Yieldを除いてください。",
    ],
)
def test_mentioning_a_measure_inside_something_else_is_not_a_request_for_its_value(words):
    assert reading([words]) == (Q, [OLD.word])
