"""A condition the question states by a number and a comparison that the spec holds
nowhere is sent back once, told which; one it holds, or said another way, is not."""

import sys
from datetime import date
from pathlib import Path

from core.query.answer import answer
from core.query.condition_coverage import dropped, stated
from core.query.spec import Condition

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT, FakeModel, by_country, result_rows, told


def test_the_conditions_said_by_a_number_and_a_comparison_are_read_with_their_units():
    question = "30레벨 이상이고 크리스탈 5만 개 이상, 14일 이상 미접속, 1,200원 미만"
    assert [value for _, value in stated(question)] == [30, 50_000, 14, 1_200]
    # Dates, periods and a top N are not conditions read here.
    assert stated("2026년 6월 1일~7일 상위 5개, 최근 2주") == []


def test_a_condition_the_spec_holds_anywhere_is_not_dropped():
    held = by_country(filters=[Condition(table="dw.sales", column="server_cd", op="=", value="5")])
    assert dropped("국가별 매출, 결제 5건 이상", held) == []
    assert dropped("국가별 매출, 결제 5건 이상", by_country()) == ["5건 이상"]
    # A spec answering nothing holds no condition to check.
    assert dropped("결제 5건 이상", by_country(answerable=False, reason="없음")) == []


def test_a_spec_that_dropped_a_stated_condition_is_sent_back_once_told_which():
    good = by_country(
        filters=[Condition(table="dw.sales", column="server_cd", op="=", value="5")]
    ).model_dump(mode="json")
    bad = by_country().model_dump(mode="json")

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
    model = FakeModel(by_country().model_dump(mode="json"))
    result = answer(
        "국가별 매출, 결제 5건 이상",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 24),
    )
    assert result.status == "answered" and len(model.calls) == 2
