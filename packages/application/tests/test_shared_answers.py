"""What was found for a question that one definition of a document leaves open is found for each
that asks the same (`share` of application/documents/open_questions.py, which questions do:
core/documents/same_questions.py), and is read with it (calculation_readings.py)."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from application.documents import calculation_readings as module
from application.documents import open_questions
from application.documents.calculation_readings import CalculationReader
from core.documents import same_questions
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation

sys.path.insert(0, str(Path(__file__).parent))
from test_calculation_readings import registered, ruled
from test_open_questions import KNOWN, Model, asking, held, reader, unruled, with_rules, worn

__all__ = ["reader"]

# Two words of a document, each with what it says and what it leaves open, which is the same, and
# the sentence that answers it.
WORDS = {
    "en": (("Worn belts", "Belts that are worn.", "Of which share?"),
           ("Belts to order", "One for each worn belt.", "What is worn told by?"),
           "What the table gives is the share of its first thickness that is gone."),
    "ko": (("마모 벨트", "마모된 벨트.", "어느 비율입니까?"),
           ("주문할 벨트", "마모된 것마다 하나.", "마모를 무엇으로 압니까?"),
           "표에 적은 것은 처음 두께에서 없어진 몫의 비율이다."),
    "ja": (("摩耗ベルト", "摩耗したベルト。", "どの割合ですか。"),
           ("注文するベルト", "摩耗したもの一本ごとに一つ。", "摩耗は何で分かりますか。"),
           "表に書くのは、最初の厚さのうち無くなった分の割合である。"),
}  # fmt: skip
(ONE, ONE_SAYS, ONE_ASKS), (OTHER, OTHER_SAYS, OTHER_ASKS), TOLD = WORDS["en"]


class Sharing(Model):
    """What each word is read to, by turns; what is picked for its questions; and which open
    question asks the same as which answered one, by their numbers."""

    def __init__(
        self,
        monkeypatch,
        reads: dict[str, list[ReadCalculation]],
        picks: dict[str, Any],
        *same: Any,
    ):
        super().__init__(monkeypatch)
        self.turns = {word: [*each] for word, each in reads.items()}
        self.of, self.same = picks, same
        self.shown: list[dict[str, Any]] = []

    def read(self, _client, _model, _snapshot, d, others, _shown, rules, **more):
        self.given.append({"word": d.word, "rules": [*rules], **more})
        return self.turns[d.word].pop(0)

    def converse(self, **request: Any) -> dict[str, Any]:
        asked = json.loads(request["messages"][0]["content"][0]["text"])
        if "open" not in asked:
            one = Model.__new__(Model)
            one.texts, one.asked, one.more = self.texts, self.asked, {}
            one.picks = self.of[asked["word"]]
            if one.picks == "otherwise":
                one.picks, one.more = [[TOLD]], {"agree": False}
            return one.converse(**request)
        self.shown.append(asked)
        if self.same and isinstance(self.same[0], Exception):
            raise self.same[0]
        if self.same == ("nothing written",):
            return {"output": {"message": {"content": [{"text": "None."}]}}}
        pairs = [{"open": o, "answered": a} for o, a in self.same]
        call = {"toolUse": {"name": same_questions.TOOL, "input": {"same": pairs}}}
        return {"output": {"message": {"content": [call]}}}


def of(reader: CalculationReader, model: Model, *those: DocumentDefinition) -> dict[str, Any]:
    """What each word of the document is read to."""
    reader.client = lambda: model
    return {d.word: d.calculation for d in reader(KNOWN, [*those], registered([*those]))}


def answered(given: list[dict[str, Any]], word: str) -> list[Any]:
    return [g.get("answers") for g in given if g["word"] == word]


@pytest.mark.parametrize("lang", WORDS)
def test_what_answers_a_question_answers_each_that_asks_the_same(reader, monkeypatch, lang):
    one, other, told = WORDS[lang]
    ruled(reader, "guide", {told: "Another"})
    ruled(reader, "manual", {"Belts are looked at in May.": "Another"})
    those = [worn(*one[:2]), worn(*other[:2])]
    reads = {
        d.word: [asking(asks), held(d).model_copy(update={"carried": []})]
        for d, asks in zip(those, (one[2], other[2]), strict=True)
    }
    model = Sharing(monkeypatch, reads, {one[0]: [[told]], other[0]: [[]]}, (1, 1))
    found = of(reader, model, *those)
    assert found[one[0]].held is not None and found[other[0]].held is not None
    # It is read with the sentence that answered the first, for the question it asked itself.
    assert answered(model.given, other[0]) == [None, {told: f"share: {other[2]}"}]
    assert [r.says for g in model.given if "answers" in g for r in g["rules"]].count(told) == 2
    [shown] = model.shown
    assert shown["open"] == [{"n": 1, "of": other[0], "about": "share", "asks": other[2]}]
    [first] = shown["answered"]
    assert first["asked"] == [{"of": one[0], "about": "share", "asks": one[2]}]
    assert [by["says"] for by in first["by"]] == [told]
    assert found[other[0]].grounds == [f"share: {told}"] and found[other[0]].taken_from == []
    # The next registration asks no model, in whichever order it is handed the two.
    called = len(model.given), len(model.asked), len(model.shown)
    assert of(reader, model, *reversed(those)) == found == of(reader, model, *those)
    assert (len(model.given), len(model.asked), len(model.shown)) == called


@pytest.mark.parametrize(
    ("why", "times"),
    [
        ("asks another", 1),
        ("one more", 1),  # with one thing left open there is no number
        ("read with it", 1),  # it asked with that beside it
        ("answered otherwise", 0),  # two that part on it are the owner's to choose between
        ("parts on another", 0),  # nor is one that has such a question asked about
        ("nothing answered", 0),
        ("nothing written", 2),
        ("an outage", 2),
    ],
)
def test_a_question_that_none_like_it_answers_stays_its_owner_s(reader, monkeypatch, why, times):
    of_word = OTHER if why == "read with it" else "Another"
    ruled(reader, "guide", {TOLD: of_word, "Belts are looked at in May.": "Another"})
    asks = asking(OTHER_ASKS, "Of which year?") if why in ("one more", "parts on another") else ""
    asks = asks or asking(OTHER_ASKS)
    d, e = worn(ONE, ONE_SAYS), worn(OTHER, OTHER_SAYS)
    picks: dict[str, Any] = {ONE: [[TOLD]], OTHER: [[], []] if why == "one more" else [[]]}
    if why == "answered otherwise":
        picks[ONE] = "otherwise"
    if why == "parts on another":
        picks[OTHER] = "otherwise"
    if why == "nothing answered":
        picks[ONE] = [[]]
    same = {"asks another": (), "nothing written": (why,), "an outage": (RuntimeError("busy"),)}
    reads = {ONE: [asking(ONE_ASKS), held(d)], OTHER: [asks, held(e)]}
    model = Sharing(monkeypatch, reads, picks, *same.get(why, ((1, 1),)))
    for _ in range(2):  # and at the next registration
        found = of(reader, model, d, e)[OTHER]
        assert found == (with_rules(asks, TOLD) if why == "read with it" else unruled(asks))
    assert answered(model.given, OTHER) == [None]
    assert len(model.shown) == times


@pytest.mark.parametrize("lang", WORDS)
@pytest.mark.parametrize("with_its_own", [False, True])
def test_what_another_document_says_is_not_given_on(reader, monkeypatch, lang, with_its_own):
    """The one it was found for is taken from that document, and whoever may not read that is
    not given it. The other asks its owner, and nothing of it is of that document."""
    one, other, told = WORDS[lang]
    its_own = "It is measured in the middle."
    ruled(reader, "guide", {its_own: "Another"})
    ruled(reader, "manual", {told: "Another"})
    those = [worn(*one[:2]), worn(*other[:2])]
    again = held(those[0]).model_copy(update={"carried": []})
    reads = {one[0]: [asking(one[2]), again], other[0]: [asking(other[2]), held(those[1])]}
    picks = {one[0]: [[told, its_own] if with_its_own else [told]], other[0]: [[]]}
    model = Sharing(monkeypatch, reads, picks, (1, 1))
    found = of(reader, model, *those)
    assert found[one[0]].held is not None and found[one[0]].taken_from == ["manual"]
    assert found[other[0]] == unruled(asking(other[2])) and model.shown == []


def test_it_answers_with_all_that_was_found_but_what_it_was_read_with(reader, monkeypatch):
    """Two questions that ask the same were each answered by a sentence, and one by both."""
    more = "It is measured in the middle."
    ruled(reader, "guide", {more: OTHER, TOLD: "Another", "On a cold belt.": "Another"})
    d, e, f = worn(ONE, ONE_SAYS), worn(OTHER, OTHER_SAYS), worn("Thin belts", "Belts too thin.")
    reads = {x.word: [asking(), held(x)] for x in (d, e, f)}
    picks = {ONE: [[TOLD, more]], "Thin belts": [["On a cold belt."]], OTHER: [[]]}
    model = Sharing(monkeypatch, reads, picks, (1, 1), (1, 2))
    found = of(reader, model, d, e, f)
    assert found[OTHER].held is not None
    assert {*answered(model.given, OTHER)[1]} == {TOLD, "On a cold belt."}
    [shown] = model.shown
    assert [x["asked"][0]["of"] for x in shown["answered"]] == ["Thin belts", ONE]


def test_what_is_answered_by_the_word_it_is_named_by_is_not_asked_about(reader, monkeypatch):
    ruled(reader, "guide", {TOLD: "Another", "Belts are looked at in May.": "Trial run"})
    d, e = worn(ONE, ONE_SAYS), worn(OTHER, OTHER_SAYS)
    those = worn("Trial run", "Belts are looked at in May.")
    lacks = asking(OTHER_ASKS).lacks[0].model_copy(update={"name": "Trial run rows"})
    reads = {
        ONE: [asking(ONE_ASKS), held(d)],
        OTHER: [asking().model_copy(update={"lacks": [lacks]}), held(e)],
        "Trial run": [held(those)],
    }
    model = Sharing(monkeypatch, reads, {ONE: [[TOLD]], OTHER: [[]]}, (1, 1))
    of(reader, model, d, e, those)
    assert model.shown == [] and "Trial run" in answered(model.given, OTHER)[1]


def test_so_many_questions_are_shown_and_no_more(reader, monkeypatch):
    ruled(reader, "guide", {TOLD: "Another"})
    those = [worn(word, f"{word} of a month.") for word in (ONE, OTHER, "Thin belts")]
    reads = {d.word: [asking(), held(d)] for d in those}
    picks = {ONE: [[TOLD]], OTHER: [[]], "Thin belts": [[]]}
    monkeypatch.setattr(open_questions, "MOST_OPEN", 1)
    model = Sharing(monkeypatch, reads, picks, (1, 1), (2, 1))
    found = of(reader, model, *those)
    [shown] = model.shown
    assert [x["of"] for x in shown["open"]] == [OTHER]
    assert [word for word, read in found.items() if read.held is None] == ["Thin belts"]


def test_which_ask_the_same_is_left_for_the_next_registration_where_time_is_over(
    reader, monkeypatch
):
    ruled(reader, "guide", {TOLD: "Another"})
    d, e = worn(ONE, ONE_SAYS), worn(OTHER, OTHER_SAYS)
    reads = {ONE: [asking(ONE_ASKS), held(d)], OTHER: [asking(OTHER_ASKS), held(e)]}
    model = Sharing(monkeypatch, reads, {ONE: [[TOLD]], OTHER: [[]]}, (1, 1))
    late = SimpleNamespace(monotonic=lambda: 10_000.0 * (len(model.asked) == 2))
    with monkeypatch.context() as clock:
        clock.setattr(module, "time", late)
        found = of(reader, model, d, e)
        assert found[OTHER] == unruled(asking(OTHER_ASKS))
        assert reader.left == 2 and model.shown == []  # and to read the first once more
    assert of(reader, model, d, e)[OTHER].held is not None
    assert reader.left == 0 and len(model.shown) == 1
