"""A size among what says that several rows are one thing (core.query.document_one_row.BY_SIZE):
"notes of one tower, one day and one number of strokes are one ringing noted twice". No name in the
words tells whether they mean it so, and a reading that has one is asked of it once. The made-up log
of bells of the one-row tests, in the three languages; what is held is computed on rows."""

from datetime import date, datetime

import pytest
from figure_sql import held_to_words
from test_calculation_one_row import (
    BELLS,
    NOTES,
    counted,
    defined,
    faults,
    kept,
    made,
    one,
    wear,
)
from test_calculation_things import Writes
from test_query_semantics import column

from core.documents.definition_rules import Rule
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.knowledge.model import KnowledgeSnapshot
from core.query import document_calculation as dc
from core.query.document_one_row import BY_SIZE
from core.query.held import HeldDefinition

MAY = (date(2031, 5, 4), date(2031, 5, 5))
AT = datetime(2031, 5, 4, 10)
# The first two are one ringing put in by hand and by the clock; the third is another of that tower
# and day, and the last two one of another day.
ROWS = {
    NOTES: [
        (1, None, "t1", "r1", MAY[0], AT, "R", 10),
        (2, None, "t1", "r2", MAY[0], AT, "M", 10),
        (3, None, "t1", "r1", MAY[0], AT, "R", 12),
        (4, None, "t2", "r1", MAY[1], AT, "R", 7),
        (5, None, "t2", "r1", MAY[1], AT, "R", 7),
    ]
}
# What the rows of one ringing are alike in, a size among it, in words that call it by no name the
# catalog has.
SAME = {
    "en": "Notes of one tower, one day and one count of blows are one ringing put in twice.",
    "ko": "종탑과 날과 친 수가 모두 같은 기록은 두 번 올라와도 한 번의 타종으로 센다.",
    "ja": "塔と日と打った数がすべて同じ記録は、二度入っても一度の打鐘と数える。",
}
# Words that name the size for what is added up once, and not as what the rows are alike in.
ADDED_ONCE = {
    "en": "A tower noted twice on one day rang once, and its Strokes are added once.",
    "ko": "한 종탑을 같은 날 두 번 적었으면 한 번 울린 것이고, Strokes는 한 번만 더한다.",
    "ja": "同じ塔を同じ日に二度書いたら一度鳴ったのであり、Strokesは一度だけ足す。",
}
WORD = {
    "en": ("Blows", "The blows of all the ringings, added up."),
    "ko": ("울린 수", "모든 타종에서 친 수를 더한 것이다."),
    "ja": ("響きの数", "すべての打鐘で打った数を足したものである。"),
}
EACH_LANGUAGE = pytest.mark.parametrize("language", SAME)
SUM = "SUM(notes.strokes)"
OF_ALL = 10 + 10 + 12 + 7 + 7


def of(language: str, said: dict[str, str]) -> DocumentDefinition:
    word, meaning = WORD[language]
    return defined(word, f"{meaning} {said[language]}")


def alike_in(quote: str, *columns: str, **more) -> dict:
    return {"quote": quote, "each": [f"notes.{c}" for c in columns], **more}


class Keeps(Writes):
    """A model that writes one record after another, with what it was told before each."""

    def __init__(self, *records: dict):
        super().__init__(*records)
        self.told: list[str] = []

    def converse(self, **request):
        last = request["messages"][-1]["content"][0]
        self.told.append(last["toolResult"]["content"][0]["text"] if "toolResult" in last else "")
        return super().converse(**request)


def read(model: Keeps, d: DocumentDefinition, *rules: Rule) -> ReadCalculation:
    found = dc.read(model, "m", BELLS, d, [d], "the catalog", list(rules))
    assert model.records == []
    return found


@EACH_LANGUAGE
def test_a_size_the_rows_are_said_to_be_alike_in_is_asked_of_once_and_held(language: str):
    word, clause = of(language, SAME), SAME[language]
    wrote = made(SUM, one_row=alike_in(clause, "tower_id", "day", "strokes"))
    model = Keeps(wrote, wrote, wrote, wrote)  # two readings, each asked once
    found = read(model, word)
    held = HeldDefinition.model_validate(found.held)
    [blows] = held.measures
    assert blows.filters == [one("tower_id", "day", "strokes")]
    assert counted(held, rows=ROWS) == 10 + 12 + 7
    assert counted(HeldDefinition.model_validate(only(word, made(SUM)).held), rows=ROWS) == OF_ALL
    # It is told which column is meant, and that it is no fault of the record.
    assert [bool(x) for x in model.told] == [False, True, False, True]
    assert model.told[1] == model.told[3]
    assert model.told[1].count("\n- ") == 1
    assert "`each` of `one_row` has notes.strokes in it, a size" in model.told[1]
    assert "right as it stands: write the same again" in model.told[1]


def only(d: DocumentDefinition, wrote: dict, *more, view: KnowledgeSnapshot = BELLS):
    found = held_to_words(view, d, [], wrote, *more)
    assert isinstance(found, ReadCalculation) and found.held, found
    return found


@EACH_LANGUAGE
def test_a_name_of_the_size_in_the_words_does_not_answer_for_the_reading(language: str):
    """They name it for what is added once. Kept by it, the two notes of a day that differ in it
    were two ringings: asked, the reading takes it out."""
    clause = ADDED_ONCE[language]
    word = defined("Ringing days", f"{WORD[language][1]} {clause}")
    by_size = kept(None, one_row=alike_in(clause, "tower_id", "day", "strokes"))
    assert list(faults(word, by_size)) == [BY_SIZE]
    of_the_day = kept(None, one_row=alike_in(clause, "tower_id", "day"))
    found = read(Keeps(by_size, of_the_day, of_the_day), word)
    held = HeldDefinition.model_validate(found.held)
    assert held.condition == one("tower_id", "day") and counted(held, rows=ROWS) == 2


@EACH_LANGUAGE
def test_two_readings_that_part_on_the_size_are_settled_by_a_third(language: str):
    word, clause = of(language, SAME), SAME[language]
    whole = made(SUM, one_row=alike_in(clause, "tower_id", "day", "strokes"))
    less = made(SUM, one_row=alike_in(clause, "tower_id", "day"))
    for records, columns in (
        ((whole, whole, less, whole, whole), ("tower_id", "day", "strokes")),
        ((whole, whole, less, less), ("tower_id", "day")),
    ):
        found = read(Keeps(*records), word)
        assert found.held is not None
        [blows] = HeldDefinition.model_validate(found.held).measures
        assert blows.filters == [one(*columns)]


@pytest.mark.parametrize(
    "each", [["strokes"], ["day", "strokes"], ["noted_at", "strokes"], ["day"]]
)
def test_a_size_with_no_thing_beside_it_tells_none_however_often_it_is_written(each: list[str]):
    word = of("en", SAME)
    wrote = made(SUM, one_row=alike_in(SAME["en"], *each))
    assert list(faults(word, wrote)) == ["one_row_of_no_thing"]
    again = held_to_words(BELLS, word, [], wrote, (), None, frozenset({BY_SIZE}))
    assert [f.code for f in again] == ["one_row_of_no_thing"]


def test_a_size_beside_the_day_of_rows_of_no_thing_is_asked_of_as_beside_a_key():
    """Nothing but their day tells which of them are one. The size alone tells it of none."""
    view = wear(column("day", "date", "time", label="Day"))
    clause = "Looks of one day that found as much worn are one look."
    word = defined("Worn away", "How much was worn on all the days, added up.", clause)

    def alike(*columns: str) -> dict:
        each = [f"wear.{c}" for c in columns]
        return made("SUM(wear.worn)", one_row={"quote": clause, "each": each})

    assert list(faults(word, alike("worn"), view=view)) == ["one_row_of_no_thing"]
    assert list(faults(word, alike("day", "worn"), view=view)) == [BY_SIZE]
    found = only(word, alike("day", "worn"), (), None, frozenset({BY_SIZE}), view=view)
    looks = [(1, MAY[0], AT, "A", 5), (2, MAY[0], AT, "B", 5), (3, MAY[0], AT, "B", 7)]
    figure = HeldDefinition.model_validate(found.held)
    assert counted(figure, view, {"bells.wear": looks}) == 5 + 7


def test_the_size_is_asked_of_with_all_else_that_does_not_hold():
    """It is of no thing the words have to name; what tells the thing is, as before."""
    clause = "Of each tower the notes of one day are one ringing."
    word = defined("Blows", f"{WORD['en'][1]} {clause}")
    of_ringer = made(SUM, one_row=alike_in(clause, "ringer_id", "day", "strokes"))
    told = faults(word, of_ringer)
    assert list(told) == ["one_row_unsaid", BY_SIZE]
    assert "notes.ringer_id" in told["one_row_unsaid"]
    assert "strokes" not in told["one_row_unsaid"]
    of_tower = made(SUM, one_row=alike_in(clause, "tower_id", "day", "strokes"))
    assert list(faults(word, of_tower)) == [BY_SIZE]


def test_a_reading_left_open_by_a_rule_alone_is_so_with_a_size_it_was_not_asked_of():
    """Of a rule one reading calls unwritten and the two others write, those two are held. What a
    size would only be asked of says nothing of that."""
    word, clause = of("en", SAME), SAME["en"]
    by_size = {"one_row": alike_in(clause, "tower_id", "day", "strokes")}
    rung = Rule("Only ringings noted as rung are counted.")
    state = {"table": NOTES, "column": "state", "value": "R", "words": "rung"}
    whole = made(f"{SUM} FILTER (WHERE notes.state = 'R')", codes=[state], **by_size)
    writes = whole | {"rules": [{"n": 1, "use": "computed"}]}
    unwritten = whole | {"rules": [{"n": 1, "use": "unwritten"}]}
    found = read(Keeps(unwritten, writes, writes, writes, writes), word, rung)
    assert found.held is not None and found.why == ""
    assert counted(HeldDefinition.model_validate(found.held), rows=ROWS) == 10 + 12 + 7
