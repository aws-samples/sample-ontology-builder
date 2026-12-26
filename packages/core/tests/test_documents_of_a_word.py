"""One word that several documents state. A handbook says how a figure is made, and a memo what
the desk calls it: the memo is no second definition (document_definitions.defining). A hotel's
stays; no model is asked."""

from typing import Any, NamedTuple

import pytest
from figure_sql import as_written, held_to_words
from test_calculation_rules import HOTEL, STAYS, definition, measures, over, where
from test_query_semantics import snapshot

from core.knowledge.document_definitions import (
    DocumentDefinition,
    ReadCalculation,
    defining,
    held_in_view,
)
from core.knowledge.edit import TermAdd, apply_changes
from core.knowledge.model import KnowledgeSnapshot
from core.query import document_calculation as dc
from core.query.definition_choice import (
    document_terms,
    used_definition_notes,
    with_document_held,
)
from core.query.document_held import document_id
from core.query.held import held_in


class Said(NamedTuple):
    word: str
    # What the handbook says, what another document says of the same, and otherwise.
    guide: str
    again: str
    other: str
    # What a memo says of it that defines nothing, and a question saying the word.
    remark: str
    ask: str
    # A figure made of it.
    gap: tuple[str, str]


SAID = {
    "en": Said(
        "Stay price",
        "The stay price is the average price of a stay of 2 guests or more.",
        "Stay price: what a stay of at least 2 guests costs, taken on average.",
        "The stay price is the average price of a stay of 3 guests or more.",
        "The desk calls the stay price the tariff.",
        "What is the stay price?",
        ("Price gap", "The price gap is the stay price less the average rebate."),
    ),
    "ko": Said(
        "숙박 단가",
        "숙박 단가는 손님이 2명 이상인 숙박의 평균 요금이다.",
        "숙박 단가: 2명 이상이 묵은 숙박 한 건에 평균 얼마를 받았는지 본다.",
        "숙박 단가는 손님이 3명 이상인 숙박의 평균 요금이다.",
        "창구에서는 숙박 단가를 방값이라고 부른다.",
        "숙박 단가는 얼마야?",
        ("단가 차이", "단가 차이는 숙박 단가에서 평균 할인을 뺀 값이다."),
    ),
    "ja": Said(
        "宿泊単価",
        "宿泊単価は、2人以上の宿泊の平均料金である。",
        "2人以上で泊まった宿泊一件の料金を平均したものを宿泊単価とする。",
        "宿泊単価は、3人以上の宿泊の平均料金である。",
        "窓口では宿泊単価を部屋代と呼ぶ。",
        "宿泊単価はいくらですか?",
        ("単価の差", "単価の差は宿泊単価から平均割引を引いた値である。"),
    ),
}
LANGUAGES = pytest.mark.parametrize("said", SAID.values(), ids=list(SAID))
ORDERS = pytest.mark.parametrize("order", [1, -1], ids=["guide first", "memo first"])


# A definition a question is given in its words, a column of the stays among them: one whose words
# name none is no one's to read who is kept to some of the data (document_definitions.within_view).
WORDS: dict[str, Any] = {"read_as_words": True, "named": [("hotel.stays", "price")]}


def average(guests: str = "2") -> dict:
    return measures(over("avg", "price", where(">=", guests, "guests"), column="price"))


def read_to(d: DocumentDefinition, wrote: dict, *named: DocumentDefinition, **kept: Any):
    """The definition with what its words were read to, as a registration keeps it."""
    found = held_to_words(HOTEL, d, named, as_written(wrote))
    assert isinstance(found, ReadCalculation) and found.held is not None, found
    calculation = found.model_copy(update=kept)
    return d.model_copy(update={"calculation": calculation, **WORDS})


def guide(said: Said, **kept: Any) -> DocumentDefinition:
    return read_to(definition(said.word, said.guide), average(), **kept)


def memo(said: Said, words: str, guests: str = "2", **kept: Any) -> DocumentDefinition:
    return read_to(definition(said.word, words, of="memo"), average(guests), **kept)


def in_words(said: Said, words: str, of: str = "memo", **extra: Any) -> DocumentDefinition:
    """One given in its words alone."""
    return definition(said.word, words, of=of, **WORDS, **extra)


def remark(said: Said) -> DocumentDefinition:
    """What only says something beside the word, as its reading told."""
    return in_words(said, said.remark, partial=left_out(said.remark, "remark"))


def left_out(words: str, what: str) -> dict:
    """A reading that found nothing of a sentence to count by."""
    return {"mapped": False, "left_out": [{"words": words, "what": what}]}


def asked(
    question: str, *each: DocumentDefinition, reads: str = "", view: KnowledgeSnapshot | None = None
) -> KnowledgeSnapshot:
    """The knowledge a question is written with, for a person of all of the data or for one who
    may read the documents of `reads` alone."""
    known = view or snapshot([STAYS])
    known, found = held_in_view(known, each, whole=not reads, reads=lambda d: d in reads.split())
    known = known.model_copy()
    known._document_definitions = found
    terms = document_terms(known, question)
    given = apply_changes(known, [TermAdd(term=t) for t in terms]) if terms else known.model_copy()
    given._document_definitions = found
    return with_document_held(given, question)


def noted(view: KnowledgeSnapshot, question: str) -> list[str]:
    """Whose definition an answer to the question says it was read with."""
    return [n.params["document"] for n in used_definition_notes(view, question)]


# ---- what only remarks on a word --------------------------------------------------------


@LANGUAGES
@ORDERS
def test_a_document_that_only_remarks_on_a_word_does_not_hide_the_one_that_defines_it(said, order):
    """2026-12-27: a memo said what the yard calls a figure, and a question by its name was given
    nothing of the handbook that says how it is made."""
    view = asked(said.ask, *[guide(said), remark(said)][::order])
    [held] = held_in(view).values()
    assert (held.id, held.term) == (document_id("guide", said.word), said.word)
    [term] = view.terms
    assert term.source == "document:guide" and term.documents == []
    # The definition is the handbook's, and so an answer says.
    assert noted(view, said.ask) == ["guide.pdf"]
    assert said.remark not in term.meaning


@LANGUAGES
def test_what_was_not_read_is_not_known_to_be_a_remark(said):
    """A document whose sentence no reading was made of, for want of time: what it says of the
    word is not known, and which is meant is not chosen."""
    for unread in (
        in_words(said, said.remark),
        in_words(said, said.remark, partial={"mapped": False}),
        in_words(said, said.remark, partial=left_out(said.remark, "computation")),
        remark(said).model_copy(update={"calculation": ReadCalculation(why="open")}),
    ):
        assert not unread.only_remarks
        view = asked(said.ask, guide(said), unread)
        assert held_in(view) == {} and view.terms == [] and noted(view, said.ask) == []


@LANGUAGES
def test_a_remark_no_other_document_defines_the_word_of_stays_what_it_was(said):
    view = asked(said.ask, remark(said))
    [term] = view.terms
    assert term.source == "document:memo" and said.remark in term.meaning
    assert held_in(view) == {} and noted(view, said.ask) == ["memo.pdf"]


@pytest.mark.parametrize(
    "read",
    [
        # Which rows it means is said, whole or in part, or which column holds it.
        {"partial": {"table": "hotel.stays"}},
        {"partial": {"table": "hotel.stays", "conditions": [where("=", "X")]}},
        {"partial": {"joined": "any"}},
        {"structure": {"mapped": True, "table": "hotel.stays"}},
        {"structure": {"mapped": True, "table": "hotel.stays", "column": "price"}},
        # It is a number, or a list of others.
        {"kind": "metric"},
        {"formula": "price * 2"},
        {"members": [{"word": "Rebate"}]},
    ],
)
def test_what_says_more_than_a_remark_defines_its_word(read):
    said = SAID["en"]
    d = remark(said)
    told = {key: d.partial | part if key == "partial" else part for key, part in read.items()}
    if "structure" in told:
        told["structure"] = left_out(said.remark, "remark") | told["structure"]
        told["partial"] = None
    more = DocumentDefinition.model_validate({**d.model_dump(), **told})
    assert d.only_remarks and not more.only_remarks
    assert defining([guide(said), more]) == [guide(said), more]


def test_the_statements_that_define_a_word_are_those_of_the_documents_that_do():
    said = SAID["en"]
    ours, theirs = guide(said), remark(said)
    assert defining([theirs, ours]) == [ours]
    assert defining([theirs]) == [theirs] and defining([]) == []
    # What the document that defines it remarks on it is said with it.
    beside = in_words(said, said.remark, of="guide", partial=theirs.partial)
    assert defining([beside, theirs, ours]) == [beside, ours]


@LANGUAGES
@ORDERS
def test_what_is_made_of_a_word_is_read_with_the_document_that_defines_it(said, order):
    ours, beside = guide(said), remark(said)
    [one], apart = dc.each_as_one([ours, beside][::order])
    assert apart == [] and one.meaning == said.guide
    word, words = said.gap
    of = {"derive": {"op": "difference", "of": 0, "other": 1}, "label": word}
    price = over("avg", "a", where(">=", "2", "guests"), column="price")
    wrote = measures(price, over("avg", "b", column="rebate"), of)
    alone = read_to(definition(word, words), wrote, one)
    # A remark changes nothing of what was read.
    assert dc.as_read(HOTEL, alone, [alone, ours, beside][::order]) is not None
    assert dc.as_read(HOTEL, alone, [alone, ours, in_words(said, said.other)]) is None
