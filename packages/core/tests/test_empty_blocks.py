"""No request a question path sends the model holds an empty text block: Bedrock refuses
the whole request (ValidationException: text content blocks must be non-empty), and a
real question failed so on the SQL the model writes (2026-09-30)."""

import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.query.context import EmptyBlock, converse_within
from knoria_core.query.direct import answer_directly

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT, FakeModel


@pytest.mark.parametrize("empty", ["", "  \n "])
def test_a_request_with_an_empty_text_block_is_refused_before_it_is_sent(empty):
    model = FakeModel({})
    messages = [
        {"role": "user", "content": [{"text": "7월 매출"}]},
        {"role": "assistant", "content": [{"text": empty}]},
    ]
    with pytest.raises(EmptyBlock, match=r"model\.empty_block.*2번째 메시지\(assistant\)"):
        converse_within(model, "direct", modelId="m", messages=messages)
    assert model.calls == []


def test_sql_the_model_says_answers_but_leaves_empty_is_not_answerable_and_not_asked_again():
    model = FakeModel({"answerable": True, "sql": "  ", "reason": "두 질문을 한 SQL로 쓰지 못함"})

    def run(table, sql):
        raise AssertionError("nothing to run")

    got = answer_directly(
        "매출과 결제 유저 수를 각각",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=run,
        today=date(2026, 9, 30),
    )
    assert got.status == "not_answerable"
    assert got.message == "두 질문을 한 SQL로 쓰지 못함"
    assert len(model.calls) == 1  # never written again over an empty SQL


def test_an_empty_sql_with_no_reason_says_its_code():
    model = FakeModel({"answerable": True, "sql": ""})
    got = answer_directly(
        "매출",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=lambda *_: None,
        today=date(2026, 9, 30),
    )
    assert got.status == "not_answerable" and "[direct.empty_sql]" in got.message
