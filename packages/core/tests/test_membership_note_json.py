"""Membership count notes keep exact BIGINT digits across the JSON boundary."""

import json

import pytest
from test_plan_membership import TODAY, asked, world

from core.query.answer import Answer
from core.query.plan import answer_rows, compile_plan
from core.query.spec import Top


@pytest.mark.parametrize("count", [0, 1, 9_007_199_254_740_993, 9_223_372_036_854_775_807])
@pytest.mark.parametrize("from_query", [int, str])
def test_unclassified_note_count_is_exact_decimal_text_in_answer_json(count, from_query):
    compiled = compile_plan(world(), asked(top=Top(n=1)), today_is=TODAY)
    actual, notes = answer_rows(compiled, [["a", "3", from_query(count)]])
    answer = Answer(
        question="synthetic membership count",
        status="answered",
        knowledge_version=1,
        columns=["category", "facts"],
        rows=actual,
        notes=notes,
    )
    response = json.loads(answer.model_dump_json())
    [serialized] = [item for item in response["notes"] if item["code"] == "membership.unclassified"]
    assert type(serialized["params"]["count"]) is str
    assert serialized["params"]["count"] == str(count)
    assert str(count) in serialized["text"]
    assert response["rows"] == [["a", "3"]]
    restored = Answer.model_validate_json(answer.model_dump_json())
    assert restored.notes[0].params["count"] == str(count)


def test_empty_membership_population_serializes_its_zero_count_as_text_too():
    compiled = compile_plan(world(), asked(), today_is=TODAY)
    actual, notes = answer_rows(compiled, [])
    assert actual == []
    [note] = [item for item in notes if item.code == "membership.unclassified"]
    assert json.loads(note.model_dump_json())["params"]["count"] == "0"


@pytest.mark.parametrize("bad_count", [True, False, 1.5, None, "1.5", "not-an-integer", -1, "-1"])
def test_invalid_unclassified_count_raises_a_structured_plan_bug(bad_count):
    """Execution metadata must not become a rounded count or an unstructured error."""
    from core.query.plan import PlanBug

    compiled = compile_plan(world(), asked(), today_is=TODAY)
    with pytest.raises(PlanBug) as error:
        answer_rows(compiled, [["a", "3", bad_count]])
    assert error.value.code == "bug.output_type"
