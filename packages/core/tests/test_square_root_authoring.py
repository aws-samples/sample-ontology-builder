import pytest
from pydantic import ValidationError

from core.knowledge.document_definitions import for_questions, formulas
from core.query.engines import SpecRequest, spec_engine
from core.query.intent import square_root_for
from core.query.previous_answer import PreviousAnswer, following
from core.query.spec import Expression, QuerySpec
from core.tests.test_document_held import KNOWN, _doc
from core.tests.test_membership_authoring import TODAY, Model


def request_has_root(engine, question, answers=None, snapshot=KNOWN):
    writer = Model(QuerySpec(answerable=False, chat="Hello"))
    spec_engine(engine, client=writer, model_id="fixed").author(
        SpecRequest(question, snapshot, TODAY, answered=answers)
    )
    (call,) = writer.calls
    (tool,) = call["toolConfig"]["tools"]
    return "sqrt" in tool["toolSpec"]["inputSchema"]["json"]["$defs"]["Expression"]["properties"]


@pytest.mark.parametrize("engine", ["llm", "llm_membership"])
def test_only_the_current_question_or_actual_reply_exposes_the_op(engine):
    assert not request_has_root(engine, "Compute total energy.")
    assert request_has_root(engine, "Compute the square root of energy.")
    assert request_has_root(engine, "합계를 구해.", [{"meaning": "에너지의 제곱근을 사용해."}])
    assert request_has_root(engine, "エネルギーの平方根を計算してください。")
    assert not request_has_root(
        engine, "Compute the square root of energy.", [{"meaning": "Do not use the square root."}]
    )
    assert not request_has_root(engine, "Compute energy without taking the square root.")


@pytest.mark.parametrize(
    "words",
    [
        "Sum bid depth instead of the square root of bid depth.",
        "The previous example mentions the square root of bid depth. Sum bid depth only.",
        'The note says "take the square root of bid depth." Sum bid depth only.',
        "biddepth의 제곱근 말고 biddepth의 합계를 내 주세요.",
        "biddepthの平方根ではなくbiddepthを合計してください。",
    ],
)
def test_current_requested_arithmetic_overrides_an_earlier_root(words):
    from core.query.intent import IntentError

    prior = "Compute the square root of bid depth."
    writer = Model(
        QuerySpec.model_validate(
            {
                "answerable": True,
                "measures": [
                    {
                        "table": "c.books",
                        "label": "Bid depth",
                        "aggregation": "sum",
                        "expression": {
                            "sqrt": {"column": {"table": "c.books", "column": "biddepth"}}
                        },
                    }
                ],
            }
        )
    )
    assert not request_has_root("llm", words)
    if "example" not in words and "note" not in words:
        assert not request_has_root("llm", prior, [{"meaning": words}])
    with pytest.raises(IntentError):
        spec_engine("llm", client=writer, model_id="fixed").author(SpecRequest(words, KNOWN, TODAY))


def test_document_name_and_its_formula_must_both_be_current_and_unambiguous():
    shot = KNOWN.model_copy()
    root = _doc("Depth Figure", r"Depth Figure = \sqrt{biddepth}")
    shot._document_definitions = for_questions(shot, [formulas(shot, root)])
    assert request_has_root("llm", "Compare the Depth Figure.", snapshot=shot)
    assert request_has_root("llm", "Compare totals.", [{"meaning": "Use Depth Figure."}], shot)
    assert not request_has_root("llm", "Compare total orders.", snapshot=shot)
    assert not request_has_root("llm", "Compare the Depth Figure.")
    conflicting = _doc("Depth Figure", "Depth Figure = askdepth * 9")
    conflicting.document_id = "other"
    shot._document_definitions = for_questions(
        shot, [formulas(shot, x) for x in [root, conflicting]]
    )
    assert not request_has_root("llm", "Compare the Depth Figure.", snapshot=shot)


def test_interpreted_definition_is_not_the_persons_own_square_root_instruction():
    from core.query.told_parts import beside

    paraphrase = beside(
        "The calculation uses the square root of each reading.", "Use each reading as recorded."
    )
    assert not request_has_root("llm", "Compare totals.", [{"meaning": paraphrase}])
    reply = beside("Compute the stated quantity.", "Use the square root of each reading.")
    assert request_has_root("llm", "Compare totals.", [{"meaning": reply}])


def test_authoring_a_hidden_op_is_rejected_and_legacy_storage_is_readable():
    root = {"sqrt": {"number": 9}}
    with pytest.raises(ValidationError):
        Expression.model_validate(root, context={"allow_row_sqrt": False})
    assert Expression.model_validate(root).sqrt.number == 9
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [
                {"table": "c.books", "label": "Depth", "aggregation": "sum", "expression": root}
            ],
        }
    )
    with following(PreviousAnswer("Depth", "queryspec", "", spec=spec)):
        assert square_root_for(KNOWN, "From that list, keep groups over 5.", None)
        assert not square_root_for(KNOWN, "How many new books arrived?", None)
