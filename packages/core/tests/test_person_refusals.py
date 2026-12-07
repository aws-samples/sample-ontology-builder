"""A refusal is said to the person as the screen says it, in the reader's language
(refusals.SAID, the one catalogue the web's locales import): every code in Korean, English
and Japanese with the same placeholders, Korean's KO's words but where the model was to
mend them (refusals.PERSON: no spec field, operator or id)."""

import re
import sys
from datetime import date
from pathlib import Path

from core.query.answer import answer
from core.query.refusals import KO, LANGUAGES, PERSON, SAID, to_person

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT, FakeModel, by_country, result_rows

ROOT = Path(__file__).resolve().parents[3]
FIELDS = re.compile(
    r"\b(reading|rows_in|subject|per|period_relative|RelativePeriod|records_from|time_grain|"
    r"answerable|from_day|divide_by|via|window|gap|bins|top_share|period_shift|ranked_by|"
    r"having|anchor_pick|over|of|op|join)\b|I17|D11"
)
HANGUL = re.compile("[가-힣]")


def names(text: str) -> set[str]:
    """A KO text's placeholders ({name}, {name!r})."""
    return set(re.findall(r"\{(\w+)(?:![ars])?\}", text))


def said_names(text: str) -> set[str]:
    return set(re.findall(r"\{\{(\w+)\}\}", text))


def test_every_code_is_said_in_every_language_by_the_values_the_refusal_carries():
    assert set(LANGUAGES) == {"ko", "en", "ja"}
    for language in LANGUAGES:
        assert set(SAID[language]) == set(KO), language
    for code, text in KO.items():
        carried = said_names(SAID["ko"][code])
        assert carried <= names(text), code
        for language in LANGUAGES:
            said = SAID[language][code]
            assert said_names(said) == carried, (language, code)
            # i18next's placeholders only: a {name} left of str.format the screen shows as is.
            assert not re.search(r"(?<!\{)\{\w+(?:![ars])?\}(?!\})", said), (language, code)


def test_korean_says_ko_but_where_the_person_s_words_are_its_own():
    assert set(KO) >= PERSON
    for code, text in KO.items():
        if code in PERSON:
            bare = re.sub(r"\{\{\w+\}\}", "", SAID["ko"][code])
            assert not FIELDS.search(bare), code
            assert SAID["ko"][code] != re.sub(r"\{(\w+)(?:![ars])?\}", r"{{\1}}", text), code
        else:
            assert SAID["ko"][code] == re.sub(r"\{(\w+)(?:![ars])?\}", r"{{\1}}", text), code


def test_the_screen_reads_the_same_catalogue():
    for language in LANGUAGES:
        module = ROOT / f"packages/apps/web/src/i18n/locales/{language}/refusals.ts"
        assert f"core/query/refusal_texts/{language}.json'" in module.read_text(), language


def test_a_refusal_is_said_with_its_values_or_not_at_all():
    params = {"measure": "Revenue", "hint": ""}
    assert to_person("measure.incomplete", params, "en") == (
        "Revenue: what to count and how could not be decided, so it was not calculated."
    )
    assert to_person("measure.incomplete", params, "ja") is not None
    assert to_person("measure.incomplete", params) == to_person("measure.incomplete", params, "ko")
    # A value its words need missing, or no such code: the answer keeps its own words.
    assert to_person("measure.incomplete", {"measure": "Revenue"}, "en") is None
    assert to_person("service.scope_mismatch", {}, "en") is None
    # Korean: only the person's own words; KO's are the answer's message already, with what
    # a path added to them.
    assert to_person("answer.nothing", {}, "en") == SAID["en"]["answer.nothing"]
    assert to_person("answer.nothing", {}, "ko") is None
    # A language with no catalogue: Korean's.
    assert to_person("answer.nothing", {}, "fr") is None
    assert to_person("measure.incomplete", params, "fr") == to_person(
        "measure.incomplete", params, "ko"
    )


def _refused(question: str, **options):
    bad = {**by_country().model_dump(mode="json"), "measures": [{"label": "매출"}]}
    result = answer(
        question,
        SNAPSHOT,
        client=FakeModel(bad),
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 24),
        **options,
    )
    assert result.status != "answered" and result.refusal is not None
    assert result.refusal.code == "measure.incomplete"
    return result


def test_a_refusal_no_reading_mended_is_said_in_the_person_s_words():
    result = _refused("국가별 매출")
    assert result.message == to_person("measure.incomplete", result.refusal.params, "ko")
    assert "metric에" not in result.message and "table에" not in result.message


def test_a_refusal_is_said_in_the_question_s_language():
    result = _refused("Revenue by country")
    assert result.message == to_person("measure.incomplete", result.refusal.params, "en")
    assert "could not be decided" in result.message
    # The code and its values stay as they were: the screen says them in its own language.
    assert result.refusal.params["measure"] == "매출"


def test_a_refusal_is_said_in_the_language_the_asker_selected():
    result = _refused("Revenue by country", response_language="ja")
    assert result.message == to_person("measure.incomplete", result.refusal.params, "ja")
    assert not HANGUL.search(result.message.replace("매출", ""))


def _sensed(language: str):
    """Revenue as a day's state, of namesakes counting what happened and a total to date,
    read by a reader of `language`."""
    from test_query_semantics import FEB_TO_APR, PAY, PAY_METRICS, snapshot

    from core.query.asked_words import READER
    from core.query.settle import by_sense
    from core.query.spec import Measure, QuerySpec

    event = [
        m.model_copy(update={"time_semantics": "event"}) if m.id == "dw.pay.revenue" else m
        for m in PAY_METRICS
    ]
    total = PAY_METRICS[1].model_copy(
        update={"id": "dw.pay.revenue_total", "name": "total", "time_semantics": "cumulative"}
    )
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.pay.revenue", label="매출")],
        period=FEB_TO_APR,
        time_sense="day_state",
    )
    token = READER.set(language)
    try:
        return by_sense(snapshot([PAY], metrics=[*event, total]), spec)
    finally:
        READER.reset(token)


def test_a_sense_refused_before_the_plan_is_said_in_the_reader_s_language():
    """A sense of time no figure of the question has is refused before the plan
    (settle.by_sense) as every refusal is: coded, said in the reader's language, its
    semantics in the reader's words; the answer's Korean words as they were. They were
    Korean whatever the question's (BIRD-Interact s2, 2026-12-07: an English conversation
    ended in a Korean refusal)."""
    ko, en, ja = (_sensed(language) for language in LANGUAGES)
    assert {r.code for r in (ko, en, ja)} == {"metric.sense_missing"}
    korean = (
        "매출: 그날 상태 기준으로 센 지표가 없습니다(기간 내 발생, 그날까지 누적 기준만 있습니다)."
    )
    assert ko.refused == en.refused == ja.refused == korean
    assert ko.params == {
        "metric": "매출",
        "sense": "그날 상태",
        "have": "기간 내 발생, 그날까지 누적",
    }
    assert to_person(en.code, en.params, "en") == (
        "매출: no metric counts it as the state on the day (only as what happened in the "
        "period and the total up to the day)."
    )
    assert to_person(ja.code, ja.params, "ja") == (
        "매출: その日の状態の基準で数えた指標がありません"
        "（期間内の発生、その日までの累計の基準のみです）。"  # noqa: RUF001
    )


def _day_state(question: str, quote: str):
    from test_query_semantics import FEB_TO_APR, PAYING

    from core.query.spec import Measure, QuerySpec

    # (the largest payment: no metric of it, a figure of the table's own)
    largest = Measure(table="dw.pay", column="amt", aggregation="max", label="Largest")
    period = FEB_TO_APR.model_copy(update={"quote": quote})
    spec = QuerySpec(answerable=True, measures=[largest], period=period, time_sense="day_state")
    return answer(
        question,
        PAYING,
        client=FakeModel(spec.model_dump(mode="json")),
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 27),
    )


def test_an_answer_refused_for_its_sense_of_time_carries_the_refusal():
    found = _day_state(
        "Largest payment as of the day, February to April 2026", "February to April 2026"
    )
    assert found.status == "not_answerable" and found.refusal is not None
    assert found.refusal.code == "sense.event_period"
    assert found.refusal.params == {"measure": "Largest", "sense": "the state on the day"}
    assert found.message == (
        "Largest: a value of a table of events counts only what happened in the period; no "
        "metric counts it as the state on the day."
    )
    korean = _day_state("2026년 2월부터 4월까지 그날 기준 가장 큰 결제", "2026년 2월부터 4월까지")
    assert korean.refusal is not None and korean.refusal.code == "sense.event_period"
    assert korean.message == (
        "Largest: 일어난 일을 담은 표의 값이라 기간 동안 일어난 것으로만 셉니다. 그날 상태 "
        "기준으로 센 지표는 없습니다."
    )
