"""A condition the question states by a number and a comparison that the spec holds
nowhere is sent back once, told which; one it holds, or said another way, is not. Which
words are such a condition is the writer's list (QuerySpec.stated), checked against the
question's words (2026-12-03, hardcoding audit A31: no list of units or comparisons is
matched; the test of that list is gone with it)."""

import sys
from datetime import date
from pathlib import Path

from core.query.answer import answer
from core.query.condition_coverage import dropped, stated
from core.query.spec import Condition, Stated

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT, FakeModel, by_country, result_rows, told

FIVE = [Stated(kind="number", quote="5건 이상", value=5)]


def test_the_conditions_said_by_a_number_are_the_writer_s_list_of_the_question_s_words():
    question = "30레벨 이상이고 크리스탈 5만 개 이상, 14일 이상 미접속, 1,200원 미만"
    listed = [
        Stated(kind="number", quote="30레벨 이상", value=30),
        Stated(kind="number", quote="크리스탈 5만 개 이상", value=50_000),
        Stated(kind="number", quote="14일 이상 미접속", value=14),
        Stated(kind="number", quote="1,200원 미만", value=1_200),
        # Words the question does not say, a number without its value, another kind.
        Stated(kind="number", quote="100명 이상", value=100),
        Stated(kind="number", quote="30레벨 이상"),
        Stated(kind="period", quote="14일"),
    ]
    spec = by_country(stated=listed)
    assert [value for _, value in stated(question, spec)] == [30, 50_000, 14, 1_200]


def test_a_condition_the_spec_holds_anywhere_is_not_dropped():
    held = by_country(
        filters=[Condition(table="dw.sales", column="server_cd", op="=", value="5")], stated=FIVE
    )
    assert dropped("국가별 매출, 결제 5건 이상", held) == []
    assert dropped("국가별 매출, 결제 5건 이상", by_country(stated=FIVE)) == ["5건 이상"]
    # The list of what the question states holds none of its numbers for the spec.
    assert dropped("국가별 매출, 결제 5건 이상", by_country()) == []
    # A spec answering nothing holds no condition to check.
    assert dropped("결제 5건 이상", by_country(answerable=False, reason="없음", stated=FIVE)) == []


def test_a_spec_that_dropped_a_stated_condition_is_sent_back_once_told_which():
    good = by_country(
        filters=[Condition(table="dw.sales", column="server_cd", op="=", value="5")], stated=FIVE
    ).model_dump(mode="json")
    bad = by_country(stated=FIVE).model_dump(mode="json")

    class Model(FakeModel):
        def converse(self, **request):
            self.spec = bad if not self.calls else good
            return super().converse(**request)

    model = Model(bad)
    result = answer(
        "국가별 매출, 결제 5건 이상",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 24),
    )
    assert result.status == "answered" and len(model.calls) == 2
    assert "'5건 이상'" in told(model.calls[1])


def test_read_so_again_the_spec_goes_on_as_read():
    model = FakeModel(by_country(stated=FIVE).model_dump(mode="json"))
    result = answer(
        "국가별 매출, 결제 5건 이상",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 24),
    )
    assert result.status == "answered" and len(model.calls) == 2
