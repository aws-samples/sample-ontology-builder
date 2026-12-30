"""The numbers a text says and what it says together (core.query.text_figures)."""

from decimal import Decimal

import pytest

from core.query.text_figures import (
    amount,
    calendar_spans,
    currency,
    exactly,
    named,
    numbers,
    shown_number,
    units,
    worked,
)


def said(text: str) -> list[float]:
    return [n.value for n in numbers(text, aside=calendar_spans(text))]


@pytest.mark.parametrize(
    ("text", "values"),
    [
        ("총 1,234건 중 42.5%입니다", [1234, 42.5]),
        ("약 3만 건, 1억 2,000만 원", [30_000, 120_000_000]),
        ("売上は1.2億円で、35%増", [120_000_000, 35]),
        ("about 1.2 million orders and 48K visits", [1_200_000, 48_000]),
        # "Or more" is said by a sign before the scale, and nothing of it by a sum's.
        ("100+ million orders, 5만+ 건, 3+억 원", [100_000_000, 50_000, 300_000_000]),
        ("5+ long films, 2+3 and 7 + 1 million", [5, 2, 3, 7, 1_000_000]),
        # A scale of a scale, and one below ten thousand.
        ("3백만 원과 5천만 원, 2억 3천만 원", [3_000_000, 50_000_000, 230_000_000]),
        ("5千万円、3百人、4천 명, 1.5조", [50_000_000, 300, 4_000, 1.5e12]),
        # Digits within a word are a name's, and a date's are no figure.
        ("SP0417 on 2024-03-05, 3월 2일 14:30, March 4, 2024", []),
        ("2시간 동안 12건", [2, 12]),
    ],
)
def test_numbers_are_read_as_they_are_written(text, values):
    assert said(text) == values


def test_a_number_stands_for_what_rounds_to_it():
    (short,) = numbers("0.65")
    assert short.says(0.654) and short.says(0.6451) and not short.says(0.6071)
    # A share is kept as a fraction or a percentage, whichever way it is said.
    (share,) = numbers("34.4%")
    assert share.says(0.3442) and share.says(34.42) and not share.says(3.44)
    assert numbers("3만")[0].says(31_200) and not numbers("3만")[0].says(36_000)


def test_each_sentence_of_each_line_is_one_thing_said():
    text = "요약입니다. 다음과 같습니다.\n- 항구점: 1,234건\n2. Mill holds 0.5 of them. Rest: 3."
    assert [text[a:b] for a, b in units(text)] == [
        "요약입니다.",
        "다음과 같습니다.",
        "항구점: 1,234건",
        "Mill holds 0.5 of them.",
        "Rest: 3.",
    ]


def test_a_name_is_read_whole_with_a_particle_and_never_inside_another_word():
    text = "강남점은 1위, 강남점 별관은 2위. SP04 and SP041, 신강남점"
    assert [name for *_, name in named(text, ["강남점", "강남점 별관", "SP04", "SP041"])] == [
        "강남점",
        "강남점 별관",
        "SP04",
        "SP041",
    ]


def test_only_plain_arithmetic_is_worked_out():
    assert worked("375 / 703 * 100") == pytest.approx(53.343, abs=0.001)
    assert worked("1,200 \u2212 300") == 900 and worked("(2 + 3) \u00d7 4 \u00f7 5") == 4
    for refused in ("", "1 / 0", "2 ** 9", "sum(1)", "a + 1", "1 +", "__import__('os')"):
        assert worked(refused) is None


@pytest.mark.parametrize(
    ("cell", "value"),
    [("$1,220.85", 1220.85), ("34.42%", 34.42), ("-3", -3), ("1.5e3", 1500), (0, 0)],
)
def test_a_cell_is_the_number_it_shows(cell, value):
    assert shown_number(cell) == pytest.approx(value)


@pytest.mark.parametrize("cell", [None, "", "-", "$", "SP04", "2024-01-05", True, "3 days"])
def test_a_cell_that_shows_other_text_is_no_number(cell):
    assert shown_number(cell) is None


@pytest.mark.parametrize(
    ("cell", "digits"),
    [
        ("$1,220.85", "1220.85"),
        ("34.42%", "34.42"),
        ("\u22123.10", "-3.10"),
        ("- $3.10", "-3.10"),
        ("9" * 80, "9" * 80),
        ("1.2345E7", "12345000"),
        (0.1, "0.1"),
        ("1000000000000000.014", "1000000000000000.014"),
    ],
)
def test_a_cell_s_number_is_read_to_its_last_digit(cell, digits):
    assert exactly(cell) == Decimal(digits)


@pytest.mark.parametrize("cell", [None, "-", "3 days", "9" * 81])
def test_a_cell_with_no_number_to_read_exactly(cell):
    assert exactly(cell) is None


@pytest.mark.parametrize(
    ("cell", "held", "shown"),
    [
        ("1,234.50", "1234.5", True),
        ("1,235", "1234.5", True),
        ("1,234", "1234.5", False),
        ("1234.5", "1234.5", True),
        ("-1,235", "-1234.5", True),
        ("1,234.5", "-1234.5", False),
        ("+3", "3", True),
        ("+3", "-3", False),
        ("-0.0", "-0.04", True),
        ("0.0", "-0.04", False),
        ("-0", "0", False),
        ("1.2만", "12345", True),
        ("1.3만", "12345", False),
        ("1.2M", "1234567", True),
        ("5천만 원", "50000000", True),
        ("0.5", "0.45", True),
        ("0.5", "1E+200", False),
    ],
)
def test_an_amount_shows_what_rounds_to_its_digits(cell, held, shown):
    assert amount(cell).shows(Decimal(held)) is shown


@pytest.mark.parametrize(
    ("cell", "unit", "percent"),
    [
        ("$5", "$", False),
        ("-$5", "$", False),
        ("$-5", "$", False),
        ("US$5", "US$", False),
        ("A$5", "A$", False),
        ("\u20a95", "\u20a9", False),
        ("\u20ac5", "\u20ac", False),
        ("\u00a35", "\u00a3", False),
        ("\u00a55", "\u00a5", False),
        ("USD 5", "USD", False),
        ("5 USD", "USD", False),
        ("5원", "원", False),
        ("5만 원", "원", False),
        ("5건", "건", False),
        ("5" * 110, "", False),
        ("5 days", "days", False),
        ("5%", "", True),
        ("5\uff05", "", True),
        ("5", "", False),
    ],
)
def test_an_amount_keeps_the_unit_it_is_written_with(cell, unit, percent):
    found = amount(cell)
    assert (found.unit, found.percent) == (unit, percent)


@pytest.mark.parametrize(
    "cell",
    [
        *("", "-", "약 5", "5 (1)", "05", "01,235", "12,35", "1234,567", "$5 USD", "--5"),
        *("-$-5", "1억 2,000만", "5/6", "3 days late", "abc 5", "AB 5", "ABCD 5", "5" * 111),
    ],
)
def test_what_is_no_amount_alone_is_read_as_none(cell):
    assert amount(cell) is None


@pytest.mark.parametrize(
    ("cell", "value"),
    [
        *(("-$5", -5), ("\u2212$5", -5), ("- $5", -5), ("+$5", 5), ("$5", 5), ("$ 5", 5)),
        *(("$-5", -5), ("$\u22125", -5), ("$ -5", -5), ("$- 5", -5), ("$+5", 5), ("USD -5", -5)),
    ],
)
def test_the_sign_of_an_amount_stands_before_its_currency_or_behind(cell, value):
    assert amount(cell).value == value


def test_a_name_says_a_currency_by_a_mark_of_its_own():
    assert currency("금액(원)") == currency("Amount, KRW") == currency("\u20a9") == {"KRW"}
    assert currency("Value ($)") == currency("Value US$") == currency("value (usd)") == {"USD"}
    assert currency("\u00a5") == {"JPY", "CNY"}
    # Another dollar is not the US one, nor any that a bare sign may stand for.
    assert currency("Value (A$)") == currency("value (a$)") == {"A$"}
    for none in ("회원 수", "Amount", "금액(원/달러)", "\u20a9 or $", ""):
        assert currency(none) == set()
    for code in ("USD", "EUR", "KRW", "JPY", "CNY", "GBP", "CAD", "AUD"):
        assert currency(f"Value {code}") == {code}
    marks = {"\u20ac": "EUR", "\u00a3": "GBP", "円": "JPY", "달러": "USD", "$": "USD"}
    assert {mark: currency(f"({mark})") for mark in marks} == {m: {c} for m, c in marks.items()}
