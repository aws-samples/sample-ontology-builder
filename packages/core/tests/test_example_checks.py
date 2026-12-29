"""Whether what was read of a figure is what its document's worked example computes
(core/documents/example_checks.py): which statements are asked of, what is taken of a model's
answer, what a formula comes to, and what is made of a statement by it."""

import json
from fractions import Fraction as F
from typing import Any

import pytest

from core.documents import example_checks as module
from core.documents.example_checks import (
    APPLIED,
    FOUND,
    HIDDEN,
    UNREAD,
    WRITTEN,
    Asked,
    Example,
    ExampleCheck,
    Read,
    Stated,
    Unanswered,
    Unsure,
    Worked,
    agreed,
    apply_request,
    as_checked,
    as_written_there,
    check_of,
    comes,
    comes_to,
    example_of,
    examples_in,
    find_request,
    formulas_of,
    in_calls,
    in_doubt,
    made_of,
    numbers_in,
    one_formula,
    said_elsewhere,
    stated_in_numbers,
    value_of,
    without_the_answer,
    written_again,
)
from core.documents.model import DocumentStatement, Evidence, ExampleApart, Segment

# Of each language: a page that rules how the wear of a belt is made and works one out, the word,
# what a reading wrote of the example, the page's sentences that tell the case and its result.
PAGES = {
    "en": {
        "page": "# Belts\n\nThe wear of a belt is the thickness that is gone by the thickness when "
        "new.\n\n## A case\n\nSay a belt was 20 mm thick when it was new, and 12 mm are left. "
        "Then 8 of 20 are gone, and its wear is 40 percent.\n\nA worn belt is ordered anew.",
        "word": "wear",
        "rule": "The wear of a belt is the thickness that is gone by the thickness when new.",
        "says": "Wear is what is left of a belt by its thickness when new.",
        "told": "Say a belt was 20 mm thick when it was new, and 12 mm are left.",
        "result": "Then 8 of 20 are gone, and its wear is 40 percent.",
        "written": ("20 mm", "12 mm", "8", "40 percent"),
    },
    "ko": {
        "page": "# 벨트\n\n벨트의 마모율은 없어진 두께를 새것의 두께로 나눈 값이다.\n\n## 보기\n\n"
        "새것의 두께가 20mm였고 지금 12mm가 남았다고 하자. 그러면 20 가운데 8이 없어져 마모율은 "
        "40%이다.\n\n마모된 벨트는 새로 주문한다.",
        "word": "마모율",
        "rule": "벨트의 마모율은 없어진 두께를 새것의 두께로 나눈 값이다.",
        "says": "마모율은 남은 두께를 새것의 두께로 나눈 값이다.",
        "told": "새것의 두께가 20mm였고 지금 12mm가 남았다고 하자.",
        "result": "그러면 20 가운데 8이 없어져 마모율은 40%이다.",
        "written": ("20mm", "12mm", "8", "40%"),
    },
    "ja": {
        "page": "# ベルト\n\nベルトの摩耗率は、無くなった厚さを新品の厚さで割った値である。\n\n"
        "## 計算例\n\n新品の厚さが20mmで、いま12mm残っているとする。"
        "20のうち8が無くなり、摩耗率は40%である。\n\n摩耗したベルトは新しく注文する。",
        "word": "摩耗率",
        "rule": "ベルトの摩耗率は、無くなった厚さを新品の厚さで割った値である。",
        "says": "摩耗率は、残っている厚さを新品の厚さで割った値である。",
        "told": "新品の厚さが20mmで、いま12mm残っているとする。",
        "result": "20のうち8が無くなり、摩耗率は40%である。",
        "written": ("20mm", "12mm", "8", "40%"),
    },
}


def statement(
    page: str, quote: str, text: str = "", term: str = "wear", kind: str = "metric", **more: Any
) -> DocumentStatement:
    at = page.find(quote)
    evidence = Evidence(segment=more.pop("segment", 0), start=at, end=at + len(quote), quote=quote)
    id = more.pop("id", f"s{at}")
    return DocumentStatement(
        id=id, kind=kind, term=term, text=text or quote, evidence=evidence, **more
    )


def segment(text: str, **more: Any) -> Segment:
    return Segment(**{"index": 0, "kind": "section", "text": text} | more)


def stated(lang: str = "en", **more: Any) -> Stated:
    of = PAGES[lang]
    s = statement(of["page"], of["result"], of["says"], of["word"], **more)
    [found] = stated_in_numbers([s], lambda _: segment(of["page"]))
    return found


def said(lang: str = "en", **more: Any) -> dict[str, Any]:
    """The case as a model says it."""
    of = PAGES[lang]
    new, left, gone, wear = of["written"]
    return {
        "n": 1,
        "case": "",
        "told": [of["told"]],
        "given": [
            {"value": 20, "words": new, "what": "how thick when new"},
            {"value": 12, "words": left, "what": "what is left"},
        ],
        "worked_out": [{"value": 8, "words": gone}],
        "result": {"value": 40, "words": wear},
        "rough": False,
    } | more


def example(lang: str = "en", **more: Any) -> Example | None:
    worked = module._Worked.model_validate(said(lang, **more))
    return example_of(worked, stated(lang).passage)


def case(numbers: dict[str, float], result: str, unit: str = "1", written: str = "") -> Example:
    """A case by its numbers alone."""
    each = {x: F(str(v)) for x, v in numbers.items()}
    return Example(
        "", "", each, {}, frozenset(), frozenset(), F(result), F(unit), written or result
    )


class Model:
    """Answers each tool with what it was given for it, in order."""

    def __init__(self, **said: list[Any]):
        self.said, self.requests = {k: [*v] for k, v in said.items()}, []

    def converse(self, **request: Any) -> dict[str, Any]:
        self.requests.append(request)
        name = request["toolConfig"]["toolChoice"]["tool"]["name"]
        content = [{"toolUse": {"name": name, "input": self.said[name].pop(0)}}]
        return {"output": {"message": {"content": content}}}


def shown(request: dict[str, Any]) -> dict[str, Any]:
    return json.loads(request["messages"][0]["content"][0]["text"])


# ---- which statements are asked of, with what of the page


@pytest.mark.parametrize("lang", PAGES)
def test_a_word_is_asked_of_where_its_paragraph_writes_two_numbers(lang):
    of = PAGES[lang]
    page = segment(of["page"])
    case, rule = statement(of["page"], of["result"]), statement(of["page"], of["rule"])
    assert [x.statement for x in stated_in_numbers([rule, case], lambda _: page)] == [case]
    [found] = stated_in_numbers([case], lambda _: page)
    # With what stands around it, in its own section alone.
    assert of["told"] in found.passage and of["rule"] not in found.passage
    assert found.passage.startswith("## ") and of["page"].endswith(found.passage)


def test_only_what_defines_a_word_and_writes_no_formula_is_asked_of():
    text = "Of 20 belts 8 are worn.\n\nOf four belts, 3 are worn.\n\nOf 5 belts most are worn."
    page = segment(text)
    first = statement(text, "8 are worn")
    assert stated_in_numbers([first], lambda _: page)
    for other in (
        first.model_copy(update={"kind": "rule"}),
        first.model_copy(update={"kind": "fact"}),
        first.model_copy(update={"term": " "}),
        first.model_copy(update={"formula": "wear = gone / new"}),
        first.model_copy(update={"evidence": Evidence(segment=0, start=0, end=0, quote="")}),
        statement(text, "9 are worn"),
        # A number in letters is none that code sees.
        statement(text, "3 are worn"),
        statement(text, "most are worn"),
    ):
        assert not stated_in_numbers([other], lambda _: page), other
    assert not stated_in_numbers([first], lambda _: None)
    assert not stated_in_numbers([first], lambda _: segment(text, kind="sheet"))


def test_numbers_in_characters_are_numbers_of_a_paragraph():
    text = "厚さは二十ミリで、十二ミリ残る。"
    assert stated_in_numbers([statement(text, text)], lambda _: segment(text))
    assert module._numbers_written(text) == 2
    assert module._numbers_written("1,200.5 and 三〇〇・一七") == 2


def test_the_page_around_a_case_is_read_with_it_the_nearest_first(monkeypatch):
    before, after = "b" * 30, "a" * 30
    section = f"# Two\n\nfirst\n\n{before}\n\nOf 20 belts 8 are worn.\n\n{after}\n\nlast"
    text = f"# One\n\nfar\n\n{section}\n\n# Three\n\nfar"
    s = statement(text, "8 are worn")
    [whole] = stated_in_numbers([s], lambda _: segment(text))
    assert whole.passage == section
    assert text[slice(*whole.own)] == "Of 20 belts 8 are worn."
    monkeypatch.setattr(module, "PASSAGE_CHARS", 90)
    [some] = stated_in_numbers([s], lambda _: segment(text))
    assert some.passage == f"{before}\n\nOf 20 belts 8 are worn.\n\n{after}"


def test_a_long_paragraph_is_read_by_the_lines_near_its_statement(monkeypatch):
    monkeypatch.setattr(module, "PASSAGE_CHARS", 60)
    lines = ["x" * 25, "y" * 25, "Of 20 belts 8 are worn.", "z" * 30, "w" * 40]
    text = "\n".join(lines)
    [found] = stated_in_numbers([statement(text, "8 are worn")], lambda _: segment(text))
    assert found.passage == "\n".join(lines[1:4])


def test_a_call_is_shown_as_many_passages_as_it_holds_each_once(monkeypatch):
    one = stated()
    other = one._replace(page=one.page.replace("belt", "rope"))
    monkeypatch.setattr(module, "SHOWN_CHARS", len(one.passage) + 10)
    assert in_calls([one, one, other, one]) == [[one, one], [other], [one]]
    monkeypatch.setattr(module, "SHOWN_CHARS", 2 * len(one.passage))
    assert in_calls([one, one, other, one]) == [[one, one, other, one]]
    assert in_calls([]) == []


# ---- the numbers of a case


@pytest.mark.parametrize(
    ("text", "values", "units"),
    [
        ("40 percent of 1,250.50", [40, 1250.5], [1, 0.01]),
        ("3만 2천원, 1.2만", [32000, 12000], [1000, 1000]),
        ("二万一千円と三〇〇・一七", [21000, 300.17], [1, 0.01]),
        ("十五を四十で", [15, 40], [1, 1]),
        ("百二十万、二〇二六", [1200000, 2026], [10000, 1]),
        ("一・五と12", [1.5, 12], [0.1, 1]),
    ],
)
def test_numbers_are_read_in_digits_and_in_characters(text, values, units):
    found = numbers_in(text)
    assert [n.value for n in found] == values
    assert [2 * n.half for n in found] == pytest.approx(units)


@pytest.mark.parametrize("lang", PAGES)
def test_a_case_is_taken_as_the_page_writes_it(lang):
    found = example(lang)
    assert found is not None
    assert dict(found.numbers) == {"a": 20, "b": 12}
    assert (found.result, found.unit) == (40, 1) and found.hidden == {8, 40}
    # Told by the sentences that give its numbers, never by one that computes.
    of = PAGES[lang]
    assert found.told == of["told"]
    assert example(lang, told=[of["told"], of["result"]]).told == of["told"]
    assert found.written == of["written"][-1]


@pytest.mark.parametrize("eight", ["8", "eight"])
def test_a_case_is_told_by_a_number_that_the_page_computes_as_well(eight):
    told = f"Of {eight} belts, each is 20 mm when new and 12 mm now."
    numbers = [(8, eight), (20, "20 mm"), (12, "12 mm")]
    given = [{"value": n, "words": words, "what": "of a belt"} for n, words in numbers]
    gone = {"value": 8, "words": eight}
    worked = module._Worked.model_validate(
        said(told=[told], given=given, worked_out=[gone], result={"value": 40, "words": "40%"})
    )
    found = example_of(worked, f"{told} So {eight} mm are gone: 40%.")
    assert found is not None and (found.told, found.hidden) == (told, {8, 40})


@pytest.mark.parametrize("lang", PAGES)
def test_a_number_the_page_does_not_write_is_no_case(lang):
    *_, wear = PAGES[lang]["written"]
    given = said(lang)["given"]
    assert example(lang, given=[given[0], given[1] | {"value": 13}]) is None
    assert example(lang, given=[given[0], given[1] | {"words": "13 mm"}]) is None
    assert example(lang, given=[]) is None
    assert example(lang, result={"value": 40, "words": "41%"}) is None
    assert example(lang, result={"value": 0.4, "words": wear}) is None
    assert example(lang, rough=True) is None
    # What it says is on the way and is not is hidden from nobody.
    assert example(lang, worked_out=[{"value": 9, "words": "9"}]).hidden == {40}


def test_a_number_in_letters_is_what_the_model_says_it_is():
    text = "Of thirty-one belts seven are worn: a wear of 22.6 percent."
    worked = module._Worked.model_validate(
        {
            "n": 1,
            "told": ["Of thirty-one belts seven are worn"],
            "given": [
                {"value": 31, "words": "thirty-one", "what": "belts"},
                {"value": 7, "words": "seven", "what": "worn"},
            ],
            "result": {"value": 22.6, "words": "22.6 percent"},
        }
    )
    found = example_of(worked, text)
    assert found is not None and dict(found.numbers) == {"a": 31, "b": 7}
    assert found.unit == F(1, 10)


# ---- what comes out is never shown


@pytest.mark.parametrize(
    ("lang", "words", "left"),
    [
        ("en", "Wear is 8 of 20, 40 percent.", f"Wear is {HIDDEN} of 20, {HIDDEN} percent."),
        ("en", "0.4 of it, or 40% of 100", f"{HIDDEN} of it, or {HIDDEN}% of 100"),
        ("ko", "20 가운데 8, 곧 40퍼센트", f"20 가운데 {HIDDEN}, 곧 {HIDDEN}퍼센트"),
        ("ja", "20のうち八、すなわち四十%", f"20のうち{HIDDEN}、すなわち{HIDDEN}%"),
        ("ja", "20のうち8、40パーセント", f"20のうち{HIDDEN}、{HIDDEN}パーセント"),
    ],
)
def test_words_are_shown_without_what_the_page_computed(lang, words, left):
    assert without_the_answer(words, example(lang)) == left


def test_what_is_computed_and_written_in_letters_is_taken_out_too():
    found = example()._replace(hidden_words=frozenset({"ten", "twenty-two"}))
    words = "Ten are gone often, of Twenty - Two. Of ten, tens."
    assert without_the_answer(words, found) == (
        f"{HIDDEN} are gone often, of {HIDDEN}. Of {HIDDEN}, tens."
    )


def test_a_share_s_nothing_and_whole_are_shown_unless_they_come_out():
    computed = [{"value": 8, "words": "8"}, {"value": 0, "words": "0"}]
    text = "Of 20 belts 12 are left. 8 are gone: 40 percent. A new one is 0, a gone one 100."
    worked = said() | {"given": [
        {"value": 20, "words": "20", "what": "new"}, {"value": 12, "words": "12", "what": "left"},
    ]}  # fmt: skip
    kept = example_of(module._Worked.model_validate(worked | {"worked_out": computed}), text)
    assert kept.hidden == {8, 40}
    nothing = worked | {"result": {"value": 0, "words": "0"}}
    assert 0 in example_of(module._Worked.model_validate(nothing), text).hidden


# ---- what the document says elsewhere


@pytest.mark.parametrize("lang", PAGES)
def test_what_is_said_elsewhere_is_in_no_paragraph_of_a_case(lang):
    of = PAGES[lang]
    one = stated(lang)
    rule = statement(of["page"], of["rule"], kind="rule", term="")
    told = statement(of["page"], of["told"], kind="fact", term="")
    other = statement(of["page"], of["rule"], segment=3, id="other")
    empty = rule.model_copy(update={"text": " "})
    every = [one.statement, rule, told, other, empty]
    assert said_elsewhere(every, [(one, example(lang))]) == [rule, other]
    assert said_elsewhere(every, []) == [one.statement, rule, told, other]


def test_a_paragraph_that_writes_what_comes_out_says_nothing_elsewhere():
    text = "# Wear\n\nOf 20 mm 8 are gone.\n\nSo the wear is 40 percent.\n\nA fifth is no wear."
    s = statement(text, "Of 20 mm 8 are gone.")
    [one] = stated_in_numbers([s], lambda _: segment(text))
    after, last = statement(text, "So the wear is"), statement(text, "A fifth is no wear.")
    assert said_elsewhere([s, after, last], [(one, example())]) == [last]
    in_letters = example()._replace(result=F(20), written="A fifth")
    assert said_elsewhere([s, after, last], [(one, in_letters)]) == [after]


# ---- a formula, and what it comes to


@pytest.mark.parametrize(
    ("formula", "value"),
    [
        ("(a - b) / a", F(2, 5)),
        ("(a \u2212 b) \u00f7 a \u00d7 100", 40),
        ("-a + 2 * b", 4),
        ("avg(a, b, 1)", 11),
        ("sum(a, b) - min(a, b) - max(a, b)", 0),
        ("round((a - b) / a / 3, 2)", F(13, 100)),
        ("round(2.5)", 3),
        ("round(-2.5)", -3),
        ("floor(a / 3) + ceil(a / 3)", 13),
        ("0.1 + 0.2", F(3, 10)),
    ],
)
def test_a_formula_is_worked_in_whole_fractions(formula, value):
    assert value_of(formula, {"a": F(20), "b": F(12)}) == value


@pytest.mark.parametrize(
    "formula",
    [
        "",
        "c / a",
        "a / (b - 12)",
        "a ** b",
        "a if b else a",
        "a.real",
        "__import__('os')",
        "avg()",
        "max(a, key=b)",
        "a > b",
        "a b",
        "True + a",
        "'a'",
        "a + " * 200 + "a",
    ],
)
def test_what_is_no_calculation_with_the_letters_is_unread(formula):
    assert value_of(formula, {"a": F(20), "b": F(12)}) is None


@pytest.mark.parametrize(
    ("value", "result", "unit", "found"),
    [
        (F(2, 5), "40", "1", "same"),  # a share of its percentage
        (F(40), "0.4", "0.1", "same"),
        (F(-40), "40", "1", "same"),
        (F(9, 11), "81.82", "0.01", "same"),
        (F(45), "0.75", "0.01", "same"),  # minutes of hours
        (F(3, 2), "36", "1", "same"),  # days of hours
        (F(12345), "12.3", "0.1", "same"),  # an amount in thousands
        (F(239, 3), "80", "1", "same"),
        (F(239, 3), "79", "1", "unread"),  # cut off, not rounded
        (F(2, 3), "0.6", "0.1", "unread"),
        (F(3, 5), "40", "1", "another"),
        (F(18, 28), "81.82", "0.01", "another"),
        (F(41), "40", "1", "another"),
        (F(90), "1", "1", "another"),  # minutes: no hour, though within half of one
        (F(0), "40", "1", "another"),
        (None, "40", "1", "unread"),
    ],
)
def test_what_a_formula_comes_to_is_held_to_the_last_digit(value, result, unit, found):
    assert comes_to(value, F(result), F(unit)) == found


def test_two_formulas_of_one_number_are_told_apart_by_other_numbers():
    alike = case({"a": 10, "b": 20, "c": 1, "d": 2}, "0.1", "0.1")
    # By these the average of two shares is the share of two sums.
    assert value_of("avg(c/a, d/b)", alike.numbers) == value_of("(c+d)/(a+b)", alike.numbers)
    assert not one_formula("avg(c/a, d/b)", "(c+d)/(a+b)", alike)
    assert one_formula("(c+d)/(a+b)", "100 * (d + c) / (b + a)", alike)
    # Of other letters they may be of one thing all the same.
    assert one_formula("c / a", "d / b", alike)
    month = case({"a": 30, "b": 22, "c": 8}, "0.7", "0.1")
    assert one_formula("b / a", "b / (b + c)", month)
    # One that is not worked shows nothing.
    assert one_formula("c - c", "a - 10 * c", alike)


# ---- how often a case is worked, and what the readings say together

SAME = Worked("same", "(a - b) / a", F(2, 5))
LEFT = Worked("another", "b / a", F(3, 5))
LEFT_TOO = Worked("another", "100 * b / a", F(60))
LONG = Worked("another", "a / b", F(5, 3))


@pytest.mark.parametrize(
    ("own", "rule", "doubt"),
    [
        ([LEFT], [UNREAD], "own"),
        ([LEFT, UNREAD], [UNREAD, UNREAD], "own"),
        ([LEFT, LEFT], [UNREAD, UNREAD], ""),
        ([LEFT, SAME], [UNREAD, UNREAD], ""),
        ([UNREAD], [LEFT], ""),
        ([SAME], [SAME], ""),
        ([SAME], [UNREAD], ""),
        ([SAME], [LEFT], "rule"),
        ([SAME, SAME], [LEFT, LEFT], ""),
        ([SAME, SAME], [LEFT, SAME], ""),
        ([SAME, UNREAD], [LEFT, UNREAD], "rule"),
    ],
)
def test_what_came_to_another_number_once_is_worked_again(own, rule, doubt):
    of = example()
    assert in_doubt([Read(of, a, b) for a, b in zip(own, rule, strict=True)]) == doubt


@pytest.mark.parametrize(
    ("own", "rule", "together"),
    [
        # Its words hold where they do once, and fail where they do twice.
        ([LEFT, SAME], [UNREAD, UNREAD], (SAME, UNREAD)),
        ([LEFT, LONG], [UNREAD, UNREAD], (LEFT, UNREAD)),
        ([LEFT, UNREAD, UNREAD], [UNREAD] * 3, (UNREAD, UNREAD)),
        # The document's own come to one other number twice.
        ([SAME] * 2, [LEFT, LEFT_TOO], (SAME, LEFT_TOO)),
        ([SAME] * 3, [LEFT, LONG, UNREAD], (SAME, UNREAD)),
        ([SAME] * 3, [LEFT, LONG, LEFT], (SAME, LEFT)),
        ([SAME] * 2, [LEFT, SAME], (SAME, SAME)),
        # Where the statement's fail as well, once says enough.
        ([LEFT, LEFT], [UNREAD, LONG], (LEFT, LONG)),
    ],
)
def test_readings_are_believed_together(own, rule, together):
    of = example()
    found = agreed([Read(of, a, b) for a, b in zip(own, rule, strict=True)])
    assert (found.own, found.rule) == together and found.example is of


# ---- what is made of a statement


@pytest.mark.parametrize(
    ("own", "rule", "came", "asked", "kept"),
    [
        (SAME, SAME, UNREAD, "stands", "stands"),
        (SAME, UNREAD, UNREAD, "stands", "stands"),
        (LEFT, SAME, UNREAD, "quoted", "quoted"),
        (LEFT, LEFT, UNREAD, "quoted", "quoted"),
        (LEFT, LONG, UNREAD, "quoted", "quoted"),
        (LEFT, UNREAD, SAME, "own", "written"),
        (LEFT, UNREAD, LEFT, "own", "quoted"),
        (LEFT, UNREAD, UNREAD, "own", "quoted"),
        (SAME, LEFT, LEFT_TOO, "rule", "apart"),
        (SAME, LEFT, LONG, "rule", "stands"),
        (SAME, LEFT, SAME, "rule", "stands"),
        (SAME, LEFT, UNREAD, "rule", "stands"),
        (UNREAD, SAME, UNREAD, "stands", "stands"),
        (UNREAD, LEFT, UNREAD, "stands", "stands"),
    ],
)
def test_what_is_made_of_a_statement_by_what_its_example_came_to(own, rule, came, asked, kept):
    read = Read(example(), own, rule)
    assert comes(read) == asked
    assert made_of(read, came) == kept


def test_words_that_only_come_to_the_number_by_chance_are_not_the_page_s():
    alike = case({"a": 10, "b": 20, "c": 1, "d": 2}, "0.1", "0.1")
    average = Worked("same", "avg(c/a, d/b)", F(1, 10))
    together = Worked("same", "(c+d)/(a+b)", F(1, 10))
    assert comes(Read(alike, together, average)) == "quoted"
    assert comes(Read(alike, average, average)) == "stands"


@pytest.mark.parametrize("lang", PAGES)
def test_the_words_that_stand_are_put_in_the_statement_s_place(lang):
    of, one = PAGES[lang], stated(lang)
    read = Read(example(lang), LEFT, UNREAD)
    once_more = of["rule"]
    written, quoted = check_of(one, read, once_more, SAME), check_of(one, read, once_more, LEFT)
    assert (written.kept, written.says) == ("written", once_more)
    assert (quoted.kept, quoted.says) == ("quoted", of["result"])
    assert written.was == quoted.was == of["says"]
    held = check_of(one, Read(example(lang), SAME, UNREAD))
    apart = check_of(one, Read(example(lang), SAME, LEFT._replace(by=("s1",))), "", LEFT)
    assert (held.kept, held.says, apart.kept, apart.says) == ("stands", "", "apart", "")
    assert apart.rules == ["s1"]
    beside = one.statement.model_copy(update={"id": "beside"})
    for check, text in ((written, once_more), (quoted, of["result"]), (held, of["says"])):
        [now, same] = as_checked([one.statement, beside], [check])
        assert (now.text, now.term, now.evidence) == (text, of["word"], one.statement.evidence)
        assert now.example_apart is None and same is beside
        assert now.reworded == (text != of["says"])
        # One that says what is put for it already says what was read of it.
        [read_so] = as_checked([one.statement.model_copy(update={"text": text})], [check])
        assert (read_so.text, read_so.reworded) == (text, False)
    [now] = as_checked([one.statement], [apart])
    share = {"en": "60 percent", "ko": "60%", "ja": "60%"}[lang]
    assert (now.text, now.reworded) == (of["says"], False)
    assert now.example_apart == ExampleApart(by_rule=share, written=of["written"][-1])


def test_what_the_rule_comes_to_is_said_in_the_scale_the_page_writes_the_result_in():
    """The page writes the percentage of a share, and no sign of it: "its wear is 40 of 100"."""
    of = case({"a": 20, "b": 12}, "40", written="40")
    check = check_of(stated(), Read(of, SAME, LEFT), "", LEFT)
    assert (check.kept, check.own, check.rule, check.written) == ("apart", "40", "60", "40")


def test_what_a_statement_is_told_apart_by_is_stored_only_where_it_is():
    s = stated().statement
    assert "example_apart" not in s.model_dump(mode="json")
    apart = s.model_copy(update={"example_apart": ExampleApart(by_rule="60", written="40")})
    kept = apart.model_dump(mode="json")
    assert kept["example_apart"] == {"by_rule": "60", "written": "40"}
    assert DocumentStatement.model_validate(kept) == apart
    check = ExampleCheck(statement="s", was="x", kept="stands", written="40")
    assert not {"says", "rules"} & check.model_dump().keys()


@pytest.mark.parametrize(
    ("written", "result", "unit", "value", "own", "there"),
    [
        ("81.82%", "81.82", "0.01", F(3, 4), F(9, 11), "75.00%"),
        ("81.82%", "81.82", "0.01", F(75), F(9, 11), "75.00%"),
        # A share as its percentage, though no sign says so.
        ("81.82", "81.82", "0.01", F(3, 4), F(9, 11), "75.00"),
        ("81.82", "81.82", "0.01", F(75), F(9, 11), "75.00"),
        ("약 1.2만원", "12000", "1000", F(14600), F(12000), "약 1.5만원"),
        ("1억 2,000만 원", "120000000", "10000", F(130000000), F(120000000), "130,000,000 원"),
        ("二万一千円", "21000", "1", F(18500), F(21000), "18,500円"),
        ("90 minutes", "90", "1", F(1), F(3, 2), "60 minutes"),
        ("\u00a31,234.50", "1234.5", "0.01", F(1200), F("1234.5"), "\u00a31,200.00"),
        ("-5%", "5", "1", F(-3, 100), F(-5, 100), "-3%"),
        ("forty", "40", "1", F(33), F(40), "33"),
        ("40\uff05", "40", "1", F(1, 3), F(2, 5), "33%"),
        ("40", "40", "1", F(0), F(40), "0"),
        ("40", "40", "1", None, F(40), ""),
    ],
)
def test_a_number_is_said_as_the_page_writes_its_result(written, result, unit, value, own, there):
    of = case({"a": 1}, result, unit, written)
    assert as_written_there(value, of, own) == there


# ---- what a model is asked, and what is taken of what it says


@pytest.mark.parametrize("lang", PAGES)
def test_the_words_are_asked_of_beside_their_passage(lang):
    of, one = PAGES[lang], stated(lang)
    other = one._replace(statement=one.statement.model_copy(update={"term": " other "}))
    apart = one._replace(page=one.page.replace("20", "30"))
    sent = find_request("Guide.pdf", [one, other, apart], "synthetic")
    assert shown(sent) == {
        "document": "Guide.pdf",
        "passages": [
            {
                "text": one.passage,
                "words": [
                    {"n": 1, "word": of["word"], "sentence": of["result"]},
                    {"n": 2, "word": "other", "sentence": of["result"]},
                ],
            },
            {
                "text": apart.passage,
                "words": [{"n": 3, "word": of["word"], "sentence": of["result"]}],
            },
        ],
    }
    assert sent["toolConfig"]["toolChoice"] == {"tool": {"name": FOUND}}
    assert sent["modelId"] == "synthetic"


@pytest.mark.parametrize("lang", PAGES)
def test_who_works_a_case_is_shown_nothing_that_comes_out(lang):
    of, found = PAGES[lang], example(lang, case="")
    words = f"{of['says']} {of['result']}"
    rule = statement(of["page"], of["rule"], kind="rule", term="")
    named = statement(of["page"], of["rule"])
    asked = [Asked(of["word"], found, words), Asked(of["word"], found)]
    sent = shown(apply_request(asked, [rule, named], "synthetic"))
    first, second = sent["asked"]
    assert first["says"] == without_the_answer(words, found) and "says" not in second
    for each in (first, second):
        assert each["told"] == of["told"] and "case" not in each
        assert [*each["numbers"]] == ["a", "b"] and each["numbers"]["b"].startswith("12 (12")
    said_there = json.dumps([first, second], ensure_ascii=False)
    assert not {8.0, 40.0} & {n.value for n in numbers_in(said_there)}
    assert sent["statements"] == [
        {"n": 1, "says": of["rule"]},
        {"n": 2, "word": "wear", "says": of["rule"]},
    ]
    # By its own words alone, it is not shown the document's.
    assert "statements" not in shown(apply_request(asked[:1], [], "synthetic"))


@pytest.mark.parametrize("lang", PAGES)
def test_the_cases_a_model_finds_are_those_the_pages_write(lang):
    one = stated(lang)
    two = one._replace(statement=one.statement.model_copy(update={"id": "two"}))
    good, bad = said(lang), said(lang, n=2, rough=True)
    answers = {"worked": [good | {"n": 7}, bad, good, said(lang, case="again")]}
    model = Model(**{FOUND: [answers]})
    assert examples_in(model, "Guide.pdf", [one, two], "synthetic") == [(one, example(lang))]


def test_a_case_is_worked_by_the_formula_it_is_given():
    found, page = example(), PAGES["en"]
    rules = [statement(page["page"], page["rule"], id="r1"), statement(page["page"], "A worn")]
    a, b = {"named": "gone", "letters": "a - b"}, {"named": "new", "letters": "a"}
    model = Model(
        **{
            APPLIED: [
                {
                    "formulas": [
                        {"n": 1, "takes": [a, b], "formula": " (a - b) / a "},
                        {"n": 2, "by": [0, 1, 9], "takes": [b], "formula": "b / a"},
                        {"n": 3, "takes": [a, {"named": "x", "letters": " "}], "formula": "b / a"},
                        {"n": 4, "takes": [a], "formula": ""},
                    ]
                }
            ]
        }
    )
    asked = [Asked("wear", found, "x")] * 5
    assert formulas_of(model, asked, rules, "synthetic") == [
        SAME,
        LEFT._replace(by=("r1",)),
        # An amount that nothing tells is made up, whatever came out.
        UNREAD,
        UNREAD,
        UNREAD,
    ]


def test_words_in_doubt_are_written_once_more_beside_what_they_came_to():
    of, one = PAGES["en"], stated()
    unsure = Unsure("wear", example(), of["says"], [one.passage], F(3, 5))
    model = Model(**{WRITTEN: [{"texts": [{"n": 2, "says": " Gone  by new. "}, {"n": 9}]}]})
    model.said[WRITTEN][0]["texts"][1]["says"] = "none"
    assert written_again(model, [unsure, unsure], "synthetic") == ["", "Gone by new."]
    [first, _] = shown(model.requests[0])["figures"]
    assert first == {
        "n": 1,
        "word": "wear",
        "told": of["told"],
        "passages": [one.passage],
        "says": of["says"],
        "comes_to": "1",
        "result": "40 percent",
    }


def test_an_answer_written_as_text_is_read():
    model = Model(**{FOUND: [{"worked": json.dumps([said("en")])}]})
    assert examples_in(model, "Guide.pdf", [stated()], "synthetic") == [(stated(), example())]


@pytest.mark.parametrize("wrote", [{"worked": 3}, {}, None])
def test_an_answer_of_another_form_is_none(wrote):
    model = Model(**{FOUND: [wrote]})
    with pytest.raises(Unanswered):
        examples_in(model, "Guide.pdf", [stated()], "synthetic")
