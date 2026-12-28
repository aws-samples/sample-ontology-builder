"""Classes one row may be two of (core.query.class_rows.of_two): held in the order they are
written, a row is of the first alone, and the later is counted without the rows both fit, though
no word put them in an order. Told of a definition before it is held, in the project's languages
(core.query.document_calculation). Synthetic tables and wording; the models are fakes."""

import random

import pytest
from test_calculation_reading import PLANT, definition
from test_held_classes import NUMBERS, SITE, a_site, band, classes, compared, made, of
from test_open_classes import Reads
from test_query_semantics import run

from core.knowledge.document_definitions import ReadCalculation
from core.query import class_rows
from core.query import document_calculation as dc
from core.query.class_rows import of_two
from core.query.held import HeldDefinition
from core.query.same_figures import _holds

HOT, LATE = of("score", ">=", "10"), of("late", ">", "0")
FROM_MAY = ("since", of("note", ">=", "2031-05-01"))


def two(*branches: tuple[str, dict]) -> list[tuple[str, str]]:
    return of_two(classes("X", *branches).labels, NUMBERS)


@pytest.mark.parametrize(
    "branches",
    [
        # Two things to say of one row.
        [("high", HOT), ("late", LATE)],
        [("high", {"any_of": [HOT, of("grade", "=", "A")]}), ("low", of("score", "<", "10"))],
        [("good", of("grade", "in", ["A", "B"])), ("poor", of("grade", "in", ["B", "C"]))],
        [("good", of("grade", "=", "A")), ("told", of("note", "is not null", ""))],
        [("high", HOT), ("much", compared(">", 2))],
        # Two bands of one number with more than an end in common.
        [("some", of("score", "between", ["1", "4"])), ("few", of("score", "<", "2.5"))],
        [("some", {"all_of": [LATE, HOT]}), ("few", {"all_of": [LATE, of("score", "<", "12")]})],
        # Ranges of one number, and another number of one of them.
        [("high", {"all_of": [HOT, LATE]}), ("some", of("score", "between", ["5", "20"]))],
        # A class of no row: all of it is called by the name before it.
        [("over 5", of("score", ">", "5")), ("over 8", of("score", ">", "8"))],
        [("graded", of("grade", "is not null", "")), ("best", of("grade", "=", "A"))],
        [("over 5", of("score", ">", "5")), ("nine", of("score", "in", ["9", "9.5"]))],
        [("early", of("note", "<", "2031-05-01")), ("may", of("note", "<=", "2031-04-30T12:00"))],
        [("early", of("note", "<=", "2031-05-01")), FROM_MAY, ("odd", HOT)],
    ],
)
def test_two_classes_a_row_may_be_of_are_told(branches):
    names = [name for name, _ in branches]
    if len(names) == 2:
        assert two(*branches) == [tuple(names)]
    else:  # each with the last
        assert two(*branches) == [(names[0], names[2]), (names[1], names[2])]


@pytest.mark.parametrize(
    "branches",
    [
        # A scale: limits of one number, one after another or with an end in common.
        [("high", of("score", ">=", "9")), ("fair", of("score", ">=", "5"))],
        [("low", of("score", "between", ["0", "5"])), ("fair", of("score", "between", ["5", "9"]))],
        [
            ("low", {"all_of": [LATE, of("score", "<=", "5")]}),
            ("fair", {"all_of": [of("score", "between", ["5", "9"]), LATE]}),
        ],
        # What the one holds the other leaves out.
        [("high", HOT), ("late", {"all_of": [LATE, {"none_of": [HOT]}]})],
        [("high", HOT), ("late", {"all_of": [LATE, {"none_of": [LATE, of("score", ">=", "8")]}]})],
        [
            ("bad", {"any_of": [of("late", ">=", "15"), of("score", "<", "6")]}),
            ("good", {"all_of": [of("score", ">=", "9"), of("late", "<", "15")]}),
            ("fair", {"all_of": [of("score", ">=", "6"), of("late", "<", "15")]}),
        ],
        [("best", of("grade", "=", "A")), ("other", of("grade", "!=", "a"))],
        [
            ("good", of("grade", "in", ["A", "B"])),
            ("other", of("grade", "not in", ["A", "B", "D"])),
        ],
        [("none", of("grade", "is null", "")), ("told", of("grade", "is not null", ""))],
        [("none", of("late", "is null", "")), ("late", LATE)],
        [("none", of("grade", "is null", "")), ("best", of("grade", "=", "A"))],
        [("high", HOT), ("few", of("score", "in", ["1", "2"]))],
        [("few", of("score", "in", ["1", "2"])), ("high", HOT)],
        # A part of the later one, which is then what that one is of the others.
        [("late and high", {"all_of": [LATE, HOT]}), ("late", LATE)],
        [("best", of("grade", "=", "A")), ("good", of("grade", "in", ["A", "B"]))],
        [("best", of("grade", "=", "A")), ("graded", of("grade", "is not null", ""))],
        [("best", of("grade", "=", "A")), ("not bad", of("grade", "not in", ["C", "D"]))],
        [("over 8", of("score", ">", "8")), ("not low", {"none_of": [of("score", "<", "3")]})],
        # Days and times.
        [("before", of("note", "<", "2031-05-01")), FROM_MAY],
        [("to April", of("note", "<=", "2031-04-30T23:59")), FROM_MAY],
        [("May", of("note", "between", ["2031-05-01", "2031-05-31"])), FROM_MAY],
        # One name twice is one class.
        [("odd", HOT), ("odd", LATE)],
    ],
)
def test_classes_that_are_told_apart_are_not(branches):
    assert two(*branches) == []


def test_a_condition_of_too_many_ways_is_left_as_it_is(monkeypatch):
    either = {"any_of": [of("score", "=", str(n)) for n in range(6)]}
    pair = [("a", {"all_of": [either, {"any_of": [LATE, HOT]}]}), ("b", of("grade", "=", "A"))]
    assert two(*pair) == [("a", "b")]
    monkeypatch.setattr(class_rows, "_MOST_WAYS", 11)
    assert two(*pair) == []
    assert two(("a", either), pair[1]) == [("a", "b")]
    monkeypatch.setattr(class_rows, "_MOST_WAYS", 5)
    assert two(("a", either), pair[1]) == []


@pytest.mark.parametrize("seed", range(6))
def test_no_row_is_of_two_classes_that_are_not_told(seed):
    """Whatever the conditions. A row of both is then of a class within the later one, or at the
    end two bands share; and of two that are told, one row or another is of both."""
    c, seen, shown, alone = random.Random(seed), 0, 0, 0
    for _ in range(250):
        says = c.choice([made, band])
        d = classes("X", ("a", says(c)), ("b", says(c)))
        first, later = (b.when for b in d.labels.branches)
        rows = [a_site(c) for _ in range(80)]
        one, other = ({i for i, row in enumerate(rows) if _holds(w, row)} for w in (first, later))
        if of_two(d.labels, NUMBERS):
            shown, alone = shown + bool(one & other), alone + 1
            continue
        seen += 1
        ends = {rows[i][SITE, "score"] for i in one & other}
        assert not ends or one <= other or len(ends) == 1, d.labels
        assert not other < one or not other, d.labels
    assert seen > 50 and alone > 50 and shown > 0.6 * alone


# ---- of a definition ------------------------------------------------------------------

# Two things a document says of one check, and what puts the one before the other.
SAID = {
    "en": (
        "Check names",
        "A check with heat over 80 is a hot check. A check with noise over 5 is a loud check.",
        ("hot check", "loud check"),
        "One that is both is a hot check.",
    ),
    "ko": (
        "점검 이름",
        "heat가 80을 넘는 점검은 뜨거운 점검이고, noise가 5를 넘는 점검은 시끄러운 점검이다.",
        ("뜨거운 점검", "시끄러운 점검"),
        "둘 다에 드는 점검은 뜨거운 점검으로 부른다.",
    ),
    "ja": (
        "点検の呼び名",
        "heatが80を超える点検は熱い点検、noiseが5を超える点検はうるさい点検と呼ぶ。",
        ("熱い点検", "うるさい点検"),
        "両方に当たる点検は熱い点検とする。",
    ),
}
ROWS = {
    "plant.checks": [("c1", "m", 90.0, 1.0), ("c2", "m", 90.0, 9.0), ("c3", "m", 10.0, 9.0)],
}


def named(language: str, *, loud: str = "checks.noise > 5") -> dict:
    hot, other = SAID[language][2]
    each = [{"name": hot, "condition": "checks.heat > 80"}, {"name": other, "condition": loud}]
    return {"kind": "classes", "classes": each}


@pytest.mark.parametrize("language", sorted(SAID))
def test_names_a_row_may_have_two_of_are_told_and_held_once_the_words_say_which(language):
    word, says, (hot, loud), first = SAID[language]
    [fault] = dc.held_to_words(PLANT, definition(word, says), [], named(language))
    assert fault.code == "classes_overlap" and f"{hot!r} and {loud!r}" in fault.said
    # Where they say which it is, that is written; and each row is counted under its name.
    d = definition(word, says, first)
    apart = named(language, loud="checks.noise > 5 AND NOT (checks.heat > 80)")
    found = dc.held_to_words(PLANT, d, [], apart)
    assert isinstance(found, ReadCalculation) and found.held, found
    held = dc.alone(HeldDefinition.model_validate(found.held))
    assert sorted(run(PLANT, held, ROWS)) == sorted([(hot, 2), (loud, 1)])
    # Told once, a reading that writes the same again holds nothing.
    found = dc.read(Reads(*[named(language)] * 4), "m", PLANT, d, [d], "the catalog")
    assert (found.held, found.why) == (None, "classes_overlap")


@pytest.mark.parametrize("language", sorted(SAID))
def test_what_such_a_row_is_called_is_asked_where_the_words_do_not_say(language):
    word, says, (hot, _), _ = SAID[language]
    lack = {"name": hot, "why": "other", "asks": f"{hot}?"}
    asks = {"kind": "none", "missing": [lack]}
    d = definition(word, says)
    model = Reads(named(language), asks)
    found = dc.read(model, "m", PLANT, d, [d], "the catalog")
    assert (found.held, found.why) == (None, "open")
    assert [x.asks for x in found.lacks] == [f"{hot}?"]


REST = {"en": "any other check", "ko": "그 밖의 점검", "ja": "それ以外の点検"}


@pytest.mark.parametrize("language", sorted(SAID))
def test_classes_that_end_in_all_the_other_rows_may_be_gone_down_in_turn(language):
    """What stands before is what a row of both is called then: asked of once, and no more."""
    word, says, (hot, loud), _ = SAID[language]
    d = definition(word, says, REST[language])
    rest = {"name": REST[language], "rest": REST[language]}
    wrote = named(language)
    wrote = {**wrote, "classes": [*wrote["classes"], rest]}
    [fault] = dc.held_to_words(PLANT, d, [], wrote)
    assert fault.code == "classes_overlap" and "in turn" in fault.said
    model = Reads(*[wrote] * 4)
    found = dc.read(model, "m", PLANT, d, [d], "the catalog")
    assert not model.records and found.held is not None
    held = dc.alone(HeldDefinition.model_validate(found.held))
    rows = {"plant.checks": [*ROWS["plant.checks"], ("c4", "m", 10.0, 1.0)]}
    assert sorted(run(PLANT, held, rows)) == sorted([(hot, 2), (loud, 1), (REST[language], 1)])
    [fault] = dc.held_to_words(PLANT, definition(word, says), [], named(language))
    assert "in turn" not in fault.said and not fault.asks


def test_the_grades_of_one_number_stay_in_the_order_they_are_written():
    d = definition("Wear", "Heat over 80 is worn, over 40 is used.")
    each = [("worn", "checks.heat > 80"), ("used", "checks.heat > 40")]
    wrote = {"kind": "classes", "classes": [{"name": n, "condition": w} for n, w in each]}
    assert dc.held_to_words(PLANT, d, [], wrote).held is not None
    # Written the other way round, none is ever worn.
    [fault] = dc.held_to_words(PLANT, d, [], {**wrote, "classes": wrote["classes"][::-1]})
    assert fault.code == "classes_overlap" and "'used' and 'worn'" in fault.said
