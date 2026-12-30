"""What the words above a table say of the results it may be of, part by part (caption_scope)."""

import calendar
from dataclasses import replace

import pytest

from core.query.caption_scope import (
    apart,
    comparisons,
    heading_of,
    of_others,
    phrase_in,
    rows_said,
    scope_in,
    unit_of,
)
from core.query.said_figures import Table

SQL = "SELECT k, SUM(x) FROM t WHERE r {condition} GROUP BY 1 LIMIT 1001"


def result(reference, columns, question, condition, rows=14):
    held = [[f"{columns[0]} {chr(65 + k)}", str(900 - k)] for k in range(rows)]
    return Table(
        columns,
        held,
        reference=reference,
        question=question,
        sql=SQL.format(condition=condition) if condition else "",
    )


# Two results of one breakdown, by the language of their questions.
BOTH = {
    "ko": [
        result("a", ["창고", "출고 금액"], "위험 점수가 50 미만인 건의 창고별 출고 금액", "< 50"),
        result("b", ["창고", "출고 금액"], "위험 점수가 80 이상인 건의 창고별 출고 금액", ">= 80"),
    ],
    "ja": [
        result("a", ["倉庫", "出荷金額"], "リスク点数が50以下の案件の倉庫別出荷金額", "<= 50"),
        result("b", ["倉庫", "出荷金額"], "リスク点数が80超の案件の倉庫別出荷金額", "> 80"),
    ],
    "en": [
        result("a", ["Depot", "Value"], "Value by Depot where the risk score is under 50", "< 50"),
        result("b", ["Depot", "Value"], "Value by Depot where the risk score is over 80%", "> 80"),
    ],
}


@pytest.mark.parametrize(
    ("language", "caption", "shown", "of"),
    [
        # A sign for the question's words, as the SQL compares.
        ("ko", "위험 점수 < 50", 14, ("a", False)),
        ("ko", "위험 점수 <= 50", 14, None),
        ("ko", "위험 점수 >= 80", 14, ("b", False)),
        ("ko", "위험 점수 \u2265 80", 14, ("b", False)),
        ("ko", "위험 점수 \u2267 80점", 14, ("b", False)),
        ("ko", "위험 점수 > 80", 14, None),
        ("ja", "リスク点数 <= 50", 14, ("a", False)),
        ("ja", "リスク点数 \u2264 50", 14, ("a", False)),
        ("ja", "リスク点数 \u2266 50点", 14, ("a", False)),
        ("ja", "リスク点数 < 50", 14, None),
        ("ja", "リスク点数 > 80", 14, ("b", False)),
        ("ja", "リスク点数 \uff1e \uff18\uff10", 14, ("b", False)),
        ("ja", "リスク点数 >= 80", 14, None),
        ("en", "risk score < 50", 14, ("a", False)),
        ("en", "risk score > 80%", 14, ("b", False)),
        ("en", "risk score > 80", 14, None),
        ("en", "risk score < 50%", 14, None),
        ("en", "risk score < -50", 14, None),
        ("en", "risk score < 50 80", 14, None),
        ("en", "0 < risk score < 50", 14, None),
        ("en", "< 50", 14, None),
        ("en", "risk 2 < 50", 14, None),
        ("en", "Value < 50", 14, None),
        ("en", "Value is under 50", 14, None),
        # The question's own words, and what else the result bears out.
        ("ko", "위험 점수 50 미만", 14, ("a", False)),
        ("ko", "위험 점수 50점 미만", 14, ("a", False)),
        ("ko", "위험 점수 50점미만", 14, ("a", False)),
        ("ja", "リスク点数50点以下", 14, ("a", False)),
        ("ja", "リスク点数50件以下", 14, None),
        ("ko", "위험 점수 50건 미만", 14, None),
        ("ko", "위험 점수 50점", 14, None),
        ("ko", "위험 점수 < 50점", 14, ("a", False)),
        ("ko", "위험 점수 < 50건", 14, None),
        ("ko", "위험 점수 50만 미만", 14, None),
        ("ko", "위험 점수 50", 14, ("a", False)),
        ("ko", "'위험 점수' 50 미만.", 14, ("a", False)),
        # A mark nothing is known of is no question's.
        ("ko", "위험 점수 50\u2193", 14, None),
        ("ko", "위험 점수 ~50", 14, None),
        ("ko", "위험 점수 \u226e 50", 14, None),
        ("ko", "위험 점수 $50 미만", 14, None),
        ("ko", "위험 점수 - 50 미만", 14, None),
        ("ko", "위험 점수 50 미만 \u2460", 14, None),
        ("ko", "50", 14, None),
        ("ko", "50 미만 - 출고 금액", 14, ("a", False)),
        ("ko", "50 미만 - 창고별 출고 금액", 14, ("a", False)),
        ("ko", "50 미만 - 창고별 환불 금액", 14, None),
        ("ko", "50 미만 - 창고", 14, ("a", False)),
        ("ko", "50 미만 - 위험 점수가", 14, None),
        ("ko", "50 미만 - 출고 금액 순위", 14, None),
        ("ko", "50 미만 / 80 이상", 14, None),
        ("ko", "50 미만, 80 이상", 14, None),
        ("ko", "출고 금액", 14, None),
        ("ko", "", 14, None),
        ("en", "Value (risk score is under 50)", 14, ("a", False)),
        ("en", "risk score is over 80%", 14, ("b", False)),
        ("en", "risk score is over 80", 14, None),
        ("en", "Group 1: risk score is under 50", 14, ("a", False)),
        ("en", "2) risk score is under 50", 14, ("a", False)),
        ("en", "Group 3: risk score is under 50", 14, None),
        ("en", "Group 0: risk score is under 50", 14, None),
        ("en", "\u2461 risk score is under 50", 14, ("a", False)),
        # How many of its rows are shown.
        ("ko", "50 미만 (14개 중 5개)", 5, ("a", True)),
        ("ko", "50 미만 (14개 중 5개)", 6, None),
        ("ko", "50 미만 (15개 중 5개)", 5, None),
        ("ko", "50 미만 (상위 5개)", 5, None),
        ("ko", "50 미만 (14개 중 하위 5개)", 5, None),
        ("ko", "50 미만 (전체 14개 중 5개)", 5, ("a", True)),
        ("ja", "リスク点数50以下 (14件中5件)", 5, ("a", True)),
        ("ja", "リスク点数50以下 (14件中下位5件)", 5, None),
        ("ja", "リスク点数50以下 (14件の下位5件)", 5, None),
        ("ja", "リスク点数50以下 (14倉庫)", 14, ("a", False)),
        ("ko", "50 미만 (5개 창고)", 5, None),
        ("ko", "50 미만 (14개 창고)", 14, ("a", False)),
        ("ko", "50 미만 (14개 창고)", 5, ("a", False)),
        ("ko", "50 미만 (14개)", 14, None),
        ("ko", "50 미만 (14개 지점)", 14, None),
        ("ko", "50 미만 (창고 14개 환불)", 14, None),
        ("ko", "50 미만 (13개 창고)", 14, None),
        ("ko", "50 미만 (14개 중 14개)", 14, ("a", False)),
        ("ko", "50 미만 (> 14개 중 5개)", 5, None),
        ("en", "risk score is under 50 (5 of 14)", 5, ("a", True)),
        ("en", "risk score is under 50 (5 of 14) (14 Depots)", 5, ("a", True)),
        # A label only where there are as many results, and what it is of has no number.
        ("en", "3. risk score is under 50", 14, ("a", False)),
        ("en", "2 - risk score is under 50", 14, ("a", False)),
        ("en", "3 - risk score is under 50", 14, None),
        ("en", "0 - risk score is under 50", 14, None),
        ("en", "Score 1: risk score is under 50", 14, ("a", False)),
        ("en", "May 1: risk score is under 50", 14, None),
        ("en", "Q1: risk score is under 50", 14, None),
        ("ko", "기준1: 위험 점수 50 미만", 14, ("a", False)),
        ("ko", "위험 점수가 1 - 위험 점수 50 미만", 14, None),
    ],
)
def test_a_heading_is_of_the_one_result_that_bears_out_all_of_it(language, caption, shown, of):
    for tables in (BOTH[language], BOTH[language][::-1]):
        found = heading_of(caption, tables, shown)
        assert (found and (tables[found.source].reference, found.counted)) == of


def test_a_heading_is_of_no_one_where_two_results_are_not_told_apart():
    a, b = BOTH["ko"]
    caption = "위험 점수 50 미만"
    under = replace(b, question=b.question.replace("80", "50"))
    assert heading_of("위험 점수 50", [a, under], 14) is None
    assert heading_of("위험 점수 50 이상", [a, under], 14).source == 1
    assert heading_of(caption, [a, replace(b, question=a.question)], 14) is None
    assert heading_of(caption, [a, replace(b, reference="a")], 14) is None
    # No reference is none that is shared.
    unnamed = [replace(a, reference=""), replace(b, reference="")]
    assert heading_of(caption, unnamed, 14).source == 0
    # A result cut short shows no count of its rows.
    cut = [replace(a, whole=False), b]
    assert heading_of(f"{caption} (14개 창고)", cut, 14) is None
    assert heading_of(f"{caption} (14개 중 5개)", cut, 5) is None


@pytest.mark.parametrize(
    "mark", [*".,:;'\"`*#", *"\u2018\u2019\u201c\u201d\u2026", *"、。「」『』【】·・", *"()[]{}"]
)
def test_marks_around_words_say_nothing(mark):
    asked = "위험 점수가 50 미만인 건"
    assert phrase_in(f"{mark}위험{mark} 점수 {mark}50 미만{mark}", asked)
    assert phrase_in("위험 점수 50", f"위험 {mark}점수{mark} 50{mark} 미만")


def test_a_date_alone_is_a_part_of_a_heading():
    a, b = BOTH["ko"]
    dated = [replace(t, question=f"2026-11의 {t.question}") for t in (a, b)]
    assert heading_of("위험 점수 50 미만 (2026-11)", dated, 14).source == 0
    assert heading_of("위험 점수 50 미만 (2026-10)", dated, 14) is None
    # A date does not say which of two results of one month it is.
    assert heading_of("출고 금액 (2026-11)", dated, 14) is None


def test_a_part_of_a_heading_may_be_a_column_the_question_calls_otherwise():
    named = [replace(t, columns=["창고", "총액(USD)"]) for t in BOTH["ko"]]
    for title in ("50 미만 - 총액", "50 미만 - 총액(USD)", "총액: 50 미만"):
        assert heading_of(title, named, 14).source == 0, title
    assert heading_of("50 미만 - 총액(원)", named, 14) is None


@pytest.mark.parametrize(
    "title",
    [
        *(
            f"출고 금액{cut}위험 점수 100 미만"
            for cut in (" - ", " \u2013 ", " \u2014 ", ": ", "; ")
        ),
        *(f"출고 금액{cut}위험 점수 100 미만" for cut in (", ", ",", "、", " | ", " · ", "·")),
        *(f"출고 금액{cut}100 미만" for cut in (",", ", ", " (", " [", "「")),
        *(f"{a}위험 점수 100 미만{b} 출고 금액" for a, b in ("()", "[]", "「」")),
        "입고-출고 금액: 위험 점수 100 미만",
        "기준 1 - 위험 점수 100 미만",
        "출고 기준 1 - 위험 점수 100 미만",
        "1. 위험 점수 100 미만",
        "1) 위험 점수 100 미만",
        "기준1: 위험 점수 100 미만",
        "기준 1 (위험 점수 100 미만)",
        "기준1(위험 점수 100 미만)",
    ],
)
def test_the_parts_of_a_heading_are_told_apart(title):
    asked = "위험 점수가 {c}인 건의 창고별 출고 금액과 입고-출고 금액"
    tables = [
        replace(t, columns=["창고", "출고 금액", "입고-출고 금액"], question=asked.format(c=c))
        for t, c in zip(BOTH["ko"], ("100 미만", "80 이상"), strict=True)
    ]
    assert heading_of(title, tables, 14) == (0, False)


def test_a_heading_s_own_number_may_have_two_digits():
    asked = "Value by Depot where the risk score is under {n}"
    tables = [
        result(str(n), ["Depot", "Value"], asked.format(n=n), f"< {n}") for n in range(20, 32)
    ]
    assert heading_of("Group 12 - risk score is under 25", tables, 14).source == 5
    assert heading_of("Group 13 - risk score is under 25", tables, 14) is None


def test_a_condition_has_to_be_said_for_one_result_to_be_told_from_another():
    a, b = BOTH["ko"]
    plain = replace(a, question="창고별 출고 금액")
    for title in ("출고 금액 (14개 창고)", "창고별 출고 금액"):
        assert heading_of(title, [plain, b], 14) is None, title
    # Said once for two conditions of the same words, it is both.
    twice = replace(a, question="위험 점수가 50 미만이고 지연 점수가 50 미만인 건의 출고 금액")
    assert heading_of("50 미만", [twice, b], 14).source == 0
    assert heading_of("위험 점수 50 미만", [twice, b], 14) is None
    between = replace(a, question="위험 점수가 50 이상 80 미만인 건의 창고별 출고 금액")
    for title in ("위험 점수 50 이상, 80 미만", "80 미만, 위험 점수 50 이상"):
        assert heading_of(title, [between, b], 14).source == 0, title
    # A number is not the one it begins.
    scaled = replace(a, question="출고 금액이 50만 미만인 창고")
    assert heading_of("출고 금액 50", [scaled, b], 14) is None
    assert heading_of("출고 금액 50만", [scaled, b], 14).source == 0


def test_a_number_the_heading_leaves_out_is_said_by_every_other_question():
    def tables(first, second):
        return [
            replace(t, question="" if late is None else f"{t.question}, {late}")
            for t, late in zip(BOTH["ko"], (first, second), strict=True)
        ]

    both, either = "지연 7 이상 건", "지연 7 이상 건, 반품 3 이하"
    for second in (both, f"{both} 전체"):
        assert heading_of("위험 점수 50 미만", tables(both, second), 14).source == 0
    other = replace(BOTH["ko"][1], question="위험 점수가 60 이상인 창고별 출고 금액", reference="c")
    assert heading_of("위험 점수 50 미만", [*tables(both, both), other], 14) is None
    for first, second in (
        (both, "지연 9 이상 건"),
        (both, "지연 7 이상 9 이하"),
        (f"출고 {both}", f"반품 {both}"),
        (both, "지연 7 미만 건"),
        (both, "반품 7 이상 건"),
        (both, ""),
        (both, None),
        (either, both),
    ):
        assert heading_of("위험 점수 50 미만", tables(first, second), 14) is None, second
    # What the number is of is said before it, at the start of a question as well.
    first = [
        replace(t, question=f"{late} 7 이상이고 {t.question}")
        for t, late in zip(BOTH["ko"], ("지연", "반품"), strict=True)
    ]
    assert heading_of("위험 점수 50 미만", first, 14) is None
    # With no other question there is nothing it could be told from.
    alone = tables(both, both)[:1]
    assert heading_of("위험 점수 50 미만", alone, 14) is None
    assert heading_of("위험 점수 50 미만, 지연 7 이상", alone, 14).source == 0


KOREAN = result("a", ["창고", "출고 금액"], "위험 점수가 50 이상인 건의 창고별 출고 금액", ">= 50")
ONLY = result(
    "a",
    ["Depot", "Shipped value"],
    "Shipped value by Depot, risk score at least 50 in November 2026",
    ">= 50",
)
BOTH_SAID = replace(
    ONLY, question="Shipped value by Depot, risk score at least 50 and delay under 3 in 2026"
)
FAR_APART = replace(
    ONLY, question="Shipped value by Depot, risk score at least 50 and the mean of delay under 3"
)
ASKED_FOR = replace(KOREAN, question="위험 점수가 50 이상인 건의 출고 금액 상위 14개 창고")


DATED = replace(KOREAN, question="2026년 11월 창고별 출고 금액", sql="")
SPACED = replace(KOREAN, question="2026 년 11 월, 위험 점수가 50 이상인 창고별 출고 금액", sql="")
QUARTER = replace(KOREAN, question="창고별 3분기 출고 금액", sql="")
LATE = replace(KOREAN, question="지연 일수가 3 이상인 건의 창고별 출고 금액", sql="")
SIGNED = replace(ONLY, sql=SQL.format(condition="< 50"))
REGIONS = Table(
    ["Region", "Depot", "Value"],
    [[f"R{k % 2}", f"D{k}", str(k)] for k in range(14)],
    question="All",
)


@pytest.mark.parametrize(
    ("table", "caption", "shown", "counted"),
    [
        (ONLY, "", 14, False),
        (ONLY, "Shipped value by Depot", 14, False),
        (ONLY, "Whatever the writer calls it", 14, False),
        # A month is no word of the writer's own, though it has no digit.
        (ONLY, "November", 14, False),
        (ONLY, "Shipped value by Depot, October", 14, None),
        (ONLY, "Shipped value by Depot (Oct)", 14, None),
        (ONLY, "Octobers", 14, False),
        (ONLY, "Risk score at least 50", 14, False),
        # One of two conditions is not what the rows are of; a title without any claims none.
        (BOTH_SAID, "Risk score at least 50, delay under 3", 14, False),
        (BOTH_SAID, "Risk score >= 50, delay under 3 in 2026", 14, False),
        (BOTH_SAID, "Risk score at least 50 and delay under 3", 14, False),
        (BOTH_SAID, "Shipped value by Depot", 14, False),
        (BOTH_SAID, "Shipped value in 2026", 14, False),
        (BOTH_SAID, "5 of 14", 5, True),
        (BOTH_SAID, "Risk score at least 50", 14, None),
        (BOTH_SAID, "Value for risk score at least 50", 14, None),
        (BOTH_SAID, "Value for risk score at least 50 and delay under 3", 14, False),
        (BOTH_SAID, "Risk score at least 50, delay under 3 in all", 14, False),
        (FAR_APART, "Value for risk score at least 50 and the mean of delay under 3", 14, False),
        (FAR_APART, "Value for risk score at least 50", 14, None),
        (BOTH_SAID, "Risk score >= 50", 14, None),
        (BOTH_SAID, "Delay under 3 in 2026", 14, None),
        (ASKED_FOR, "위험 점수 50 이상", 14, False),
        (replace(ASKED_FOR, rows=ASKED_FOR.rows[:9]), "위험 점수 50 이상", 9, None),
        # As many as the rows, by chance: the SQL limits a figure by it.
        (replace(BOTH_SAID, rows=BOTH_SAID.rows[:3]), "Risk score at least 50", 3, False),
        (
            replace(
                BOTH_SAID, rows=BOTH_SAID.rows[:3], sql=SQL.format(condition=">= 50 AND d < 3")
            ),
            "Risk score at least 50",
            3,
            None,
        ),
        (ONLY, "Value for risk score at least 50", 14, False),
        # The word behind a number may be what limits it ("50 or less").
        (ONLY, "Risk score at least 50 or less", 14, None),
        (ONLY, "Delay at least 50", 14, None),
        (ONLY, "Delay score at least 50", 14, None),
        (ONLY, "Risk score under 50", 14, None),
        (ONLY, "Risk score at least 50%", 14, None),
        (ONLY, "Risk score at least 60", 14, None),
        (ONLY, "Risk score >= 50", 14, False),
        (ONLY, "Risk score > 50", 14, None),
        (ONLY, "Risk score < high", 14, False),
        (ONLY, "Risk 50 < high", 14, None),
        (ONLY, "Shipped value in 2026", 14, False),
        (ONLY, "Shipped value in 2025", 14, None),
        (ONLY, "Refunds 2026", 14, None),
        (ONLY, "2026 refunds", 14, None),
        (BOTH_SAID, "Turnover in 2026 and later", 14, False),
        (ONLY, "Value 2026 October", 14, None),
        (replace(ONLY, question="Value 2026"), "2026 Value", 14, False),
        (
            replace(ONLY, question="Value over 20261 by Depot, risk score at least 50"),
            "Risk score at least 50",
            14,
            None,
        ),
        (replace(ONLY, question="Value 20261 or more by Depot"), "Depot 20261", 14, None),
        (
            replace(KOREAN, question="KPI 점수가 50 이상인 창고"),
            "sales KPI 점수 50 이상",
            14,
            False,
        ),
        (replace(ONLY, question="Value over 1234 by Depot"), "Depot over 1234", 14, None),
        (ONLY, "Shipped value, November 2026", 14, False),
        (ONLY, "Shipped value, October 2026", 14, None),
        (ONLY, "Shipped value, November 2025", 14, None),
        (ONLY, "Shipped value < 2026", 14, None),
        (DATED, "2026년 11월 출고 금액", 14, False),
        (DATED, "2026 년 11 월 출고 금액", 14, False),
        (DATED, "출고 금액 11 월", 14, False),
        (SPACED, "출고 금액 11월", 14, False),
        (SPACED, "위험 점수 50 이상", 14, False),
        (SPACED, "출고 금액 11월, 위험 점수 60 이상", 14, None),
        # A condition left out is no date, whichever side of one it is on.
        (
            replace(DATED, question="2026년 11월, 점수 50 이상, 지연 3 이상"),
            "지연 3 이상",
            14,
            None,
        ),
        (
            replace(DATED, question="점수 50 이상, 지연 3 이상, 2026년 11월"),
            "지연 3 이상",
            14,
            None,
        ),
        (DATED, "2026년 출고 금액", 14, False),
        (DATED, "2026년 1월 출고 금액", 14, None),
        (DATED, "10월 창고별 출고 금액", 10, None),
        (DATED, "2026-11 출고 금액", 14, None),
        (QUARTER, "출고 금액 3분기", 14, False),
        (QUARTER, "출고 금액 3분기 창고별", 14, False),
        (QUARTER, "출고 금액 4분기", 14, None),
        (QUARTER, "3분기 출고 금액 80", 14, None),
        (QUARTER, "출고 금액 80 3분기", 14, None),
        (LATE, "지연 일수 3일 이상", 14, False),
        (LATE, "지연 일수 4일 이상", 14, None),
        (LATE, "14일 창고별 출고 금액", 14, None),
        # Its own number is no figure of the result; a word before it may say what it counts.
        (ONLY, "2. Risk score at least 50", 14, False),
        (ONLY, "12) Risk score at least 50", 14, False),
        (ONLY, "1 - Risk score at least 50", 14, False),
        (ONLY, "2 - Risk score at least 50", 14, None),
        (ONLY, "12: Shipped value", 14, None),
        (ONLY, "12 (Depots)", 14, None),
        (ONLY, "Group 12. Risk score at least 50", 14, None),
        (ONLY, "\u2462 Risk score at least 50", 14, False),
        (ONLY, "Group 2 - risk score at least 50", 14, None),
        (ONLY, "Zone 1 - risk score at least 50", 14, None),
        (ONLY, "November 1 - risk score at least 50", 14, None),
        (ONLY, "Q4: risk score at least 50", 14, None),
        (ONLY, "Group 20 - risk score at least 50", 14, None),
        (ONLY, "Risk score at least 50 - Group 2", 14, None),
        (ONLY, "Group 2", 14, None),
        (ONLY, "Group two - risk score 7", 14, None),
        # As many rows as are shown, of how many; or how many there are.
        (ONLY, "5 of 14", 5, True),
        (ONLY, "5 of 14 Depots", 5, True),
        (ONLY, "Shipped value - 5 of 14", 5, True),
        (ONLY, "Shipped value by Depot (5 of 14)", 5, True),
        (ONLY, "Risk score at least 50 (5 of 14)", 5, True),
        (ONLY, "5 of 14 (14 Depots)", 5, True),
        (ONLY, "Lowest first - Shipped value (5 of 14)", 5, False),
        (ONLY, "Value for risk score at least 50 (5 of 14)", 5, False),
        (ONLY, "Exactly 14 Depots", 14, False),
        (ONLY, "5 of 15", 5, None),
        (ONLY, "6 of 14", 5, None),
        (ONLY, "5 of 14 of 14", 5, None),
        (ONLY, "5 of 14", 14, None),
        (ONLY, "14 of 14", 14, False),
        (ONLY, "14 Depots", 14, False),
        (ONLY, "All 14 Depots", 14, False),
        (ONLY, "14 Depots", 5, False),
        (ONLY, "Under 14", 14, None),
        (ONLY, "Under 14 days", 14, None),
        (ONLY, "14 regions", 14, None),
        (ONLY, "14", 14, None),
        (replace(ONLY, whole=False), "5 of 14", 5, None),
        (REGIONS, "5 of 14 Depots", 5, True),
        (REGIONS, "5 of 14 Regions", 5, True),
        (REGIONS, "5 of 14 Sites", 5, None),
        (KOREAN, "14개 중 5개", 5, True),
        (KOREAN, "총 14개 창고 중 5개", 5, True),
        (KOREAN, "전체 14개 중 5개 창고", 5, True),
        (KOREAN, "전체 14개 창고", 14, False),
        (KOREAN, "합해서 14개 창고", 14, False),
        (KOREAN, "전체 창고 14개 창고", 14, False),
        (KOREAN, "14개 중의 5개", 5, None),
        (KOREAN, "창고 14개", 14, False),
        (KOREAN, "반품 창고 14개", 14, None),
        (KOREAN, "위험점수 14개 창고", 14, None),
        (KOREAN, "출고 금액 (14개 중 5개)", 5, True),
        # Which of them they are is no count: nothing here knows whether it is so.
        (ONLY, "Top 5", 5, None),
        (ONLY, "Top 5 Depots", 5, None),
        (ONLY, "Bottom 5 of 14", 5, None),
        (ONLY, "5 lowest of 14", 5, None),
        (ONLY, "5 of 14 lowest", 5, None),
        (ONLY, "5 of 14 (Bottom 5)", 5, None),
        (ONLY, "Lowest by value (5 of 14)", 5, False),
        (KOREAN, "하위 5개", 5, None),
        (KOREAN, "14개 중 하위 5개", 5, None),
        (KOREAN, "하위 5개 / 14개", 5, None),
        (KOREAN, "출고 금액이 낮은 창고 (14개 중 5개)", 5, False),
        # A sign, a share and a number among others are none either.
        (ONLY, "5% of 14", 5, None),
        (ONLY, "~5 of 14", 5, None),
        (ONLY, "Risk 5", 5, None),
        (KOREAN, "위험 점수 50점 이상", 14, False),
        (KOREAN, "창고별 위험 점수 50 이상", 14, False),
        (KOREAN, "위험 점수 50 이상 전체 창고", 14, False),
        (KOREAN, "위험 점수 50 이상\u2191", 14, False),
        (KOREAN, "위험 점수 50\u2191", 14, None),
        (KOREAN, "지연 점수 50점 이상", 14, None),
    ],
)
def test_a_number_above_the_only_result_is_its_question_s_or_a_count(
    table, caption, shown, counted
):
    assert rows_said(caption, [], table, [table], shown, table.question) is counted


@pytest.mark.parametrize(
    ("question", "caption", "said"),
    [
        ("Value by Depot, 50 or more", "50 or more", False),
        ("Value by Depot, -50 or more", "50 or more", None),
        ("Value by Depot, -50 or more", "-50 or more", False),
        ("Value by Depot, over 50% in all", "Over 50", None),
        ("Value by Depot, over 50M in all", "Over 50", None),
        ("Value by Depot, over 50 million in all", "Over 50", None),
        ("Value by Depot, over 50 million in all", "Over 50 million", False),
        ("Value by Depot, over 50 in all", "Over 50", False),
    ],
)
def test_a_number_is_said_with_its_sign_and_what_scales_it(question, caption, said):
    table = replace(ONLY, question=question)
    assert rows_said(caption, [], table, [table], 14, table.question) is said
    other = replace(ONLY, question="Value by Depot, 80 or less", reference="b")
    assert (heading_of(caption, [table, other], 14) is None) is (said is None)


@pytest.mark.parametrize(
    ("question", "said"),
    [
        ("Value by Depot, risk under 50", False),
        ("Value by Depot, risk is under 50", False),
        ("Value by Depot, risk is not under 50", None),
        ("Value by risk, delay under 50", None),
        ("Value under 50 by risk", None),
        ("Value by Depot, risk under 500", None),
        ("Value by Depot, risk under 50%", None),
        ("Value by Depot, risk under -50", None),
    ],
)
def test_a_sign_stands_for_the_words_between_a_name_and_its_number(question, said):
    table = replace(SIGNED, question=question)
    assert rows_said("Risk < 50", [], table, [table], 14, table.question) is said
    # A percentage is said as one, whatever comes after it; and a number may be one digit.
    for number, caption in (
        ("50% in all", "Risk < 50%"),
        ("5", "Risk < 5"),
        ("0.5", "Risk < 0.5"),
        ("1,500", "Risk < 1,500"),
    ):
        sql = SQL.format(condition=f"< {number.partition('%')[0].replace(',', '')}")
        table = replace(SIGNED, question=question.replace("50", number, 1), sql=sql)
        if question.endswith("50"):
            assert rows_said(caption, [], table, [table], 14, table.question) is said


@pytest.mark.parametrize(
    ("unit", "name", "is_one"),
    [
        ("점", "점수", True),
        ("점", "점수가", True),
        ("일", "지연일", False),
        ("점수로", "점수", False),
        ("가", "가구수", True),
        ("만", "만족도", False),
        ("건", "case", False),
        ("件", "返品件数", True),
        ("件", "返品件数が", True),
        ("数", "返品件数", True),
        ("返", "返品件数", False),
        ("万", "拾万", False),
        ("day", "days", True),
        ("days", "days", True),
        ("days", "day", True),
        ("da", "days", False),
        ("hours", "days", False),
        ("kg", "kg", True),
        ("million", "million", False),
    ],
)
def test_a_unit_is_in_the_letters_of_what_it_counts(unit, name, is_one):
    assert unit_of(unit, name) is is_one


@pytest.mark.parametrize(
    ("name", "words", "rest"),
    [
        ("출고 금액", "출고 금액 합계", ["합계"]),
        ("금액", "출고 금액(usd)", ["출고", "(usd)"]),
        ("value", "value", []),
        ("value", "value2", None),
        ("value", "devalue", None),
        ("a.b", "a+b", None),
        ("", "출고 금액", None),
    ],
)
def test_a_name_stands_apart_from_the_words_beside_it(name, words, rest):
    found = apart(name, words)
    assert (found if found is None else found.split()) == rest


@pytest.mark.parametrize(
    ("phrase", "question", "said"),
    [
        ("total shipped value", "Show the total shipped value by Depot", True),
        ("shipped total value", "Show the total shipped value by Depot", False),
        ("1,000 미만", "점수 1000 미만", True),
        ("1,00 미만", "점수 100 미만", False),
        ("1,0000 미만", "점수 10000 미만", False),
        ("\u22125 이상", "온도 -5 이상", True),
        ("5 이상", "온도 -5 이상", False),
        ("온도 5", "온도 5%", False),
        ("온도 5", "온도 5만", False),
        ("온도 5", "온도 5 이상", True),
        ("온도 5", "온도 5만과 온도 5", True),
        ("1,000,000 미만", "점수 1000000 미만", True),
        ("50 and over", "at least 50 and over", True),
        ("50 over", "days 50 over", True),
        ("50 over", "days 50 days over", True),
        ("50 over", "days 50 hours over", False),
        ("점수 50점인 건", "점수 50인 건", True),
        # A unit is what the word before the number names, not what compares it.
        ("이용 점수 50점이상", "이용 점수가 50 이상인 건", True),
        ("이용 점수 50점 이상", "이용 점수가 50 이상인 건", True),
        ("이용 금액 50 이상", "이용 금액이 50 이하인 건", False),
        ("체류 시간 50시간 초과", "체류 시간이 50 초과인 건", True),
        ("체류 시간 50 초과", "체류 시간이 50시간 초과인 건", True),
        ("체류 시간 50시간 초과", "체류 시간이 50 미만인 건", False),
        # What goes on behind a unit is no unit again, and what a number begins with is its own.
        ("이용 점수 50점 점수 이상", "이용 점수가 50 이상인 건", False),
        ("위험 점수 50", "비중 %, 위험 점수가 50 이상인 건", True),
        ("50 이상", "50 이상인 건의 비율, %", True),
        ("KPI점수 50", "KPI점수가 50 이상인 건", True),
        ("초과 근무 40 초과", "초과 근무가 40 초과인 건", True),
        ("초과 근무 40 초과", "초과 근무가 40 미만인 건", False),
        ("초과 근무 40초과", "초과 근무가 40 미만인 건", False),
        ("초과 근무 40초과 창고", "초과 근무가 40 미만인 창고", False),
        ("예산 초과 40 초과", "예산 초과가 40 미만인 건", False),
        ("예산 초과 40 초과", "예산 초과가 40 초과인 건", True),
        ("滞在時間50時間超", "滞在時間が50超の案件", True),
        ("滞在時間50時間超", "滞在時間が50未満の案件", False),
        ("倉庫別の出荷金額", "リスク点数が50未満の倉庫別の出荷金額の合計", True),
        ("出荷金額の合計", "倉庫別の出荷金額の合計を出してください", True),
        ("", "Show the total", False),
    ],
)
def test_a_phrase_is_the_question_s_in_one_place(phrase, question, said):
    assert phrase_in(phrase, question) is said


@pytest.mark.parametrize(
    ("heading", "said"),
    [
        ("위험 점수 50 미만", True),
        ("위험점수 50 미만", True),
        ("점수 50", True),
        ("위험률 50 미만", False),
        ("위험 점수 50 미만 전체", False),
        ("-", False),
        ("점", False),
        ("위험 점수 50 미만인 건의 창고별 출고 금액 - 전체", False),
        (" ".join(["위험 점수 50 미만"] * 30), False),
    ],
)
def test_a_whole_label_stands_in_the_question(heading, said):
    question = " ".join(["위험 점수 50 미만"] * 40) + "인 건의 창고별 출고 금액 - 전체 건"
    assert scope_in(heading, "위험 점수 50 미만인 건의 창고별 - 출고 금액") is said
    assert scope_in(" ".join(["위험 점수 50 미만"] * 20), question)
    assert not scope_in(" ".join(["위험 점수 50 미만"] * 22), question)
    # A sign alone says nothing; nor does a letter, or more than a heading is.
    assert not scope_in("<=", "점수 <= 50")
    assert not scope_in("위험 점수", "위험 점")
    for letters, read in ((1, False), (2, True), (240, True), (241, False)):
        assert scope_in("가" * letters, "가" * letters) is read


@pytest.mark.parametrize(
    ("condition", "signs"),
    [
        ("r < 50", {"<"}),
        ("r < CAST(50 AS DECIMAL(5, 1))", {"<"}),
        ("CAST(r AS DOUBLE) < TRY_CAST('50' AS DOUBLE)", {"<"}),
        ("(r) < (50)", {"<"}),
        ("50 > r", {"<"}),
        ("50 >= r", {"<="}),
        ("50 < r", {">"}),
        ("50 <= r AND s = 1", {">="}),
        ("id IN (SELECT id FROM u WHERE r < 50)", {"<"}),
        ("EXISTS (SELECT 1 FROM u WHERE u.id = t.id AND r < 50)", {"<"}),
        ("id NOT IN (SELECT id FROM u WHERE r < 50)", {""}),
        ("NOT EXISTS (SELECT 1 FROM u WHERE u.id = t.id AND r < 50)", {""}),
        ("NOT r < 50", {""}),
        ("r < 50 OR s = 1", {""}),
        ("(r < 50) = FALSE", {""}),
        ("(r < 50) IS NOT TRUE", {""}),
        ("r = 50", {""}),
        ("50 = r", {""}),
        ("r <> 50", {""}),
        ("r IN (50, 60)", {""}),
        ("r IS NOT DISTINCT FROM 50", {""}),
        ("r BETWEEN 50 AND 80", {""}),
        ("r + s < 50", {""}),
        ("r + 50 < s", None),
        ("r < 50 AND s > 50", {"<", ">"}),
        ("r < -50", None),
    ],
)
def test_what_a_comparison_of_the_sql_keeps(condition, signs):
    found = comparisons(f"SELECT k, SUM(x) FROM t WHERE {condition} GROUP BY 1 LIMIT 50")
    assert found.get(50) == signs


@pytest.mark.parametrize(
    ("sql", "signs"),
    [
        ("SELECT SUM(CASE WHEN r < 50 THEN x END) FROM t", {"<"}),
        ("SELECT SUM(CASE WHEN r < 50 THEN x ELSE 0 END) FROM t", {"<"}),
        ("SELECT SUM(CASE WHEN r < 50 THEN x ELSE NULL END) FROM t", {"<"}),
        ("SELECT SUM(CASE WHEN r < 50 THEN 0 ELSE x END) FROM t", {""}),
        ("SELECT CASE WHEN r < 50 THEN 'a' WHEN r < 80 THEN 'b' END FROM t", {""}),
        ("SELECT SUM(IF(r < 50, x, 0)) FROM t", {"<"}),
        ("SELECT SUM(IF(r < 50, x)) FROM t", {"<"}),
        ("SELECT SUM(IF(r < 50, 0, x)) FROM t", {""}),
        ("SELECT SUM(x) FILTER (WHERE r < 50) FROM t", {"<"}),
        ("SELECT k FROM a JOIN (SELECT id FROM t WHERE r < 50) b ON a.id = b.id", {"<"}),
        ("SELECT k FROM a LEFT JOIN (SELECT id FROM t WHERE r < 50) b ON a.id = b.id", {""}),
        ("SELECT k FROM (SELECT id FROM t WHERE r < 50) b RIGHT JOIN a ON a.id = b.id", {""}),
        ("SELECT k FROM (SELECT id FROM t WHERE r < 50) b FULL JOIN a ON a.id = b.id", {""}),
        ("SELECT k FROM (SELECT id FROM t WHERE r < 50) b LEFT JOIN a ON a.id = b.id", {"<"}),
        ("SELECT k FROM t WHERE r < 50 EXCEPT SELECT k FROM u", {""}),
        ("WITH b AS (SELECT k FROM t WHERE r < 50) SELECT k FROM b", {"<"}),
    ],
)
def test_where_in_the_sql_a_comparison_keeps_the_rows(sql, signs):
    assert comparisons(sql)[50] == signs


def test_a_sql_that_does_not_parse_compares_nothing():
    assert comparisons("") == comparisons("not a query (") == {}
    assert comparisons("SELECT 1 FROM t WHERE s = 'x' AND r < 50") == {50: {"<"}}


# --- The results of several months --------------------------------------------------------

PERIODS = {
    "ko": (["창고", "출고 금액"], "{w}의 창고별 출고 금액", ("2026년 10월", "2026년 11월")),
    "ja": (["倉庫", "出荷金額"], "{w}の倉庫別の出荷金額の合計", ("2026年10月", "2026年11月")),
    "en": (["Depot", "Value"], "Value by Depot for {w}", ("October 2026", "November 2026")),
    "days": (
        ["Depot", "Value"],
        "Value by Depot from {w}",
        ("2026-10-01 to 2026-10-31", "2026-11-01 to 2026-11-30"),
    ),
}


def periods(language, *others):
    """One breakdown of two periods, a result each, and of `others`."""
    columns, asked, two = PERIODS[language]
    return [result(w, columns, asked.format(w=w), "") for w in (*two, *others)]


@pytest.mark.parametrize(
    ("language", "caption"),
    [
        ("ko", "기준 2 - 11월"),
        ("ko", "11월 (14개 창고)"),
        ("ko", "11월: 출고 금액"),
        ("ja", "条件2 - 11月"),
        ("ja", "出荷金額(11月)"),
    ],
)
def test_a_month_tells_two_results_of_one_year_apart(language, caption):
    october, november = periods(language)
    assert heading_of(caption, [october, november], 14) == (1, False)
    first = caption.replace("11", "10")
    assert heading_of(first, [october, november], 14) == (0, False)
    # Which November it is it does not say, where there are two.
    before = replace(november, question=november.question.replace("2026", "2025"), reference="c")
    assert heading_of(caption, [october, november, before], 14) is None
    assert heading_of(caption, [before, november], 14) is None
    # Nor what else tells the two apart.
    limited = [
        replace(t, question=f"{t.question}, 7 {way}")
        for t, way in ((october, "이상"), (november, "미만"))
    ]
    assert heading_of(caption, limited, 14) is None


@pytest.mark.parametrize(
    ("language", "caption", "said"),
    [
        # Every word is its question's or its columns', with or without the spaces.
        ("ko", "", False),
        ("ko", "창고별 출고 금액", False),
        ("ko", "창고별출고금액", False),
        ("ko", "10월 창고별 출고금액", False),
        ("ko", "창고별 출고 금액 (14개 중 5개)", True),
        ("ja", "倉庫別出荷金額", False),
        ("ja", "10月の倉庫別出荷金額", False),
        ("en", "October", False),
        ("en", "Value by Depot, October", False),
        ("en", "Value for Depot, 2026", False),
        ("days", "Value by Depot", False),
        # One that is not may say that the rows are of the other month, or of any.
        ("ko", "지난달 출고 금액", None),
        ("ko", "창고별 출고 현황", None),
        ("ko", "10월 창고별 출고 현황", None),
        ("ko", "출고 금", None),
        ("ko", "출고 금액 금", None),
        ("ko", "10월 (14개 창고)", False),
        ("ko", "창고 14개", False),
        ("ko", "환불 14개 창고", None),
        ("ko", "전체 14개 창고", None),
        ("ko", "10월출고금액", False),
        ("ko", "10월의 출고금액", False),
        ("ko", "10월환불 금액", None),
        ("ja", "10月出荷金額", False),
        ("ja", "10月返品金額", None),
        ("ja", "10月の返品金額", None),
        ("ja", "返品10月", None),
        ("ko", "지난달: 창고 14개", None),
        ("en", "Last month: Value by Depot", None),
        ("en", "Last month: Value for Depot, 2026", None),
        ("ko", "출고 금액의", None),
        ("ja", "先月の出荷金額", None),
        ("en", "November", None),
        ("en", "Oct", None),
        ("en", "Value in 2026", None),
        ("en", "Value by Depot, last month", None),
        ("days", "October", None),
        ("days", "November", None),
        ("days", "Value by Depot (November)", None),
        ("days", "Q4: Value by Depot", None),
        ("days", "Table 7 - Value by Depot", None),
        # The number before it is the writer's, and may say whose they are when nothing else does.
        ("ko", "기준 1 - 10월 출고금액", False),
        ("ko", "기준 2 - 창고별 출고 금액", None),
        ("en", "Quarter 2: Value by Depot", None),
        ("en", "Quarter 2: October", False),
        ("en", "\u2461 Value by Depot", None),
    ],
)
def test_beside_other_results_every_word_above_the_rows_is_their_own(language, caption, said):
    tables = periods(language)
    shown = 5 if said else 14
    first, asked = tables[0], " / ".join(t.question for t in tables)
    assert rows_said(caption, first.columns, first, tables, shown, asked) is said
    assert rows_said(caption, first.columns, first, tables[::-1], shown, asked) is said


@pytest.mark.parametrize(
    ("language", "heading", "caption", "said"),
    [
        # A heading in nobody's words, where the caption tells which result it is, or not.
        ("ko", "순위", "10월 출고금액", False),
        ("ko", "순위", "창고별 출고 금액", None),
        ("ko", "순위", "", None),
        ("en", "Rank", "October", False),
        ("en", "Rank", "Value by Depot", None),
        ("en", "Rank", "Value, 2026", None),
        ("en", "Rank", "Value by Depot (14 of 14)", None),
        ("days", "November rank", "Value by Depot", None),
        ("days", "November rank", "", None),
        # In the words of the other's it is refused, whatever the caption says.
        ("en", "November", "October", None),
        ("en", "Rank in November", "October", None),
        ("en", "October", "", False),
    ],
)
def test_beside_other_results_a_column_is_in_words_of_their_own(language, heading, caption, said):
    tables = periods(language)
    first, headings = tables[0], [heading, *tables[0].columns]
    assert rows_said(caption, headings, first, tables, 14, first.question) is said
    # In the only result there is it says nothing of another, unless it is of another month.
    alone = rows_said(caption, headings, first, tables[:1], 14, first.question)
    assert alone is (None if "November" in heading else False)


def test_a_word_is_a_column_s_as_well_and_another_result_s_in_no_heading():
    columns = ["Depot", "Shipped value"]
    paris, lyon = (
        result(city, columns, f"Turnover by site in {city}", "") for city in ("Paris", "Lyon")
    )
    for caption, headings, said in (
        ("Shipped value, Paris", columns, False),
        ("Shipped amount, Paris", columns, None),
        ("Paris", ["Rank", *columns], False),
        ("Paris", ["Lyon rank", *columns], None),
        ("Paris", ["Rank", *columns[:1], "Lyon"], None),
    ):
        assert rows_said(caption, headings, paris, [paris, lyon], 14, "") is said, caption


def test_a_word_of_one_letter_is_a_column_s_as_well():
    seoul, busan = (
        result(city, ["창고", "값"], f"{city}의 창고별 합", "") for city in ("서울", "부산")
    )
    for caption, said in (("서울 - 값", False), ("서울 - 몫", None), ("서울 - 합", False)):
        found = rows_said(caption, seoul.columns, seoul, [seoul, busan], 14, "")
        assert found is said, caption


def test_a_heading_farther_above_says_nothing_of_another_result():
    paris = result("p", ["Depot", "Shipped value"], "Turnover by site in Paris", "")
    lyon = result("l", ["Depot", "Refund"], "Turnover by site in Lyon", "")
    for heading, said in (
        ("## Lyon", True),
        ("## Rows of Lyon", True),
        ("## Refund", True),
        ("## 2. Lyon", True),
        ("## November", True),
        ("## Paris", False),
        ("## Shipped value in Paris", False),
        ("## 2. Rows", False),
    ):
        assert of_others(heading, paris, [paris, lyon], "") is said, heading
        assert of_others(heading, paris, [paris], "") is ("November" in heading), heading
        assert of_others(heading, paris, [paris], lyon.question) is (
            said and "Refund" not in heading
        ), heading


@pytest.mark.parametrize("name", [*calendar.month_name[1:], *calendar.month_abbr[1:]])
def test_every_month_is_said_to_be_one(name):
    said = rows_said(f"Shipped value, {name}", [], ONLY, [ONLY], 14, "")
    assert said is (False if name == "November" else None)


def test_a_number_before_a_heading_is_what_a_question_counts_by():
    asked = "{where}의 창고별 출고 금액"
    zones = [
        result(str(n), ["창고", "출고 금액"], asked.format(where=f"구역 {n}"), "") for n in (1, 2)
    ]
    refunds = result("r", ["사유", "환불 금액"], "사유별 환불 금액", "")
    for tables in (zones, [*zones, refunds]):
        assert heading_of("구역 2 - 출고 금액", tables, 14) == (1, False)
        assert heading_of("구역 1: 출고 금액", tables, 14) == (0, False)
        assert heading_of("기준 1: 구역 2", tables, 14) == (1, False)
    # What a date follows is a label as well as any.
    months = [
        replace(
            zones[0], question=asked.format(where=f"출고일 기준 2026년 {m}월"), reference=str(m)
        )
        for m in (10, 11)
    ]
    assert heading_of("기준 2 - 11월", months, 14) == (1, False)


def test_a_caption_tells_a_result_from_every_other_or_from_none():
    refunds = result("r", ["Reason", "Refund"], "Refund by Reason in October 2026", "")
    value, november = periods("en")
    headings = ["Rank", *value.columns]
    for caption, tables, said in (
        ("1. Value by Depot", [value, refunds], False),
        ("Value by Depot", [value, refunds], False),
        ("October", [value, refunds], None),
        ("October", [value, november], False),
        ("Value by Depot", [value, refunds, november], None),
        ("October", [value, refunds, november], None),
        # Each by another of its words.
        ("October: Value by Depot", [value, refunds, november], False),
        ("October: Value by Depot", [value, november, refunds], False),
    ):
        found = rows_said(caption, headings, value, tables, 14, value.question)
        assert found is said, (caption, len(tables))


@pytest.mark.parametrize(
    ("asked", "question", "right", "wrong"),
    [
        (
            "서울과 부산의 창고별 출고 금액을 비교해 줘",
            "서울의 창고별 출고 금액",
            ("서울 창고별 출고 금액", "서울", "창고별 출고 현황", "서울 창고의 실적"),
            (
                "부산 창고별 출고 금액",
                "부산",
                "출고 금액 (부산)",
                "1. 부산: 출고 금액",
                "서울, 부산",
            ),
        ),
        (
            "제품군 A와 B의 창고별 출고 금액",
            "제품군 A의 창고별 출고 금액",
            ("제품군 A", "제품군 A 창고별 출고 금액", "제품군 A의 출고 금액"),
            ("제품군 B", "제품군 B 창고별 출고 금액", "B: 출고 금액", "제품군 B의 출고 금액"),
        ),
        (
            "東京と大阪の倉庫別の出荷金額を比べて",
            "東京の倉庫別の出荷金額",
            ("東京の倉庫別の出荷金額", "東京", "出荷の実績"),
            ("大阪の倉庫別の出荷金額", "大阪", "出荷金額(大阪)"),
        ),
        (
            "Compare the value by Depot of Paris with Lyon",
            "Value by Depot in Paris",
            ("Paris: Value by Depot", "Value by Depot", "Highest first"),
            ("Lyon: Value by Depot", "Lyon", "Value by Depot (Lyon)", "2) Lyon"),
        ),
    ],
)
def test_the_only_result_is_not_what_else_the_person_asked_for(asked, question, right, wrong):
    table = replace(KOREAN, question=question, sql="")
    for caption in right:
        assert rows_said(caption, [], table, [table], 14, asked) is False, caption
    for caption in wrong:
        assert rows_said(caption, [], table, [table], 14, asked) is None, caption
        # Nobody asked for it: it is in the writer's own words.
        assert rows_said(caption, [], table, [table], 14, question) is False, caption
