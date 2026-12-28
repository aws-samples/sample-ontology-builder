"""What was held of a definition over a later reading of it that holds nothing
(core/query/read_again.py): whether that one finds anything in the rules it was given besides, by
its own marks and by what it asks. The models are fakes."""

import pytest
from test_calculation_reading import PLANT, STRAIN, Writes, col, definition, figure, op
from test_calculation_rules import HOTEL, uses, where
from test_query_semantics import snapshot

from core.documents.definition_rules import Rule
from core.knowledge.document_definitions import CalculationLack, ReadCalculation
from core.query import document_calculation as dc
from core.query.definition_choice import definitions_said
from core.query.read_again import may_say_more, nothing_in

HELD = ReadCalculation(
    held={
        **{"id": dc.document_id("guide", "Full"), "term": "Full", "words": "-", "whole": True},
        **{"kind": "condition", "table": "hotel.stays", "condition": where(">", "6", "guests")},
    },
    checks=dc.CHECKS,
)


def asks(question: str, why: str = "other", carried=()) -> ReadCalculation:
    lack = CalculationLack(name="-", why=why, asks=question)
    return ReadCalculation(why="open", lacks=[lack], carried=[*carried])


# A rule that is new, a question of what is in it, one of what was given before as well, and one of
# neither.
BY = {
    "number": {
        "en": ("A hut of 3 is none.", "Is a hut of 3 one?", "Is a hut of 6 one?"),
        "ko": ("3명이 묵은 곳은 세지 않는다.", "3명이면 셉니까?", "6명이면 셉니까?"),
        "ja": ("3人の所は数えない。", "3人なら数えますか。", "6人なら数えますか。"),
    },
    "day": {
        "en": ("Since April 2031 cots are out.", "Which since April 2031?", "Which since 2034?"),
        "ko": ("2031년 4월부터 간이 자리는 뺀다.", "2031년 4월부터 뺍니까?", "2034년에도 뺍니까?"),
        "ja": ("2031年4月から簡易の寝床は除く。", "2031年4月からですか。", "2034年もですか。"),
    },
    "word": {
        "en": ("A Night guest is told apart.", "Is it of a Night guest?", "Is it of a hut?"),
        "ko": ("밤손님은 따로 적는다.", "밤손님을 셉니까?", "산장을 셉니까?"),
        "ja": ("夜の客は別に書く。", "夜の客を数えますか。", "山小屋を数えますか。"),
    },
}
NIGHT_GUEST = {"en": "Night guest", "ko": "밤손님", "ja": "夜の客"}
FULL = {
    "en": "A hut of over 6 lodgers is full.",
    "ko": "묵은 이가 6명을 넘는 산장.",
    "ja": "泊まりが6人を超える山小屋。",
}


@pytest.mark.parametrize("lang", FULL)
@pytest.mark.parametrize("by", BY)
def test_a_question_of_what_only_the_new_rules_say_is_heard(by, lang):
    says, of_it, of_none = BY[by][lang]
    said = definitions_said(snapshot([]), [NIGHT_GUEST[lang]])
    new, known = [(2, Rule(says))], [FULL[lang]]
    assert nothing_in(new, known, HELD, asks(of_none), said)
    assert not nothing_in(new, known, HELD, asks(of_it), said)
    # Said before as well, it is no news: but for a word told of elsewhere, or a rule of another.
    assert nothing_in(new, [*known, says], HELD, asks(of_it), said)
    for told in ({"of": "Memo.pdf"}, {"about": NIGHT_GUEST[lang]}):
        beside = [(2, Rule(says, **told))]
        assert nothing_in(beside, [*known, says], HELD, asks(of_it), said) is (by != "word")
    # Told of the word, whatever it says itself.
    about = [(2, Rule("It is told apart.", about=NIGHT_GUEST[lang]))]
    assert nothing_in(about, known, HELD, asks(of_it), said) is (by != "word")


@pytest.mark.parametrize(
    ("after", "nothing"),
    [
        (asks("?"), True),
        (asks("?", carried=[1]), True),  # of one it was read with before
        (asks("?", carried=[1, 2]), False),
        (asks("?", why="no_column"), True),
        (asks("?", why="operation"), False),
        (asks("?", why="which_rows"), False),
        (asks("?", why="which_join"), False),
        (ReadCalculation(why="open"), False),  # read before the marks were kept
        (ReadCalculation(why="readings_apart", carried=[]), True),
        (HELD.model_copy(update={"carried": []}), False),
    ],
)
def test_what_it_says_of_the_new_rules_itself_goes_first(after, nothing):
    new = [(2, Rule("A cot is a mattress."))]
    assert nothing_in(new, ["-"], HELD, after, lambda _text: []) is nothing


def test_with_no_rule_that_is_new_it_finds_nothing():
    assert nothing_in([], ["-"], HELD, asks("Of 3?", carried=[1, 2]), lambda text: [text])


@pytest.mark.parametrize(
    ("held", "more"),
    [
        ({"kind": "figure", "figure": {"table": "t", "column": "heat"}}, True),
        ({"kind": "figure", "figure": {"op": "*", "args": []}}, False),
        ({"kind": "condition", "condition": {"table": "t", "column": "heat"}}, False),
        ({"kind": "classes", "labels": {"branches": []}}, False),
        (None, False),
    ],
)
def test_a_column_as_it_stands_alone_is_read_again_for_what_its_sizes_are_called(held, more):
    assert may_say_more(ReadCalculation(held=held)) is more


NONE = {"kind": "none", "missing": [{"name": "-", "why": "other", "asks": "Which?"}]}


@pytest.mark.parametrize(
    ("wrote", "carried"),
    [
        (uses("unchanged", "unchanged", "unchanged"), []),
        (uses("unchanged", "asked", "computed"), [2, 3]),
        # One it says nothing of may be what it asks.
        (uses("unchanged"), [2, 3]),
        ([], [1, 2, 3]),
        (None, [1, 2, 3]),
        ("no list", [1, 2, 3]),
        (["no use"], [1, 2, 3]),
        # As text, as a model may write a list.
        ('[{"n": 3, "use": "unchanged"}]', [1, 2]),
    ],
)
def test_what_is_not_held_keeps_which_rules_it_does_not_say_to_change_nothing(wrote, carried):
    rules = [Rule(says) for says in ("A cot is a mattress.", "It is told.", "It is warm.")]
    model = Writes()
    model.records = [NONE | {"rules": wrote}] * 9  # one of no form is told of it, and asked again
    found = dc.read(model, "m", HOTEL, STRAIN, [], "the catalog", rules)
    assert found.held is None and found.carried == carried


def test_of_several_readings_each_has_to_say_so():
    """Three that part: a rule one of them takes up may be what they part on."""
    rules = [Rule("A cot is a mattress."), Rule("It is told.")]
    marks = (
        uses("unchanged", "unchanged"),
        uses("unchanged", "asked"),
        uses("unchanged", "unchanged"),
    )
    model = Writes(*(figure(op(sign, col("heat"), col("noise"))) for sign in "+-*"))
    for record, used in zip(model.records, marks, strict=True):
        record["rules"] = used
    strain = definition("Strain", "Strain is made of the heat and the noise of a check.")
    found = dc.read(model, "m", PLANT, strain, [], "the catalog", rules)
    assert (found.why, found.carried, len(model.asked)) == ("readings_apart", [2], 3)
