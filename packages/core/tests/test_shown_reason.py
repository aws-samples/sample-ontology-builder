"""The spec's reason as a person reads it (shown_reason): the spec's words out, the
catalog's names as their labels, the days a relative period resolved to said."""

from datetime import UTC, date, datetime

import pytest

from knoria_core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from knoria_core.query.intent import PAYLOAD_KEYS, question_payload
from knoria_core.query.shown_reason import _TOKEN, shown_reason, spec_words
from knoria_core.query.spec import QuerySpec

SALES = TableKnowledge(
    id="dw.shop_orders",
    source_id="s1",
    database="dw",
    name="shop_orders",
    label="주문내역",
    role="event",
    columns=[
        ColumnKnowledge(name="game_id", type="string", label="게임"),
        ColumnKnowledge(name="net_revenue", type="double", label="VAT 제외 매출액"),
        ColumnKnowledge(name="reason", type="string", label="환불 사유"),
        ColumnKnowledge(name="base_dt", type="date", label="기준일"),
    ],
    latest_partition={"base_dt": "2026-07-29"},
)
REVENUE = MetricKnowledge(
    id="dw.shop_orders.revenue",
    name="revenue",
    label="총 매출액",
    table="dw.shop_orders",
    aggregation="sum",
    target_column="net_revenue",
    time_column="base_dt",
)
SNAPSHOT = KnowledgeSnapshot(
    project_id="p",
    version=1,
    created_at=datetime.now(UTC),
    analysis_runs=[],
    tables=[SALES],
    joins=[],
    code_domains=[],
    concepts=[],
    metrics=[REVENUE],
)


def spec(**over) -> QuerySpec:
    return QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [{"metric": REVENUE.id, "label": "매출"}],
            "reason": "",
            **over,
        }
    )


def shown(reason: str, **over) -> str:
    return shown_reason(reason, spec(**over), SNAPSHOT)


def test_the_catalog_s_names_are_their_labels_and_a_gloss_of_code_goes():
    assert (
        shown("주문내역(shop_orders, event 테이블)에서 game_id별로 revenue를 집계했습니다.")
        == "주문내역(event 테이블)에서 게임별로 총 매출액를 집계했습니다."
    )
    # A gloss that is only code goes; a label beside its own gloss says it once.
    assert shown("환불 사유(reason)별로 셌습니다.") == "환불 사유별로 셌습니다."
    assert (
        shown("net_revenue(VAT 제외 매출액)로 조회했습니다.") == "VAT 제외 매출액로 조회했습니다."
    )
    assert shown("1일 뒤(after=1, grain=day) 같은 테이블에 결제가 있는 유저입니다.") == (
        "1일 뒤 같은 테이블에 결제가 있는 유저입니다."
    )
    # Words in parentheses are the model's own and stay.
    assert shown("기간이 없어 전체(최신 데이터 기준)로 셌습니다.") == (
        "기간이 없어 전체(최신 데이터 기준)로 셌습니다."
    )


def test_a_relative_period_is_its_days_and_the_data_s_last_day_is_said():
    period = {"start": "2026-07-28", "end": "2026-07-28"}
    assert (
        shown("'어제'는 period_relative(yesterday)로 해석했습니다.", period=period)
        == "'어제'는 2026-07-28로 해석했습니다."
    )
    weeks = {"start": "2026-07-16", "end": "2026-07-29"}
    assert shown("최근 2주는 last_n_days(n=14)로 해석했습니다.", period=weeks) == (
        "최근 2주는 2026-07-16~2026-07-29로 해석했습니다."
    )
    assert shown("data_until은 2024-11-26.") == "데이터가 있는 마지막 날은 2024-11-26."
    assert shown("데이터는 data_until(2026-07-29)까지입니다.") == (
        "데이터는 데이터가 있는 마지막 날(2026-07-29)까지입니다."
    )


def test_a_sentence_still_naming_the_spec_s_fields_goes_whole():
    assert (
        shown("매출을 일별로 집계했습니다. 순위 3~5위는 offset=2, top.n=3으로 표현했습니다.")
        == "매출을 일별로 집계했습니다."
    )
    assert shown("누적 합계를 derive로 구함. 기간은 전체입니다.") == "기간은 전체입니다."
    # What an outer query names its inner columns by is the spec's too.
    assert shown("국가(d1)로 묶었습니다.") == "국가로 묶었습니다."
    # The data's codes stay: they are what the person knows the data by.
    assert shown("'첫 게임'는 game_id=GAME_A로 보았습니다.") == (
        "'첫 게임'는 게임=GAME_A로 보았습니다."
    )


@pytest.mark.parametrize("word", sorted(spec_words()))
def test_no_field_of_the_spec_is_ever_shown(word):
    # Every field, a new one too: walked from the models, never listed.
    said = shown(f"매출을 셌습니다. 이것은 {word}로 표현했습니다. 또 ({word}) 기준입니다.")
    assert word not in _TOKEN.findall(said)
    assert said.startswith("매출을 셌습니다.")


def test_english_words_that_are_also_field_names_stay_words():
    assert shown("Counted the revenue by day, top of the list first.") == (
        "Counted the 총 매출액 by day, top of the list first."
    )
    assert shown(
        "Read as period_relative(yesterday).", period={"start": "2026-07-28", "end": "2026-07-28"}
    ) == ("Read as 2026-07-28.")


def test_the_question_is_sent_with_the_names_the_reason_may_say():
    payload = question_payload("q", SNAPSHOT, date(2026, 7, 30), [{"term": "a", "meaning": "b"}])
    assert set(payload) <= set(PAYLOAD_KEYS)
    assert {"today", "question", "data_until", "answered"} <= set(payload)
