"""The numbers a text says and what it says together (core.query.text_figures)."""

import pytest

from core.query.text_figures import (
    calendar_spans,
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
