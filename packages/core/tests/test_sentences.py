"""Where the sentences of a text are (core.query.sentences), in the languages answers are in."""

import pytest

from core.query.sentences import sentences, without


def said(text: str) -> list[str]:
    return [text[a:b] for a, b in sentences(text)]


@pytest.mark.parametrize(
    "text, parts",
    [
        ("Sales are up. Costs are not!", ["Sales are up.", "Costs are not!"]),
        ("It is 3.5 of v1.2 (see a.b).", ["It is 3.5 of v1.2 (see a.b)."]),
        ("매출은 늘었습니다. 비용은요?", ["매출은 늘었습니다.", "비용은요?"]),
        ("매출은 늘었습니다.비용은 줄었습니다.", ["매출은 늘었습니다.", "비용은 줄었습니다."]),
        (
            "売上は増えました。費用は\uff1f減りました\uff01",
            ["売上は増えました。", "費用は\uff1f", "減りました\uff01"],
        ),
        ("売上は増えました。 費用は減りました。", ["売上は増えました。", "費用は減りました。"]),
        ("销售额上升。成本下降。", ["销售额上升。", "成本下降。"]),
        # A mark in a quotation that goes on, and marks together.
        ("「増えた。」と答えました。次です。", ["「増えた。」と答えました。", "次です。"]),
        ("전월보다 늘었다(약 3.5배이다.) 그렇다...", ["전월보다 늘었다(약 3.5배이다.) 그렇다..."]),
        ("本当\uff1f\uff01はい。", ["本当\uff1f\uff01", "はい。"]),
        ("One line\n\n  another.  \n", ["One line", "another."]),
        ("  no mark at all ", ["no mark at all"]),
        ("  ", []),
        ("", []),
    ],
)
def test_a_text_is_read_a_sentence_at_a_time(text, parts):
    assert said(text) == parts


@pytest.mark.parametrize(
    "text, left",
    [
        ("One goes. Two stays. Three goes. Four stays.", "Two stays. Four stays."),
        ("一goes。二です。三goes。四です。", "二です。四です。"),
        ("一です。 二goes。三です。", "一です。三です。"),
        ("一です。二goes。 三です。", "一です。 三です。"),
        ("First stays.\nSecond goes.\nThird stays.", "First stays. Third stays."),
        ("It goes.", ""),
    ],
)
def test_those_that_stay_are_as_far_apart_as_they_were(text, left):
    assert without(text, lambda s: "goes" in s) == left
