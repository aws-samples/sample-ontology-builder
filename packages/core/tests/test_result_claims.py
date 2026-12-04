"""An answer's words about its own rows are held to them (query/result_claims.py), and a
recount's answer says only its own days (answer._off_the_days). Synthetic. What the words
claim is given as the fake model returns it (said.py): the words are never read for it."""

from datetime import date

from core.query.result_claims import held_to_rows
from core.query.said import Said


def said(kind, quote, value=""):
    return [Said(kind=kind, quote=quote, value=value)]


NAMES = [["Varsity Sport Co."], ["Vision Cycles, Inc."], ["Wood Fitness"]]
REPEATS = (
    "품질 이슈 건 정의를 구매 주문 상세 행에 적용했습니다. "
    "공급업체는 품목마다 한 번씩 나오므로 같은 이름이 반복될 수 있습니다. 정의는 미승인입니다."
)


def test_a_may_repeat_clause_beside_distinct_rows_is_dropped():
    repeat = said("rows_repeat", "같은 이름이 반복될 수 있습니다")
    kept = held_to_rows(REPEATS, repeat, NAMES)
    assert "반복될 수" not in kept
    assert kept.startswith("품질 이슈 건 정의를") and kept.endswith("정의는 미승인입니다.")
    # Rows that do repeat keep it; and words no claim quotes stay.
    assert held_to_rows(REPEATS, repeat, [*NAMES, ["Wood Fitness"]]) == REPEATS
    assert held_to_rows(REPEATS, [], NAMES) == REPEATS
    english = "Vendors may repeat once per line."
    assert held_to_rows(english, said("rows_repeat", english), NAMES) == ""


def test_a_distinct_claim_beside_repeated_rows_and_a_wrong_row_count_are_dropped():
    text = "공급업체 이름을 중복 없이 반환합니다. 기간은 2분기입니다."
    distinct = said("rows_distinct", "공급업체 이름을 중복 없이 반환합니다")
    assert held_to_rows(text, distinct, NAMES) == text
    assert held_to_rows(text, distinct, [*NAMES, ["Wood Fitness"]]) == "기간은 2분기입니다."
    counted = "결과는 40개 행입니다. 기간은 2분기입니다."
    forty = said("row_count", "결과는 40개 행입니다", "40")
    assert held_to_rows(counted, forty, NAMES) == "기간은 2분기입니다."
    three = "결과는 3개 행입니다."
    assert held_to_rows(three, said("row_count", three, "3"), NAMES) == three
    # Rows cut at a limit: their number is not the result's; the total counted is.
    assert held_to_rows(counted, forty, NAMES, whole=False) == counted
    assert held_to_rows(counted, forty, NAMES, whole=False, total=40) == counted
    assert held_to_rows(counted, forty, NAMES, whole=False, total=52) == "기간은 2분기입니다."
    # The rows shown said as the count: the total counted written in, or none known.
    shown = said("row_count", three, "3")
    assert held_to_rows(three, shown, NAMES, whole=False, total=1204) == "결과는 1,204개 행입니다."
    assert held_to_rows(three, shown, NAMES, whole=False) == ""
    # A figure's total in a breakdown is no count of rows: its writer claims none.
    total = "총 1,234,082건을 카테고리별로 나눴습니다."
    assert held_to_rows(total, [], NAMES) == total
    # A claimed number its quote does not say is no claim.
    assert held_to_rows(counted, said("row_count", "결과는 40개 행입니다", "7"), NAMES) == counted


def test_a_recounts_reason_keeps_only_sentences_of_its_own_days():
    from core.query.answer import _off_the_days, _Recount
    from core.query.notes import note

    counted = _Recount(
        note=note("text", text=""), basis=note("text", text=""), sql="", read=None,
        columns=[], column_types=[], rows=[], start=date(2025, 3, 22), end=date(2025, 9, 21),
    )  # fmt: skip
    reason = (
        "'활성 공급사' 정의에 따라 활성 여부=true인 업체를 셉니다. "
        "최근 6개월(오늘 2026-10-22 기준) 동안 주문이 있는 업체입니다. "
        "데이터가 2025-10-21까지라 0으로 나올 수 있습니다. 오늘 기준으로는 비어 있을 수 있습니다."
    )
    # The days outside the recount's are measured; the first reading's outcome is said.
    outcome = said("first_reading", "오늘 기준으로는 비어 있을 수 있습니다")
    assert (
        _off_the_days(reason, outcome, counted)
        == "'활성 공급사' 정의에 따라 활성 여부=true인 업체를 셉니다."
    )
