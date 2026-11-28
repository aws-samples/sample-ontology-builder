"""A refusal the model was to mend, none of its readings mending it, is said to the person
in their words (refusals.PERSON): no spec field, operator or id; the screen says the same."""

import re
import sys
from datetime import date
from pathlib import Path

from core.query.answer import answer
from core.query.refusals import KO, PERSON, to_person

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT, FakeModel, by_country, result_rows

ROOT = Path(__file__).resolve().parents[3]
FIELDS = re.compile(
    r"\b(reading|rows_in|subject|per|period_relative|RelativePeriod|records_from|time_grain|"
    r"answerable|from_day|divide_by|via|window|gap|bins|top_share|period_shift|ranked_by|"
    r"having|anchor_pick|over|of|op|join)\b|I17|D11"
)


def names(text: str) -> set[str]:
    return set(re.findall(r"\{(\w+)(?:![ars])?\}", text))


def test_a_person_s_refusal_names_no_spec_field_and_only_values_the_refusal_carries():
    for code, text in PERSON.items():
        bare = re.sub(r"\{\w+\}", "", text)
        assert not FIELDS.search(bare), code
        assert names(text) <= names(KO[code]), code


def test_the_screen_says_a_person_s_refusal_as_the_answer_does():
    web = (ROOT / "packages/apps/web/src/i18n/locales/ko/refusals.ts").read_text()
    for code, text in PERSON.items():
        entry = r"\n  '" + re.escape(code) + r"':\s*(['\"])((?:\\.|(?!\1).)*)\1,"
        said = re.search(entry, web, re.S)
        assert said is not None, code
        assert said.group(2).replace("\\'", "'") == re.sub(r"\{(\w+)\}", r"{{\1}}", text), code


def test_a_refusal_no_reading_mended_is_said_in_the_person_s_words():
    bad = {**by_country().model_dump(mode="json"), "measures": [{"label": "매출"}]}
    result = answer(
        "국가별 매출",
        SNAPSHOT,
        client=FakeModel(bad),
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 24),
    )
    assert result.status != "answered" and result.refusal is not None
    assert result.refusal.code == "measure.incomplete"
    assert result.message == to_person("measure.incomplete", result.refusal.params)
    assert "metric에" not in result.message and "table에" not in result.message
