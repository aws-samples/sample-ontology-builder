"""Which questions that a document's definitions leave open ask the same
(core/documents/same_questions.py): what one call is shown, and what of its answer stands."""

import json
from typing import Any

import pytest

from core.documents import same_questions as module
from core.documents.model import DocumentStatement, Evidence
from core.documents.open_answers import SAID_CHARS, Picked, Question, Said
from core.documents.same_questions import Asked, answered_by, read, request


def picked(n: int, text: str, term: str = "", document: str = "guide") -> Picked:
    evidence = Evidence(segment=0, start=n, end=n + 1, quote=text)
    kind = "definition" if term else "rule"
    statement = DocumentStatement(id=f"s{n}", kind=kind, term=term, text=text, evidence=evidence)
    return Picked(Said(document, f"{document}.md", statement), text)


# Of each language: a question as two definitions ask it, and what answers both.
ASKED = {
    "en": (("Worn belts", "share", "Of which share?"),
           ("Belts to order", "worn", "How is it told?"),
           "A belt is worn once 40 percent of its first thickness is gone."),
    "ko": (("마모 벨트 수", "비율", "어느 비율입니까?"),
           ("주문할 벨트", "마모", "무엇으로 압니까?"),
           "처음 두께의 40퍼센트가 없어지면 마모된 것이다."),
    "ja": (("摩耗ベルト数", "割合", "どの割合ですか。"),
           ("注文するベルト", "摩耗", "何で分かりますか。"),
           "最初の厚さの40パーセントが無くなれば摩耗である。"),
}  # fmt: skip


def asked(word: str, name: str, asks: str = "") -> Asked:
    return Asked(word, Question(name, asks))


class Model:
    def __init__(self, *same: Any):
        self.same, self.requests = same, []

    def converse(self, **request: Any) -> dict[str, Any]:
        self.requests.append(request)
        call = {"toolUse": {"name": module.TOOL, "input": {"same": [*self.same]}}}
        return {"output": {"message": {"content": [call]}}}


@pytest.mark.parametrize("lang", ASKED)
def test_the_questions_alone_are_shown_and_the_words_that_answered_some(lang):
    one, other, told = ASKED[lang]
    answered = answered_by([(asked(*one), [picked(3, told, "worn")])])
    sent = request("Guide.pdf", [asked(*other), asked("Load", "unit")], answered, "synthetic")
    [message] = sent["messages"]
    assert json.loads(message["content"][0]["text"]) == {
        "document": "Guide.pdf",
        "answered": [
            {
                "n": 1,
                "asked": [{"of": one[0], "about": one[1], "asks": one[2]}],
                "by": [{"word": "worn", "says": told}],
            }
        ],
        "open": [
            {"n": 1, "of": other[0], "about": other[1], "asks": other[2]},
            {"n": 2, "of": "Load", "about": "unit"},
        ],
    }
    assert sent["toolConfig"]["toolChoice"] == {"tool": {"name": module.TOOL}}


def test_an_answer_is_shown_once_with_the_questions_it_was_found_for():
    a, b = picked(1, "Belts are worn from 40 percent."), picked(2, "Or from 4 mm.", document="memo")
    each = [
        (asked("Worn", "share"), [a, b]),
        (asked("Old", "limit"), [a]),
        (asked("Thin", "share", "Which?"), [b, a]),
        *[(asked(f"Belt {n}", "share"), [a]) for n in range(5)],
    ]
    both, alone = answered_by(each)
    assert both.picked == [a, b] and [x.word for x in both.asked] == ["Worn", "Thin"]
    assert alone.picked == [a] and len(alone.asked) == 6
    sent = request("Guide.pdf", [asked("Load", "unit")], [both, alone], "synthetic")
    shown = json.loads(sent["messages"][0]["content"][0]["text"])["answered"]
    assert [len(x["asked"]) for x in shown] == [2, module.MOST_ALIKE]
    assert [len(x["by"]) for x in shown] == [2, 1]


def test_what_is_shown_is_bounded(monkeypatch):
    monkeypatch.setattr(module, "MOST_ANSWERED", 2)
    each = [(asked(f"Belt {n}", "share"), [picked(n, "x" * 700)]) for n in range(3)]
    answered = answered_by(each)
    assert [x.asked[0].word for x in answered] == ["Belt 0", "Belt 1"]
    sent = request("Guide.pdf", [asked("Load", "unit")], answered, "synthetic")
    [first, _] = json.loads(sent["messages"][0]["content"][0]["text"])["answered"]
    assert len(first["by"][0]["says"]) == SAID_CHARS


def same(*pairs: tuple[Any, Any]) -> list[dict[str, Any]]:
    return [{"open": o, "answered": a} for o, a in pairs]


@pytest.mark.parametrize(
    ("said", "stands"),
    [
        ([], []),
        (same((2, 1), (1, 2), (2, 1)), [(1, 2), (2, 1)]),
        (same((1, 1), (1, 2)), [(1, 1), (1, 2)]),
        (same((3, 1), (0, 1), (1, 3), (2, 0), (-1, 1)), []),  # of no question shown
        ([{"open": 1}], None),
        (same(("the first", 1)), None),
    ],
)
def test_a_pair_stands_where_both_were_shown(said, stands):
    model = Model(*said)
    sent = request("Guide.pdf", [asked("Load", "unit")] * 2, [], "synthetic")
    assert read(model, sent, 2, 2) == stands
    assert model.requests == [sent]


def test_nothing_written_is_not_that_none_is_the_same():
    silent = Model()
    silent.converse = lambda **_: {"output": {"message": {"content": [{"text": "None."}]}}}
    sent = request("Guide.pdf", [asked("Load", "unit")], [], "synthetic")
    assert read(silent, sent, 1, 1) is None
