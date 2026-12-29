"""What a definition leaves open, looked for in what else the documents say
(core/documents/open_answers.py): what one call is shown, and what of its answer stands."""

import json
from typing import Any

import pytest

from core.documents import open_answers as module
from core.documents.model import DocumentStatement, Evidence
from core.documents.open_answers import Picked, Pool, Question, Said, Shown, read, request


def said(n: int, text: str, term: str = "", document: str = "", quote: str = "") -> Said:
    evidence = Evidence(segment=0, start=n, end=n + 1, quote=quote or text)
    kind = "definition" if term else "rule"
    statement = DocumentStatement(id=f"s{n}", kind=kind, term=term, text=text, evidence=evidence)
    return Said(document or "guide", f"{document or 'guide'}.md", statement)


DEFINITION = {"word": "Worn belt", "definition": "From 40 to 60 percent."}
ASKED = [Question("share", "Of which share?")]


def answered(*by: tuple[int, str], question: int = 1, **more: Any) -> dict[str, Any]:
    return {"question": question, "by": [{"n": n, "quote": q} for n, q in by]} | more


class Model:
    def __init__(self, *answers: dict[str, Any]):
        self.answers = answers

    def converse(self, **_: Any) -> dict[str, Any]:
        call = {"toolUse": {"name": module.TOOL, "input": {"answers": [*self.answers]}}}
        return {"output": {"message": {"content": [call]}}}


# What a sentence says, and the words of it that answer, in each language.
SAYS = {
    "en": ("The table gives the share of its first thickness that is gone.", "Share of its first"),
    "ko": ("표에 적은 것은 처음 두께에서 없어진 몫의 비율이다.", "처음  두께에서 없어진"),
    "ja": ("表に書くのは、最初の厚さのうち無くなった分の割合である。", "最初の厚さのうち"),
}


def of(shown: Shown, *answers: dict[str, Any], given: tuple[int, ...] = (), n: int = 1) -> Any:
    asked = request(DEFINITION, ASKED * n, given, shown, "synthetic")
    return read(Model(*answers), asked, n, given, shown)


@pytest.mark.parametrize("lang", SAYS)
def test_a_pick_stands_where_its_words_stand_in_the_statement(lang):
    says, quote = SAYS[lang]
    one, other = said(1, says), said(2, "Belts are looked at in May.", document="manual")
    shown = Pool([one, other], "guide").shown("share")
    assert of(shown, answered((1, quote))) == [[Picked(one, quote)]]
    # The document's own words are the statement's too, where the analysis says it otherwise.
    [only] = [said(1, "What is graded.", quote=says)]
    assert of(Shown([only], [], 0), answered((1, quote))) == [[Picked(only, quote)]]
    for not_there in ("the share of its width", "두께의 절반", "幅の割合", ""):
        assert of(shown, answered((1, not_there))) == [[]]
    assert of(shown, answered((2, quote))) == [[]]  # of another statement than it says
    for beyond in (0, 3, -1):
        assert of(shown, answered((beyond, quote))) == [[]]


def test_what_it_was_read_with_answers_nothing():
    says, quote = SAYS["en"]
    shown = Shown([said(1, says), said(2, f"In short: {says}")], [], 0)
    assert of(shown, answered((1, quote)), given=(1,)) == [[]]
    # Picked together with one that stands, the two were to settle it between them.
    assert of(shown, answered((1, quote), (2, quote)), given=(1,)) == [[]]
    assert len(of(shown, answered((1, quote), (2, quote)))[0]) == 2


def test_two_that_answer_it_otherwise_are_told_from_none_that_does():
    says, quote = SAYS["en"]
    shown = Shown([said(1, says)], [said(2, f"Not so: {says}")], 0)
    apart = answered((1, quote), (2, quote), agree=False)
    assert of(shown, apart) == [None]
    # Whichever of two answers to one question says so.
    assert of(shown, answered((1, quote)), answered((2, quote), agree=False)) == [None]
    assert of(shown, answered()) == of(shown) == [[]]


def test_each_question_has_its_own_and_one_not_answered_has_none():
    says, quote = SAYS["en"]
    shown = Shown([said(1, says)], [], 0)
    [first, second] = of(shown, answered((1, quote), question=2), n=2)
    assert first == [] and [p.quote for p in second] == [quote]
    assert of(shown, answered((1, quote), question=3), n=2) == [[], []]


@pytest.mark.parametrize(
    "answer", [{"answers": "none"}, {"answers": [{"by": []}]}, {}], ids=["text", "unnumbered", "no"]
)
def test_what_is_no_answer_is_none(answer):
    class Other(Model):
        def converse(self, **_: Any) -> dict[str, Any]:
            return {"output": {"message": {"content": [{"toolUse": {"input": answer}}]}}}

    shown = Shown([said(1, "x")], [], 0)
    asked = request(DEFINITION, ASKED, (), shown, "synthetic")
    assert read(Other(), asked, 1, (), shown) is None
    Other.converse = lambda *_a, **_k: {"output": {"message": {"content": [{"text": "none"}]}}}
    assert read(Other(), asked, 1, (), shown) is None


def test_what_is_asked_says_each_statement_by_its_number_and_whose_it_is():
    every = [
        said(1, "It is told in May.", quote="Told in May, as ever."),
        said(2, "A share.", "Share"),
        said(3, "It is told in June.", document="manual"),
    ]
    shown = Pool(every, "guide").shown("Of which share?")
    assert shown == Shown(every, [], 0)
    asked = request(DEFINITION, ASKED, {2}, shown, "synthetic")
    of_guide = [
        {"n": 1, "says": "It is told in May.", "quote": "Told in May, as ever."},
        {"n": 2, "word": "Share", "says": "A share."},
    ]
    of_manual = [{"n": 3, "says": "It is told in June."}]
    assert texts(asked)[-1] == {
        "documents": [
            {"document": "guide.md", "statements": of_guide},
            {"document": "manual.md", "statements": of_manual},
        ]
    }
    told = {
        **DEFINITION,
        "questions": [{"n": 1, "about": "share", "asks": "Of which share?"}],
        "given": [2],
    }
    assert json.loads(asked["messages"][0]["content"][0]["text"]) == told
    # All there is is one text for whatever is asked, by any of the documents.
    other = Pool(every, "manual").shown("What is told in June?")
    again = request({"word": "x", "definition": "y"}, ASKED, (), other, "synthetic")
    assert again["system"] == asked["system"]
    # What is chosen for what is asked stands with it, numbered on.
    some = request(DEFINITION, ASKED, {2}, Shown(every[:2], every[2:], 7), "synthetic")
    assert texts(some)[-1] == {"documents": [{"document": "guide.md", "statements": of_guide}]}
    asks = json.loads(some["messages"][0]["content"][0]["text"])
    assert asks == told | {"documents": [{"document": "manual.md", "statements": of_manual}]}


def texts(asked: dict[str, Any]) -> list[Any]:
    """The texts before the definition, the last of them what is shown whatever is asked."""
    each = [block["text"] for block in asked["system"] if "text" in block]
    return [*each[:-1], json.loads(each[-1])]


def test_what_fits_is_shown_whole_and_else_what_is_nearest_to_what_is_asked(monkeypatch):
    own = [said(n, f"Rule {n} is of lamps.") for n in range(9)]
    own[6] = said(6, "The thickness that is gone is a share.")
    beside = [said(n, f"Page {n} is of doors.", document="manual") for n in range(20, 29)]
    beside[7] = said(27, "Thickness is told in millimetres.", document="manual")
    asks = "Which share of the thickness?"
    length = len(json.dumps(module._by_document([*own, *beside], 1), ensure_ascii=False))
    monkeypatch.setattr(module, "NEAREST", 3)
    monkeypatch.setattr(module, "SHOWN_CHARS", length)
    assert Pool([*own, *beside], "guide").shown(asks) == Shown([*own, *beside], [], 0)
    # A statement more, and its own document is shown whole, with the nearest of the others.
    more = [*own, *beside, said(30, "A door.", document="notes")]
    shown = Pool(more, "guide").shown(asks)
    assert shown.always == own and beside[7] in shown.nearest and len(shown.nearest) <= 3
    assert shown.left == len(more) - len(own) - len(shown.nearest) > 0
    # Of one too long for that too the nearest are, before those of the others.
    monkeypatch.setattr(module, "SHOWN_CHARS", 200)
    shown = Pool(more, "guide").shown(asks)
    assert shown.always == [] and own[6] in shown.nearest and beside[7] in shown.nearest
    of = [s.document_id for s in shown.nearest]
    assert of.count("guide") <= 3 and of == sorted(of, key=lambda d: d != "guide")
    starts = [s.statement.evidence.start for s in shown.nearest if s.document_id == "guide"]
    assert starts == sorted(starts) and shown.left == len(more) - len(shown.nearest)
