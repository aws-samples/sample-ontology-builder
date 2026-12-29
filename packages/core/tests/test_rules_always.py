"""What a document says of a word that is so whatever is asked of it: which rows it does not count,
and what the word is. A reading that leaves that to whoever asks, who names a day and a group and
is told of neither, is asked of it once. A hotel's stays; the models are fakes."""

from typing import Any

import pytest
from figure_sql import answered, held_to_words
from test_asked_relations import BY_COPY, BY_DESK, asking, charge, library, rows, which
from test_calculation_rules import TAKINGS, bears, called_so, definition, said, stay
from test_open_classes import Reads
from test_query_semantics import run
from test_rule_numbers import HOTEL, wrote
from test_same_rows import measured

from core.documents.bearings import Bearing
from core.documents.definition_rules import Rule, always_so
from core.documents.model import DocumentStatement, StatementShape
from core.knowledge.document_definitions import ReadCalculation, together
from core.query import document_calculation as dc
from core.query.held import HeldDefinition

# A figure, a rule of its document by which some rows are not counted and that names no code of
# the catalog, one that says which are and of none that they are not, and one of a day.
NO_CODE = {
    "en": (
        "Takings",
        "Takings are the prices of the stays added up.",
        "A stay whose guests never came is no part of them.",
        "Every stay whose guests came is counted.",
        "A stay is of the day its guests were due.",
    ),
    "ko": (
        "매출",
        "매출은 숙박 요금을 모두 더한 값이다.",
        "손님이 끝내 오지 않은 숙박은 넣지 않는다.",
        "손님이 온 숙박은 모두 센다.",
        "숙박은 손님이 오기로 한 날의 것이다.",
    ),
    "ja": (
        "売上",
        "売上は宿泊料金をすべて足した額である。",
        "客が来なかった宿泊は入れない。",
        "客が来た宿泊はすべて数える。",
        "宿泊は客が来るはずだった日のものである。",
    ),
}
WHOLE = "SUM(stays.price)"
CAME = f"{WHOLE} FILTER (WHERE stays.came_at IS NOT NULL)"
NIGHTS = {
    "hotel.stays": [
        stay("a", "D", came="10:00:00", guests=1, price=10.0),
        stay("b", "D", came="11:00:00", guests=1, price=20.0),
        stay("c", "B", guests=4, price=60.0),
    ]
}


def negated(statement: DocumentStatement) -> DocumentStatement:
    return statement.model_copy(update={"shape": StatementShape(negated=True)})


@pytest.mark.parametrize("language", NO_CODE)
def test_what_is_so_of_a_word_whatever_is_asked_is_what_it_is_and_what_it_does_not_count(language):
    word, says, never, counted, of_a_day = NO_CODE[language]
    other = f"{word} 2"
    page = [
        said(1, "metric", says, word),
        said(2, "definition", f"{says} (2)", other),
        negated(said(3, "rule", never)),
        said(4, "rule", counted),
        negated(said(5, "rule", of_a_day)),
        negated(said(6, "rule", f"{never} (2)")),
        negated(said(7, "rule", f"{never} (3)")),
        # What a rule or a fact calls by the word is no sentence that says what it is.
        said(8, "fact", f"{word}!", word),
        said(9, "rule", f"{word}?", word),
        said(10, "metric", f"{says} (3)", word.upper()),
    ]
    bearings = bears(
        Bearing(statement="s3", on=["s1"], role="counts"),
        Bearing(statement="s4", on=["s1"], role="counts"),
        Bearing(statement="s5", on=["s1"], role="date"),
        Bearing(statement="s6", on=["s2"], role="counts"),
        Bearing(statement="s7", every=True, role="counts"),
    )
    assert always_so(page, bearings, [word]) == {says, f"{says} (3)", never}
    assert always_so(page, bearings, [other]) == {f"{says} (2)", f"{never} (2)"}
    # Which of those that repeat are not counted is one of its rows too; and of a statement whose
    # shape nobody read it is not known.
    once = bears(Bearing(statement="s3", on=["s1"], role="once"))
    assert never in always_so(page, once, [word])
    unread = [s.model_copy(update={"shape": None}) for s in page]
    assert always_so(unread, bearings, [word]) == {says, f"{says} (3)"}


def read(
    d: Any, rules: list[Rule], *records: dict, view: Any = HOTEL
) -> tuple[Any, Any, list[str]]:
    """What readings of `d` hold comes to on those nights, the reading, and what they were told."""
    model = Reads(*records)
    found = dc.read(model, "m", view, d, [d], "the catalog", rules)
    assert not model.records and found.held is not None, found
    told = [
        block["toolResult"]["content"][0]["text"]
        for messages in model.asked
        for block in messages[-1]["content"]
        if "toolResult" in block
    ]
    [row] = run(view, dc.alone(HeldDefinition.model_validate(found.held)), NIGHTS)
    return row[-1], found, told


@pytest.mark.parametrize("language", NO_CODE)
def test_rows_never_counted_are_left_to_whoever_asks_only_where_that_is_said_twice(language):
    """The rule named no code, and both readings called it the question's to say: those it says
    are not counted were (2026-12-28)."""
    word, says, never, _, of_a_day = NO_CODE[language]
    d = definition(word, says, kind="metric")
    rules = [Rule(of_a_day), Rule(never, counts=True, always=True)]
    left, kept = (
        wrote(word, sql, "asked", use) for sql, use in ((WHOLE, "asked"), (CAME, "computed"))
    )
    [fault] = held_to_words(HOTEL, d, [], left, rules)
    assert fault.code == "always_left" and fault.asks
    assert f"(rule 2: {never})" in fault.said and of_a_day not in fault.said
    number, found, told = read(d, rules, left, kept, kept)
    assert (number, found.asked, found.left_again, len(told)) == (30.0, [1], [], 1)
    # One that says so again is taken at its word, and that it was asked is kept with it.
    number, found, told = read(d, rules, left, left, left, left)
    assert (number, found.asked, found.left_again, len(told)) == (90.0, [1, 2], [2], 2)
    # One that is of nothing the word always is, is so by the first word, as it was.
    number, found, told = read(d, [Rule(of_a_day), Rule(never)], left, left)
    assert (number, found.asked, found.left_again, told) == (90.0, [1, 2], [], [])


# A word, the sentence it is read from, and another that says how the number of several is made.
OF_A_GROUP = {
    "en": (
        "Usual price",
        "The usual price is the average of the prices of the stays.",
        "The usual price of a house is its prices added up over all its guests.",
    ),
    "ko": (
        "평균 요금",
        "평균 요금은 숙박 요금의 평균이다.",
        "한 집의 평균 요금은 그 집의 요금을 모두 더해 손님 수로 나눈 값이다.",
    ),
    "ja": (
        "平均料金",
        "平均料金は宿泊料金の平均である。",
        "一つの宿の平均料金は、その宿の料金をすべて足して客の数で割った額である。",
    ),
}
OF_STAYS, OF_GUESTS = "AVG(stays.price)", "SUM(stays.price) / SUM(stays.guests)"


@pytest.mark.parametrize("language", OF_A_GROUP)
def test_a_sentence_that_says_what_the_word_is_is_left_to_whoever_asks_only_where_said_twice(
    language,
):
    """How the number of a group is made was said to be the group's, which a question names, and
    it was made of all the rows at once (2026-12-28)."""
    word, says, of_a_group = OF_A_GROUP[language]
    d = definition(word, says, kind="metric")
    rules = [Rule(of_a_group, always=True)]
    left, kept = wrote(word, OF_STAYS, "asked"), wrote(word, OF_GUESTS, "computed")
    number, found, told = read(d, rules, left, kept, kept)
    assert (number, found.asked, found.left_again, len(told)) == (15.0, [], [], 1)
    number, found, told = read(d, rules, left, left, left, left)
    assert (number, found.asked, found.left_again, len(told)) == (30.0, [1], [1], 2)
    # So of the statements of a word its document says in several places: each is of the word.
    both = together([definition(word, x, kind="metric") for x in (says, of_a_group)])
    stated = [{"n": 1, "use": "computed"}, {"n": 2, "use": "asked"}]
    [fault] = held_to_words(HOTEL, both, [], wrote(word, OF_STAYS, stated=stated), [])
    assert fault.code == "always_left" and f"statement 2: {of_a_group}" in fault.said
    assert says not in fault.said
    stated[1] = {"n": 2, "use": "computed"}
    assert isinstance(
        held_to_words(HOTEL, both, [], wrote(word, OF_GUESTS, stated=stated), []), ReadCalculation
    )


def test_a_rule_asked_of_by_the_code_it_names_is_not_asked_of_twice():
    view = called_so({"hotel.stays": "called off"})
    named = Rule("A stay called off is no part.", counts=True, always=True)
    unnamed = Rule(NO_CODE["en"][2], counts=True, always=True)
    left = wrote("Takings", WHOLE, "asked", "asked")
    found = held_to_words(view, TAKINGS, [], left, [named, unnamed])
    assert [f.code for f in found] == ["rows_left", "always_left"]
    assert "rule 1: " not in found[1].said and "rule 2: " in found[1].said
    # Each is asked together the first time, so that one answer is one for both.
    answered = found[0].asks | found[1].asks
    whole = held_to_words(view, TAKINGS, [], left, [named, unnamed], None, answered)
    assert isinstance(whole, ReadCalculation) and whole.left_again == [1, 2]
    [fault] = held_to_words(view, TAKINGS, [], left, [named, unnamed], None, found[0].asks)
    assert fault.code == "always_left" and "rule 1: " not in fault.said


def test_a_rule_that_changes_nothing_or_is_not_written_is_asked_of_as_it_was():
    never = Rule(NO_CODE["en"][2], counts=True, always=True)
    for use in ("computed", "unchanged"):
        found = held_to_words(HOTEL, TAKINGS, [], wrote("Takings", WHOLE, use), [never])
        assert isinstance(found, ReadCalculation) and found.left_again == []
    found = held_to_words(HOTEL, TAKINGS, [], wrote("Takings", WHOLE, "unwritten"), [never])
    assert isinstance(found, ReadCalculation) and found.why == "open"


def test_only_what_every_reading_left_again_is_left():
    """Of two readings of one number, one may say the rule is no more than the day's."""
    rules = [Rule(NO_CODE["en"][2], counts=True, always=True)]
    left, same = (wrote("Takings", WHOLE, use) for use in ("asked", "unchanged"))
    _, found, _ = read(TAKINGS, rules, left, left, same)
    assert (found.asked, found.left_again) == ([], [])


def test_a_long_rule_is_told_by_how_it_begins():
    never = Rule("  A stay " + "whose guests never came " * 9 + "is no part of them.", always=True)
    [fault] = held_to_words(HOTEL, TAKINGS, [], wrote("Takings", WHOLE, "asked"), [never])
    assert "(rule 1: A stay whose guests never came whose" in fault.said
    assert "…)" in fault.said and "is no part of them" not in fault.said


def test_a_reading_that_leaves_one_and_doubts_another_is_none_for_what_it_is_only_asked():
    """It was asked nothing yet: two that say the other rule is carried out answer for it."""
    never = Rule(NO_CODE["en"][2], counts=True, always=True)
    other = Rule("Takings are told of by the house.")

    def saying(use: str) -> dict:
        return wrote("Takings", WHOLE, "asked", use)

    _, found, told = read(TAKINGS, [never, other], saying("unwritten"), *[saying("computed")] * 4)
    assert found.left_again == [1] and len(told) == 2


def test_a_question_of_relations_that_are_one_is_not_held_back_by_what_would_be_asked():
    """All it asks is which of two branches, and each loan's are one: what it leaves so to whoever
    asks was asked of none of its readings, and it is held as it stands."""
    never = Rule("A loan nobody came for has no charge.", counts=True, always=True)
    view, wrote_ = measured(library(), rows()), asking(which(BY_COPY, BY_DESK))
    wrote_ |= {"rules": [{"n": 1, "use": "asked"}]}
    told = []

    def ask(messages: list[dict[str, Any]], _asked: object) -> dict:
        told.append(messages)
        return answered({"messages": messages}, wrote_)

    found = dc._once(ask, view, charge(), [], [never], {})
    assert isinstance(found, ReadCalculation) and found.held is not None, found
    assert (found.asked, len(found.settled), len(told)) == ([1], 1, 1)


def test_what_a_reading_is_kept_by_does_not_say_that_a_rule_is_always_so():
    rule = Rule("None called off.", "none", "Guide.pdf", "Beds", "", counts=True, steps=True)
    kept = ("None called off.", "none", "Guide.pdf", "Beds", "", True, True)
    marked = rule._replace(always=True)
    assert rule.kept_by() == marked.kept_by() == kept
    # Nor is the model told of it before it leaves one: what it is given is what it was.
    assert dc._given(TAKINGS, [], [rule], {}) == dc._given(TAKINGS, [], [marked], {})
