"""The spec's reason as a person reads it (shown_reason): the spec's words out, the
catalog's names as their labels, the days a relative period resolved to said. And its
question back (shown_clarification): every table and column named by its label."""

from datetime import UTC, date, datetime

import pytest

from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermRef,
)
from core.query.intent import PAYLOAD_KEYS, question_payload
from core.query.notes import MOST_SHOWN
from core.query.shown_reason import _TOKEN, shown_clarification, shown_reason, spec_words
from core.query.spec import Clarification, Option, QuerySpec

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


@pytest.mark.parametrize(
    ("reason", "said"),
    [
        # What a function is given is the formula itself, its columns by their labels.
        (
            "환불률은 환불 건수 / max(1, net_revenue/365)입니다.",
            "환불률은 환불 건수 / max(1, VAT 제외 매출액/365)입니다.",
        ),
        (
            "환불 건수를 MAX(1, net_revenue)로 나눴습니다.",
            "환불 건수를 MAX(1, VAT 제외 매출액)로 나눴습니다.",
        ),
        ("sum(net_revenue)를 셌습니다.", "sum(VAT 제외 매출액)를 셌습니다."),
        # A name in letters of its own with its column beside it, or a spec's word in one.
        ("NR(net_revenue)을 더했습니다.", "NR을 더했습니다."),
        ("게임별 round(over)한 값입니다.", "게임별 round한 값입니다."),
        ("max (net_revenue) 기준입니다.", "max 기준입니다."),
    ],
)
def test_what_a_function_is_given_is_no_gloss(reason, said):
    assert shown_reason(reason, spec(), SNAPSHOT) == said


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


def test_only_the_sentence_goes_where_none_has_a_space_after_it():
    """Japanese and Chinese write none: the whole explanation went for one word of the spec."""
    said = "売上は日ごとに集計しました。順位は offset=2 で表しました。期間は全体です。"
    assert shown(said) == "売上は日ごとに集計しました。期間は全体です。"
    assert shown("매출을 셌습니다.누적은 derive로 구했습니다.") == "매출을 셌습니다."


def test_a_name_of_several_words_is_the_catalog_s_and_none_of_the_spec_s():
    """ "Invoice count" is a metric's name, though count is one of the spec's words."""
    from core.knowledge.model import TextForm

    def form(label):
        return TextForm(label=label, origin="generated", basis="b")

    sums = {"ja": form("請求書の件数"), "ko": form("청구서 수")}
    column = SALES.columns[1].model_copy(update={"label": "Filters used", "i18n": {}})
    table = SALES.model_copy(update={"label": "Orders", "columns": [column], "i18n": {}})
    metric = REVENUE.model_copy(update={"label": "Invoice count", "i18n": sums})
    known = SNAPSHOT.model_copy(
        update={"base_language": "en", "tables": [table], "metrics": [metric]}
    )
    for text, wanted in (
        (
            "指標「Invoice count」を使いました。CRN は含めていません。",
            "指標「請求書の件数」を使いました。CRN は含めていません。",
        ),
        ("청구서 수(invoice count)를 셌습니다.", "청구서 수를 셌습니다."),
        ("The invoice count of July.", "The invoice count of July."),
        # One of no name in the reader's language is said as it is written, not as it is stored.
        ("Filters used로 나눴습니다. count로 셌습니다.", "Filters used로 나눴습니다."),
        # Other words that hold the name's are not the name.
        ("Invoice counts로 셌습니다. 끝입니다.", "Invoice counts로 셌습니다. 끝입니다."),
    ):
        assert shown_reason(text, spec(), known) == wanted
    # A name that two things have says neither of them by its own.
    other = metric.model_copy(update={"id": "m2", "name": "docs", "i18n": {"ko": form("문서 수")}})
    both = known.model_copy(update={"metrics": [metric, other]})
    assert shown_reason("Invoice count를 셌습니다.", spec(), both) == "Invoice count를 셌습니다."


@pytest.mark.parametrize(
    "text, wanted",
    [
        # A table `lot` and a column `sold` are plain words of English too.
        ("Each lot is sold once.", "Each lot is sold once."),
        ("A fee (minimum of 12 per lot) is due.", "A fee (minimum of 12 per lot) is due."),
        ("A fee (due by lot.day of 9:00) is due.", "A fee (due by Sale day of 9:00) is due."),
        ("Placed by day (lot.day).", "Placed by day."),
        ("Placed by day (the day a lot is sold).", "Placed by day (the day a lot is sold)."),
        # A name as it is stored, which this reader has no other for, is not shown in a gloss.
        ("Sold lots (a lot with sold_cd Y) count.", "Sold lots count."),
        ("Counted by lot.day (grain=day).", "Counted by Sale day."),
        ("It is grouped (over=lot) by day.", "It is grouped by day."),
    ],
)
def test_the_plain_words_of_an_english_sentence_are_its_own(text, wanted):
    lot = SALES.model_copy(
        update={
            "id": "dw.lot",
            "name": "lot",
            "label": "Auction lots",
            "columns": [
                ColumnKnowledge(name="day", type="date", label="Sale day"),
                ColumnKnowledge(name="sold", type="string", label="Sold flag"),
                ColumnKnowledge(name="sold_cd", type="string", label="sold_cd"),
            ],
        }
    )
    known = SNAPSHOT.model_copy(update={"base_language": "en", "tables": [lot], "metrics": []})
    assert shown_reason(text, spec(), known) == wanted


@pytest.mark.parametrize("word", sorted(spec_words()))
def test_no_field_of_the_spec_is_ever_shown(word):
    # Every field, a new one too: walked from the models, never listed.
    said = shown(f"매출을 셌습니다. 이것은 {word}로 표현했습니다. 또 ({word}) 기준입니다.")
    assert word not in _TOKEN.findall(said)
    assert said.startswith("매출을 셌습니다.")


def test_english_words_that_are_also_field_names_stay_words():
    assert shown("Counted the revenue by day, top of the list first.") == (
        "Counted the revenue by day, top of the list first."
    )
    assert shown(
        "Read as period_relative(yesterday).", period={"start": "2026-07-28", "end": "2026-07-28"}
    ) == ("Read as 2026-07-28.")


def test_the_question_is_sent_with_the_names_the_reason_may_say():
    payload = question_payload("q", SNAPSHOT, date(2026, 7, 30), [{"term": "a", "meaning": "b"}])
    assert set(payload) <= set(PAYLOAD_KEYS)
    assert {"today", "question", "data_until", "answered"} <= set(payload)


DEVICES = TableKnowledge(
    id="mdm.devices",
    source_id="s1",
    database="mdm",
    name="devices",
    label="단말",
    role="dimension",
    columns=[
        ColumnKnowledge(name="day", type="int", label="기록 일수"),
        ColumnKnowledge(name="charge_cycles", type="int", label="충전 횟수"),
        ColumnKnowledge(name="device_state", type="string", label="단말 상태"),
        ColumnKnowledge(name="screen_minutes", type="int"),
    ],
)
# A column of the same name, labelled otherwise: the name alone says neither.
BATTERY = TableKnowledge(
    id="mdm.battery_log",
    source_id="s1",
    database="mdm",
    name="battery_log",
    label="배터리 기록",
    role="event",
    columns=[ColumnKnowledge(name="charge_cycles", type="int", label="충전 사이클")],
)
DEVICE_SNAPSHOT = SNAPSHOT.model_copy(update={"tables": [DEVICES, BATTERY]})


def asked(question: str, *options: Option) -> Clarification:
    said = Clarification(term="많이 쓴", question=question, options=list(options))
    return shown_clarification(said, spec(), DEVICE_SNAPSHOT)


def column(table: str, name: str, *values: str) -> list[TermRef]:
    return [TermRef(table=table, column=name, values=list(values))]


def test_a_question_back_names_tables_and_columns_by_their_labels_never_their_ids():
    got = asked(
        "'많이 쓴'은 devices.day 기준인가요, charge_cycles 기준인가요?",
        Option(
            label="기록된 일수 (devices.day)",
            description="devices.day가 큰 단말",
            refers=column("mdm.devices", "day"),
        ),
        Option(
            label="충전 사이클 (devices.charge_cycles)",
            refers=column("mdm.devices", "charge_cycles"),
        ),
        Option(label="상태 (device_state: Removed)", refers=column("mdm.devices", "device_state")),
    )
    # A name is its label, said once beside the words that already say it.
    assert [o.label for o in got.options] == [
        "기록된 일수 (기록 일수)",
        "충전 사이클 (충전 횟수)",
        "상태 (단말 상태: Removed)",
    ]
    assert got.options[0].description == "기록 일수가 큰 단말"
    # The bare name two tables share is the one the options refer to.
    assert got.question == "'많이 쓴'은 기록 일수 기준인가요, 충전 횟수 기준인가요?"
    # What the options refer to stays as given: an answer is learned from it.
    assert got.options[0].refers == column("mdm.devices", "day")


def test_an_option_saying_only_ids_is_named_by_what_it_refers_to():
    got = asked(
        "어느 기준인가요?",
        Option(
            label="단말 상태 (device_state: Removed)", refers=column("mdm.devices", "device_state")
        ),
        Option(label="(mdm.devices.day)", refers=column("mdm.devices", "day")),
        Option(label="{}", refers=column("mdm.devices", "device_state", "Pending", "Removed")),
        Option(label="screen_minutes", refers=column("mdm.devices", "screen_minutes")),
    )
    assert [o.label for o in got.options] == [
        "단말 상태 (Removed)",  # its value is the data's own and stays
        "기록 일수",
        "단말 상태 (Pending, Removed)",  # nothing left: said by its refers
        "screen_minutes",  # no label in the catalog: its name is all there is
    ]


def test_options_that_read_the_same_are_told_apart_by_their_tables():
    got = asked(
        "어느 충전 기록인가요?",
        Option(label="충전 (charge_cycles)", refers=column("mdm.devices", "charge_cycles")),
        Option(label="충전 (charge_cycles)", refers=column("mdm.battery_log", "charge_cycles")),
    )
    assert [o.label for o in got.options] == ["충전 (충전 횟수)", "충전 (충전 사이클)"]
    alike = asked(
        "어느 쪽인가요?",
        Option(label="충전량", refers=column("mdm.devices", "charge_cycles")),
        Option(label="충전량", refers=column("mdm.battery_log", "charge_cycles")),
    )
    assert [o.label for o in alike.options] == ["충전량 (단말)", "충전량 (배터리 기록)"]


def test_words_and_codes_that_name_nothing_in_the_catalog_stay():
    got = asked(
        "Which one?",
        Option(label="Recorded days (devices.day)", refers=column("mdm.devices", "day")),
        Option(label="day count", refers=column("mdm.devices", "day")),
        Option(label="ERROR_PUSH (enroll_fail)", refers=[]),
    )
    # In English a plain word is the sentence's; a gloss of names is a gloss wherever.
    assert [o.label for o in got.options] == [
        "Recorded days (기록 일수)",
        "day count",
        "ERROR_PUSH (enroll_fail)",
    ]


def test_english_reason_does_not_reinsert_korean_catalog_labels():
    from core.knowledge.model import TextForm

    snapshot = SNAPSHOT.model_copy(deep=True)
    snapshot.metrics[0].i18n["en"] = TextForm(
        label="Revenue", description="", synonyms=[], origin="generated", basis="test"
    )
    snapshot.tables[0].columns[1].i18n["en"] = TextForm(
        label="Net revenue", description="", synonyms=[], origin="generated", basis="test"
    )
    assert (
        shown_reason("Counted revenue using net_revenue.", spec(), snapshot)
        == "Counted revenue using Net revenue."  # a plain word is the sentence's own
    )
    assert SNAPSHOT.metrics[0].label == "총 매출액"


def test_a_question_back_names_columns_in_the_readers_language():
    """Asked in English, a column the model named by its id is said by its English form;
    one with none by its catalog name: never the base language's label in an English
    sentence ("Customer's home store (매장 ID)" was)."""
    from core.knowledge.model import TextForm
    from core.query.asked_words import READER

    def form(label):
        return TextForm(label=label, origin="generated", basis="b")

    columns = [
        DEVICES.columns[0].model_copy(update={"i18n": {"en": form("Days recorded")}}),
        *DEVICES.columns[1:],
    ]
    known = DEVICE_SNAPSHOT.model_copy(
        update={"tables": [DEVICES.model_copy(update={"columns": columns}), BATTERY]}
    )
    said = Clarification(
        term="heavy",
        question="Is 'heavy use' by devices.day or by device_state?",
        options=[
            Option(label="Days on record (day)", refers=column("mdm.devices", "day")),
            Option(label="By state (device_state)", refers=column("mdm.devices", "device_state")),
        ],
    )
    reading = READER.set("en")
    try:
        got = shown_clarification(said, spec(), known)
    finally:
        READER.reset(reading)
    assert [o.label for o in got.options] == [
        "Days on record (Days recorded)",
        "By state (device_state)",
    ]
    assert "기록" not in got.question and "단말" not in got.question


# One question back asks every word the answer still needs, each with examples: its last
# point is what a cut at a reason's length lost, so the person never answered it.
POINTS = {
    "ko": (
        "{n}) '{word}'은(는) 어떻게 계산하나요? 어떤 값을 쓰고 그 값을 어떻게 합치는지, "
        "기준이 되는 수가 있으면 그 수도 함께 알려 주세요."
    ),
    "en": (
        "{n}) How is '{word}' computed? Please say which values it uses, how they are "
        "combined, and any cut-off that goes with it."
    ),
    "ja": (
        "{n}) 「{word}」はどのように計算しますか。使う値とその組み合わせ方、"
        "基準になる数があればその数も教えてください。"
    ),
}


@pytest.mark.parametrize("lang", POINTS)
def test_a_question_back_of_many_words_is_shown_whole(lang):
    words = [f"index {chr(65 + n)}" for n in range(12)]
    question = " ".join(POINTS[lang].format(n=n + 1, word=w) for n, w in enumerate(words))
    assert len(question) > 700
    assert asked(question).question == question


def test_an_options_words_are_a_line_to_pick_it_by():
    got = asked("어느 쪽인가요?", Option(label="상태", description="가" * 900))
    assert len(got.options[0].description) == 500 and got.options[0].description.endswith("…")


# What an answer says of itself, its last sentence the one that decides it: what it counted
# as 0, what the data does not hold.
SAID = {
    "ko": (
        "{word}은(는) 표에 적힌 값을 그대로 읽어 합했습니다.",
        "임차료는 자료에 없어 0으로 셌습니다.",
    ),
    "en": ("{word} is read as the table keeps it and added up.", "No rent is kept, so it is 0."),
    "ja": ("{word}は表にある値をそのまま読んで合計しました。", "賃料は資料にないため0としました。"),
}


@pytest.mark.parametrize("lang", SAID)
def test_a_reason_is_shown_to_its_last_sentence(lang):
    each, last = SAID[lang]
    reason = " ".join([*(each.format(word=f"index {n}") for n in range(1, 21)), last])
    assert 500 < len(reason) < MOST_SHOWN
    assert shown(reason) == reason


def test_a_reason_past_what_is_shown_says_it_was_cut():
    got = shown("표에 적힌 값을 읽었습니다. " * 200)
    assert len(got) == MOST_SHOWN and got.endswith("…")


def test_english_prose_with_a_local_name_still_uses_the_readers_language():
    from core.query.asked_words import READER

    dates = {"start": "2026-05-01", "end": "2026-05-31"}
    reading = READER.set("en")
    try:
        for name in ("봄", "はる"):
            text = f"The reason is unclear for {name}. The data do not show how {name} was named."
            assert shown(text, period=dates) == text
            assert shown(f"{text} Used QuerySpec.filters.", period=dates) == text
            assert shown(f"{name} was counted through data_until.") == (
                f"{name} was counted through the last day with data."
            )
    finally:
        READER.reset(reading)
