"""One word that several documents state. A handbook says how a figure is made, and a memo what
the desk calls it: the memo is no second definition (document_definitions.defining). Two that
each say how it is made are one where each was read to one thing (definition_meaning.
one_of_documents), given by the names of both; where they part, or it is not known, neither is
given. A person is told by the documents they may read, and never that there are others. A
hotel's stays and a library's loans; no model is asked."""

import json
from typing import Any, NamedTuple

import pytest
from figure_sql import as_written, held_to_words
from test_asked_relations import BRANCHES, BY_COPY, BY_DESK, LOANS, library
from test_asked_relations import rows as loans
from test_calculation_reading import col, op
from test_calculation_rules import HOTEL, STAYS, definition, measures, over, where
from test_held_classes import SHOT
from test_open_classes import answered, by, limit, record, spec, typical
from test_query_semantics import snapshot
from test_same_rows import measured

from core.knowledge.document_definitions import (
    DocumentDefinition,
    ReadCalculation,
    defining,
    held_in_view,
    together,
)
from core.knowledge.edit import TermAdd, apply_changes
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.query import definition_meaning
from core.query import document_calculation as dc
from core.query.definition_choice import (
    document_terms,
    used_definition_notes,
    with_document_held,
)
from core.query.definition_meaning import compared, forms_of, one_of_documents
from core.query.document_held import document_id
from core.query.held import HeldDefinition, held_in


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


# ---- two that say how it is made --------------------------------------------------------


@LANGUAGES
@ORDERS
def test_two_documents_that_are_read_to_one_thing_state_one_definition(said, order):
    both = [guide(said), memo(said, said.again)][::order]
    view = asked(said.ask, *both)
    [held] = held_in(view).values()
    assert [f.value for f in held.measures[0].filters] == ["2"]
    # It is each of theirs: said in the words of both, by the names of both.
    [term] = view.terms
    first, other = both
    assert held.id == document_id(first.document_id, said.word)
    assert term.source == f"document:{first.document_id}"
    assert term.documents == [first.document_id, other.document_id]
    assert said.guide in term.meaning and said.again in term.meaning
    assert noted(view, said.ask) == [f"{first.document_name}, {other.document_name}"]


@LANGUAGES
@ORDERS
def test_two_documents_that_compute_a_word_otherwise_are_neither(said, order):
    both = [guide(said), memo(said, said.other, "3")][::order]
    assert one_of_documents(HOTEL, both, both) is None
    view = asked(said.ask, *both)
    assert held_in(view) == {} and view.terms == [] and noted(view, said.ask) == []


@LANGUAGES
@pytest.mark.parametrize("why", ["", "open", "readings_apart", "rules_unread"])
def test_two_documents_one_of_which_was_read_to_nothing_are_neither(said, why):
    """Not read at all (no time was left), or to nothing that could be held."""
    theirs = in_words(said, said.again)
    if why:
        theirs.calculation = ReadCalculation(why=why)
    for both in ([guide(said), theirs], [theirs, guide(said)]):
        view = asked(said.ask, *both)
        assert held_in(view) == {} and view.terms == [] and noted(view, said.ask) == []


@LANGUAGES
def test_what_cannot_be_told_from_the_other_is_not_taken_for_it(said):
    """A memo leaves out the stays with none after them: a sentence read whole, by itself, that no
    rows made up here tell from the handbook's average."""
    beside = [{"table": "hotel.stays", "absent": True, "within_days": 7}]
    read = {"mapped": True, "table": "hotel.stays", "aggregation": "avg", "column": "price"}
    theirs = in_words(said, said.other, usable=True, structure=read | {"related_rows": beside})
    both = [guide(said), theirs]
    of_each = [forms_of(HOTEL, [d], both) for d in both]
    assert compared(HOTEL, *of_each) == "untold"
    assert one_of_documents(HOTEL, both, both) is None


def test_two_passages_of_one_document_are_no_two_documents():
    said = SAID["en"]
    one, other = guide(said), read_to(definition(said.word, said.again), average())
    assert one_of_documents(HOTEL, [one, other], [one, other]) is None
    assert one_of_documents(HOTEL, [one], [one]) is None


def charge(of: str, via: list[str] | None, words: str) -> DocumentDefinition:
    """A document's loan charge, its branch reached by the joins `via`."""
    rate = col("rate", BRANCHES)
    if via is not None:
        rate["column"]["via"] = via
    held = HeldDefinition(
        id=document_id(of, "Loan charge"),
        term="Loan charge",
        kind="figure",
        table=LOANS,
        figure=op("*", col("days", LOANS), rate),
        words=words,
        whole=True,
    )
    d = definition("Loan charge", words, of=of, read_as_words=True)
    d.calculation = ReadCalculation(held=held.model_dump(mode="json"))
    return d


def test_one_figure_by_two_relations_is_two_things():
    """The branch of the copy lent, and the branch of the desk it was lent at: the same words and
    the same figure, of other rows."""
    ask = "What is the loan charge of each loan?"
    copy_ = charge("guide", BY_COPY, "The loan charge is the days times the rate of the branch.")
    desk = charge("memo", BY_DESK, "Loan charge: the branch's rate for every day.")
    also = charge("memo", BY_COPY, "Loan charge: the branch's rate for every day.")
    view = library()
    assert len(held_in(asked(ask, copy_, also, view=view))) == 1
    assert held_in(asked(ask, copy_, desk, view=view)) == {}
    assert one_of_documents(view, [copy_, desk], [copy_, desk]) is None
    assert dc.read_otherwise(view, copy_, copy_.calculation, [desk]) == ["memo"]
    assert dc.read_otherwise(view, copy_, copy_.calculation, [also]) == []
    # Where every loan's copy and desk are of one branch they are one relation, and where the
    # catalog has one alone the reading that names it says what the one that does not says.
    one = measured(view, loans())
    assert len(held_in(asked(ask, copy_, desk, view=one))) == 1
    single, plain = library("desk_branch"), charge("memo", None, "Loan charge: rate by day.")
    assert len(held_in(asked(ask, copy_, plain, view=single))) == 1


def test_whether_two_documents_say_one_thing_is_told_once_for_what_it_is_told_from(monkeypatch):
    """A question reads its documents' words several times over, each time on a copy of the same
    knowledge: the two are computed on rows once, and again where anything they are told from is
    another. No more are remembered than fit."""
    said = SAID["en"]
    both = [guide(said), memo(said, said.again)]
    computed: list[str] = []
    real = definition_meaning._calculated

    def counted(view, whole, others):
        computed.append(whole.document_id)
        return real(view, whole, others)

    monkeypatch.setattr(definition_meaning, "_calculated", counted)
    monkeypatch.setattr(definition_meaning, "_TOLD", type(definition_meaning._TOLD)())

    def told(view=HOTEL, stated=both, others=both):
        computed.clear()
        found = one_of_documents(view, stated, others)
        return found is not None and found.stated_in, [*computed]

    assert told() == (["guide", "memo"], ["guide", "memo"])
    assert told() == (["guide", "memo"], [])
    # What the question is given of the documents is no other knowledge.
    given = HOTEL.model_copy(update={"terms": asked(said.ask, *both).terms})
    assert given.terms and told(given) == (["guide", "memo"], [])
    # Another reading of one of them, its rule for another's word, another catalog.
    three = [both[0], memo(said, said.again, "2").model_copy(update={"meaning": said.other})]
    assert told(stated=three, others=three)[1] == ["guide", "memo"]
    ruled = both[1].model_copy()
    ruled._by_rule = "another"
    assert told(others=[both[0], ruled])[1] == ["guide", "memo"]
    [stays] = HOTEL.tables
    fewer = [c for c in stays.columns if c.name != "price"]
    other = HOTEL.model_copy(update={"tables": [stays.model_copy(update={"columns": fewer})]})
    assert told(other) == (False, ["guide", "memo"])
    assert told(other) == (False, [])
    # Of the same definitions held, those of another word, or the same in another order.
    third = memo(said, said.other, "3").model_copy(update={"document_id": "note"})
    held = [*both, third]
    assert told(others=held)[0] == ["guide", "memo"]
    assert told(stated=[both[0], third], others=held) == (False, ["guide", "note"])
    assert told(stated=both[::-1], others=held)[0] == ["memo", "guide"]
    monkeypatch.setattr(definition_meaning, "_TOLD_MOST", 1)
    assert told(other)[0] is False and told(other) == (False, [])
    assert len(definition_meaning._TOLD) == 1 and told()[1] == ["guide", "memo"]


# ---- what is made of such a word --------------------------------------------------------


def gap_of(said: Said, *stated: DocumentDefinition) -> DocumentDefinition:
    """A figure made of the word, read with what each document says of it."""
    word, words = said.gap
    of = {"derive": {"op": "difference", "of": 0, "other": 1}, "label": word}
    price = over("avg", "a", where(">=", "2", "guests"), column="price")
    wrote = measures(price, over("avg", "b", column="rebate"), of)
    named, apart = dc.each_as_one(stated, lambda these: len(these) > 1)
    assert apart == []
    return read_to(definition(word, words), wrote, *named)


@LANGUAGES
@ORDERS
def test_a_figure_made_of_the_word_is_read_with_it_as_its_documents_are(said, order):
    ours, same, other = guide(said), memo(said, said.again), memo(said, said.other, "3")
    beside = remark(said)
    # Its definitions are those of the documents that define it.
    [one], apart = dc.each_as_one([ours, beside][::order])
    assert apart == [] and one.meaning == said.guide
    assert dc.each_as_one([ours, same][::order]) == ([], [said.word])
    [one], apart = dc.each_as_one([ours, same][::order], lambda _: True)
    assert apart == [] and {part.document_id for part in one.parts} == {"guide", "memo"}
    asked_of: list[list[str]] = []
    dc.each_as_one([ours, same], lambda of: bool(asked_of.append([d.document_id for d in of])))
    assert asked_of == [["guide", "memo"]]
    # Read with both it stands while both say so, whichever comes first.
    gap = gap_of(said, *[ours, same][::order])
    assert dc.as_read(HOTEL, gap, [gap, ours, same]) is not None
    assert dc.as_read(HOTEL, gap, [gap, same, ours]) is not None
    for now in ([ours], [same], [ours, other], [ours, same, memo(said, said.other, "3", of=1)]):
        assert dc.as_read(HOTEL, gap, [gap, *now]) is None
    # Read again to another thing, or to nothing held, neither is sure of what the word is.
    for one_, two in ((ours, same), (same, ours)):
        now = one_.calculation.model_copy(update={"otherwise": [two.document_id]})
        parted = one_.model_copy(update={"calculation": now})
        assert dc.as_read(HOTEL, gap, [gap, parted, two]) is None
    # A remark changes nothing of what was read, and one read as such at first may define it.
    alone = gap_of(said, ours)
    assert dc.as_read(HOTEL, alone, [alone, ours, beside][::order]) is not None
    assert dc.as_read(HOTEL, alone, [alone, ours, same]) is None


@LANGUAGES
def test_a_word_written_alike_in_two_documents_is_one_whatever_was_read_of_it(said):
    """The same sentence in two documents: read or not, it is one definition of the word."""
    ours, copy_ = guide(said), in_words(said, said.guide)
    [one], apart = dc.each_as_one([ours, copy_])
    assert apart == [] and one.word == said.word
    gap = gap_of(said, ours, copy_)
    parted = ours.calculation.model_copy(update={"otherwise": ["memo"]})
    now = ours.model_copy(update={"calculation": parted})
    assert dc.as_read(HOTEL, gap, [gap, now, copy_]) is not None


# ---- a person who may read some of the documents ----------------------------------------


def shown(view: KnowledgeSnapshot, question: str) -> str:
    """All a person may be shown of what the question is read with."""
    terms = [t.model_dump(mode="json", exclude={"added_at"}) for t in view.terms]
    held = [d.words for d in held_in(view).values()]
    texts = [n.text for n in used_definition_notes(view, question)]
    return json.dumps([terms, held, texts], ensure_ascii=False)


@LANGUAGES
def test_a_person_is_told_by_the_documents_they_may_read_and_of_no_other(said):
    ours = guide(said)
    for theirs in (memo(said, said.again), memo(said, said.other, "3"), remark(said)):
        view = asked(said.ask, ours, theirs, reads="guide")
        [held] = held_in(view).values()
        assert held.id == document_id("guide", said.word)
        assert view.terms[0].documents == [] and noted(view, said.ask) == ["guide.pdf"]
        assert "memo" not in shown(view, said.ask) and theirs.meaning not in shown(view, said.ask)
    # The other one's reader is told by that alone.
    view = asked(said.ask, ours, memo(said, said.again), reads="memo")
    assert list(held_in(view)) == [document_id("memo", said.word)]
    assert "guide" not in shown(view, said.ask)
    view = asked(said.ask, ours, remark(said), reads="memo")
    assert held_in(view) == {} and view.terms[0].source == "document:memo"
    assert "guide" not in shown(view, said.ask)
    # Who may read both is told as anyone is.
    view = asked(said.ask, ours, memo(said, said.again), reads="guide memo")
    assert view.terms[0].documents == ["guide", "memo"]


@pytest.mark.parametrize(
    ("kept", "is_given"),
    [
        # A rule of the other document's is in it.
        ({"rules_of": {"guide": 1, "memo": 1}, "taken_from": ["memo"]}, False),
        # It was looked at, and ruled nothing of it.
        ({"rules_of": {"guide": 1, "memo": 1}, "taken_from": []}, True),
        # Read before that was kept: it may be in it.
        ({"rules_of": {"guide": 1, "memo": 1}}, False),
        ({}, True),
    ],
)
@pytest.mark.parametrize("is_adopted", [False, True])
def test_a_calculation_with_a_rule_of_a_document_not_theirs_is_not_given_them(
    kept, is_given, is_adopted
):
    """What the memo rules is seen in the calculation, and that there is a memo: a person who may
    not read it has the definition as their own document says it."""
    said = SAID["en"]
    d, view = guide(said, **kept), snapshot([STAYS])
    if is_adopted:
        stored = d.model_dump(mode="json")
        term = TermKnowledge(
            term=said.word, meaning=d.meaning, source="document:guide", added_by="u",
            added_at="2026-12-27T00:00:00Z", document_definition=stored,
        )  # fmt: skip
        view = apply_changes(view, [TermAdd(term=term)])
    each = [d, remark(said)]
    [held] = held_in(asked(said.ask, *each, view=view)).values()
    assert held.id == document_id("guide", said.word)
    [held] = held_in(asked(said.ask, *each, view=view, reads="guide memo")).values()
    assert held.id == document_id("guide", said.word)
    theirs = asked(said.ask, *each, view=view, reads="guide")
    assert bool(held_in(theirs)) == is_given
    # Its words are theirs all the same.
    [term] = theirs.terms
    assert said.guide in term.meaning and term.source == "document:guide"
    # What everyone else is given is as it was.
    assert view.terms == [] or view.terms[0].document_definition == d.model_dump(mode="json")


def test_the_sentence_a_person_may_read_says_what_it_says_without_the_rule():
    """ "A stay of 7 nights or more is long", and a memo that leaves out those called off."""
    said = "A stay with 2 guests or more is a shared stay."
    structure = {
        "mapped": True, "table": "hotel.stays", "aggregation": "count",
        "conditions": [where(">=", "2", "guests")],
    }  # fmt: skip
    d = definition("Shared stay", said, usable=True, structure=structure)
    rows = {"kind": "condition", "table": "hotel.stays"}
    both = {"all_of": [where(">=", "2", "guests"), where("!=", "X")]}
    held = HeldDefinition.model_validate(
        {
            **rows, "id": document_id("guide", "Shared stay"), "term": "Shared stay",
            "words": said, "whole": True, "condition": both,
        }
    )  # fmt: skip
    d.calculation = ReadCalculation(held=held.model_dump(mode="json"), taken_from=["memo"])
    ask, other = "How many shared stays are there?", in_words(SAID["en"], "A memo.")
    everyone = asked(ask, d, other)
    assert everyone._document_definitions[0].structure is None
    theirs = asked(ask, d, other, reads="guide")
    [mine] = theirs._document_definitions
    assert mine.structure == structure and mine.calculation is None and held_in(theirs) == {}


# ---- a class nobody gave a limit --------------------------------------------------------


def test_a_question_back_cites_each_document_the_definition_is_of():
    """The class a document names and gives no limit is asked back of the person who asks for its
    rows, beside the documents it is written in."""
    texts = {
        "guide": "A site above 5 is Well kept, and a Neglected site is usually around 2.",
        "memo": "Well kept is a site above 5; a Neglected one is usually around 2.",
    }
    clause = {
        of: words.split(", and ")[-1].split("; ")[-1].rstrip(".") for of, words in texts.items()
    }
    each = []
    for of, words in texts.items():
        named = [("care.site", "score")]
        d = definition("Upkeep level", words, of=of, read_as_words=True, named=named)
        wrote = record(limit("Well kept", "site.score > 5"), typical("Neglected", clause[of]))
        found = held_to_words(SHOT, d, [], wrote)
        assert isinstance(found, ReadCalculation) and found.held is not None, found
        d.calculation = found
        each.append(d)
    question = "How many sites by upkeep level?"
    for reads, documents in (("", ["guide", "memo"]), ("guide", ["guide"]), ("memo", ["memo"])):
        view = asked(question, *each, reads=reads, view=SHOT)
        whole = document_id(documents[0], "Upkeep level")
        assert whole in held_in(view)
        result, _ = answered(view, question, spec(dimensions=[by(whole)]))
        assert result.status == "needs_clarification"
        assert (result.clarification.term, result.clarification.documents) == (
            "Neglected",
            documents,
        )


def test_the_statements_of_each_document_stay_its_own():
    """Joined, the definition is still computed by one document's calculation, which stands while
    that document's statements of the word are those it was read of."""
    said = SAID["en"]
    both = [guide(said), memo(said, said.again)]
    one = one_of_documents(HOTEL, both, both)
    assert one is not None and one.parts == [both[0]] == together([both[0]]).parts
    assert one.stated_in == ["guide", "memo"] and both[0].stated_in == []
    assert dc.as_read(HOTEL, one, both) is not None
