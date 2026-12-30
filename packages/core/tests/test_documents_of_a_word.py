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

from core.documents.model import ExampleApart
from core.knowledge.document_definitions import (
    OF_ANOTHER,
    CalculationLack,
    DocumentDefinition,
    ReadCalculation,
    SettledRelation,
    defining,
    held_in_view,
    together,
)
from core.knowledge.edit import TermAdd, apply_changes
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.query import definition_meaning
from core.query import document_calculation as dc
from core.query.calculation_review import questions
from core.query.definition_choice import (
    document_terms,
    formulas_of,
    used_definition_notes,
    with_document_held,
)
from core.query.definition_meaning import compared, forms_of, one_of_documents
from core.query.definition_notes import MOST_ASKED, MOST_SAID
from core.query.definitions_read import read_with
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


def ruled(d: DocumentDefinition, guests: str) -> DocumentDefinition:
    """The definition as a rule of its document changes it: from other guests on."""
    held = json.loads(json.dumps(d.calculation.held))
    held["measures"][0]["filters"][0]["value"] = guests
    return d.model_copy(update={"calculation": d.calculation.model_copy(update={"held": held})})


def parted(d: DocumentDefinition, *others: str) -> DocumentDefinition:
    """The definition with what was found when it was read: those documents read its word
    otherwise."""
    found = d.calculation.model_copy(update={"otherwise": [*others]})
    return d.model_copy(update={"calculation": found})


NOT_HELD = ReadCalculation(why="open")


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
@ORDERS
def test_one_sentence_in_two_documents_is_one_while_the_rules_of_both_leave_it_so(said, order):
    """Computed alike it is of both by name. By a rule of the memo's it is another thing there,
    and the first of the two was taken; where one alone was read, nothing says so."""
    ours, theirs = guide(said), memo(said, said.guide)
    both = [ours, theirs][::order]
    view = asked(said.ask, *both)
    [term] = view.terms
    assert term.documents == [d.document_id for d in both] and term.meaning.count(said.guide) == 1
    assert list(held_in(view)) == [document_id(both[0].document_id, said.word)]
    view = asked(said.ask, *[ours, ruled(theirs, "3")][::order])
    assert held_in(view) == {} and view.terms == [] and noted(view, said.ask) == []
    both = [ours, in_words(said, said.guide)][::order]
    view = asked(said.ask, *both)
    [term] = view.terms
    assert (term.source, term.documents) == (f"document:{both[0].document_id}", [])
    assert list(held_in(view)) == [document_id("guide", said.word)] * (order == 1)


@LANGUAGES
@ORDERS
@pytest.mark.parametrize("found", ["guide", "memo", "guide memo"])
def test_two_found_apart_are_one_once_both_are_read_to_one_thing(said, order, found):
    """2026-12-29: a handbook's figure was read while a memo's was another still. The memo's was
    read after it, by the rules of both, to the same; the handbook's kept what was found of it
    then, and a question by the word was given neither."""
    ours, theirs = guide(said), memo(said, said.again)
    ours = parted(ours, "memo") if "guide" in found else ours
    theirs = parted(theirs, "guide") if "memo" in found else theirs
    both = [ours, theirs][::order]
    assert all(dc.as_read(HOTEL, d, both) is not None for d in both)
    view = asked(said.ask, *both)
    [term] = view.terms
    assert term.documents == [d.document_id for d in both]
    assert [*held_in(view)] == [document_id(both[0].document_id, said.word)]
    assert noted(view, said.ask) == [", ".join(d.document_name for d in both)]
    # Who may read one of them is told by that alone, as before.
    for of in ("guide", "memo"):
        theirs_alone = asked(said.ask, *both, reads=of)
        assert [*held_in(theirs_alone)] == [document_id(of, said.word)]
        assert theirs_alone.terms[0].documents == []


@LANGUAGES
@ORDERS
def test_two_found_apart_are_neither_while_they_are(said, order):
    """What the other holds now is another figure, or nothing: not read since, or left open. Of a
    form only another release knows, nothing is known."""
    ours = parted(guide(said), "memo")
    unread = in_words(said, said.again)
    of_another_form = memo(said, said.again)
    of_another_form.calculation.held["kind"] = "a kind of later"
    note = read_to(in_words(said, said.other, of="note"), average("3"))
    for theirs in (
        [memo(said, said.other, "3")],
        [unread],
        [unread.model_copy(update={"calculation": NOT_HELD})],
        [of_another_form],
        # It is one with the first of two that part from it, and not with the other.
        [memo(said, said.again), note],
    ):
        found = parted(ours, *(d.document_id for d in theirs))
        each = [found, *theirs][::order]
        assert dc.as_read(HOTEL, found, each) is None
        view = asked(said.ask, *each)
        assert held_in(view) == {} and view.terms == []
    # A document that defines the word by nothing now is no other one, and one that was not found
    # to part from it is not asked here.
    other_word = memo(said._replace(word=said.gap[0]), said.other, "3")
    by_rule = memo(said, said.other, "3")
    by_rule._by_rule = "another"
    for theirs in ([], [other_word], [by_rule], [memo(said, said.again), note]):
        assert dc.as_read(HOTEL, ours, [ours, *theirs][::order]) is not None


@LANGUAGES
@ORDERS
@pytest.mark.parametrize(
    ("second", "stands"),
    [
        # What it states a second time is read with the first, and kept there.
        (ReadCalculation(why="read_together"), True),
        (NOT_HELD, False),
        (None, False),
        ("3", False),
    ],
)
def test_one_found_apart_is_one_once_all_the_other_states_is(said, order, second, stands):
    ours, theirs = parted(guide(said), "memo"), memo(said, said.again)
    more = in_words(said, said.other)
    if second == "3":
        more = read_to(more, average("3"))
    else:
        more = more.model_copy(update={"calculation": second})
    assert (dc.as_read(HOTEL, ours, [ours, *[theirs, more][::order]]) is not None) is stands
    # With what it was read to gone, what is left of it says nothing of what it is.
    assert dc.as_read(HOTEL, ours, [ours, more]) is None


def test_what_two_found_apart_are_now_is_told_once_for_what_it_is_told_from(monkeypatch):
    """A question asks it of its words several times over, each time on a copy of the same
    knowledge, and telling it computes both on rows."""
    said = SAID["en"]
    ours, theirs = parted(guide(said), "memo"), memo(said, said.again)
    told: list[bool] = []
    real = dc._one_figure

    def counted(*of):
        told.append(real(*of))
        return told[-1]

    monkeypatch.setattr(dc, "_one_figure", counted)
    dc._told_of.cache_clear()
    for terms in ([], [adopted(theirs)], []):
        copy_ = HOTEL.model_copy(update={"terms": terms})
        assert dc.as_read(copy_, ours.model_copy(deep=True), [theirs]) is not None
    assert told == [True]
    # Another reading of either, or another catalog, is told of anew.
    assert dc.as_read(HOTEL, ours, [ruled(theirs, "3")]) is None
    assert dc.as_read(HOTEL, ruled(ours, "3"), [theirs]) is None
    assert told == [True, False, False]
    [stays] = HOTEL.tables

    def without(name: str) -> KnowledgeSnapshot:
        fewer = [c for c in stays.columns if c.name != name]
        return HOTEL.model_copy(update={"tables": [stays.model_copy(update={"columns": fewer})]})

    assert dc.as_read(without("rebate"), ours, [theirs]) is not None and len(told) == 4
    # Of one that shows none of what they are read on, as to who is kept to less, nothing is told.
    assert dc.as_read(without("guests"), ours, [theirs]) is None
    told.clear()
    # What was found of no other is not asked.
    assert dc.as_read(HOTEL, guide(said), [theirs]) is not None and told == []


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


# ---- one that says it whole by its sentence, and one that is read with rules -----------


def in_full(said: Said, words: str, of: str = "guide", **extra: Any) -> DocumentDefinition:
    """One whose sentence alone, read whole, says what the word is."""
    structure = {
        "mapped": True, "table": "hotel.stays", "aggregation": "avg", "column": "price",
        "conditions": [where(">=", "2", "guests")],
    }  # fmt: skip
    return definition(said.word, words, of=of, usable=True, structure=structure, **extra)


@LANGUAGES
@ORDERS
def test_a_sentence_that_is_whole_is_held_against_what_another_document_is_read_to(said, order):
    """2026-12-27: the handbook's sentence was given with the memo's calculation, under the
    handbook's name."""
    ours = in_full(said, said.guide)
    view = asked(said.ask, *[ours, memo(said, said.again)][::order])
    assert list(held_in(view)) == [document_id("memo", said.word)]
    # It is each of theirs, and the one it is computed by is told first.
    [term] = view.terms
    assert (term.source, term.documents) == ("document:memo", ["memo", "guide"])
    assert said.guide in term.meaning and said.again in term.meaning
    assert noted(view, said.ask) == ["memo.pdf, guide.pdf"]
    # Read to another thing, of other words or by the memo's rules of the same, neither is given.
    for theirs in (memo(said, said.other, "3"), ruled(memo(said, said.guide), "3")):
        view = asked(said.ask, *[ours, theirs][::order])
        assert held_in(view) == {} and view.terms == [] and noted(view, said.ask) == []
    # Where all the handbook says was read to the same too, it is computed by the first of them.
    mine = ours.model_copy(update={"calculation": guide(said).calculation})
    both = [mine, memo(said, said.again)][::order]
    view = asked(said.ask, *both)
    assert list(held_in(view)) == [document_id(both[0].document_id, said.word)]
    assert view.terms[0].documents == [d.document_id for d in both]
    [given] = formulas_of(view, said.ask)
    assert (given.usable, given.structure) == (False, None)


@LANGUAGES
@ORDERS
def test_what_another_document_says_of_it_that_is_not_computed_is_said_beside_it(said, order):
    """Each by its own document's name, as before."""
    unread = in_words(said, said.other)
    # A calculation of the word as it was said before is none of what the memo says now.
    before = memo(said, said.other, "3").calculation
    pinned = {document_id("memo", said.word): said.again}
    for calculation in (
        None,
        ReadCalculation(why="open"),
        before.model_copy(update={"written_with": pinned}),
    ):
        theirs = unread.model_copy(update={"calculation": calculation})
        view = asked(said.ask, *[in_full(said, said.guide), theirs][::order])
        [term] = view.terms
        assert term.source == "document:guide" and held_in(view) == {}
        assert "guests" in {r.column for r in term.refers}
        first, _, after = term.meaning.partition("memo.pdf")
        assert said.guide in first and said.other in after


@LANGUAGES
@ORDERS
def test_a_document_that_says_it_both_ways_says_what_all_of_it_is_read_to(said, order):
    """Two documents say it whole and alike, and one more sentence of the handbook was read with
    the first, or was not."""
    both = [in_full(said, said.guide), in_full(said, said.again, of="memo")][::order]
    more = in_words(said, said.other, of="guide")
    view = asked(said.ask, *both, more)
    [term] = view.terms
    assert held_in(view) == {} and term.source == f"document:{both[0].document_id}"
    assert "guests" in {r.column for r in term.refers} and said.other in term.meaning
    again = guide(said)
    view = asked(said.ask, *both, again)
    assert list(held_in(view)) == [document_id("guide", said.word)]
    assert view.terms[0].documents == ["guide", "memo"]
    view = asked(said.ask, *both, ruled(again, "3"))
    assert held_in(view) == {} and view.terms == []
    # Of the handbook alone it is as it was: its structure, and what it is read to; and so beside
    # what the memo says and nothing computes.
    mine = both[both[0].document_id != "guide"]
    [term] = asked(said.ask, mine, again).terms
    assert term.source == "document:guide" and term.held is not None
    assert "guests" in {r.column for r in term.refers}
    [term] = asked(said.ask, mine, again, in_words(said, said.other)).terms
    assert term.source == "document:guide" and "guests" in {r.column for r in term.refers}
    # Two that say it whole and nothing more are as their sentences say, whatever is held of one.
    read = mine.model_copy(update={"calculation": again.calculation})
    [term] = asked(said.ask, *(read if d is mine else d for d in both)).terms
    assert term.documents == [] and "guests" in {r.column for r in term.refers}


@pytest.mark.parametrize("order", [1, -1])
def test_a_list_of_figures_is_none_where_another_document_computes_the_word(order):
    ask = "What are the takings?"
    words = "The takings: the room price and the rebate."
    members = [{"word": "Room price"}, {"word": "Rebate"}]
    listed = definition("Takings", words, usable=True, members=members)
    theirs = definition("Takings", "The takings are the price of all stays.", of="memo", **WORDS)
    read = read_to(theirs, measures(over("sum", "takings", column="price")))
    for one, given in ((None, 1), (theirs, 1), (read, 0)):
        view = asked(ask, *[d for d in (listed, one) if d][::order])
        assert held_in(view) == {}
        assert [t.source for t in view.terms] == ["document:guide"] * given


@pytest.mark.parametrize("order", [1, -1])
def test_codes_listed_beside_a_sentence_are_one_more_thing_said_of_the_word(order):
    """The rows of one code, and in the memo what the code is called: the same rows. The code of
    another column is another thing."""
    called_off = {"table": "hotel.stays", "column": "state", "value": "X", "label": "Called off"}
    said = "A stay called off is one in state X."
    rows = {"mapped": True, "table": "hotel.stays", "aggregation": "count"}
    in_state = rows | {"conditions": [where("=", "X")]}
    wrote = {"kind": "condition", "condition": where("=", "X")}
    theirs = read_to(definition("Called off", "In state X it was called off.", of="memo"), wrote)
    ask = "How many stays were called off?"
    for labels, is_one in (
        ([], True),
        ([called_off], True),
        ([called_off | {"column": "sort", "value": "3"}], False),
    ):
        ours = [definition("Called off", said, usable=True, structure=in_state)]
        if labels:
            codes = {"mapped": True, "code_labels": labels}
            ours.append(definition("Called off", "X: called off.", usable=True, structure=codes))
        view = asked(ask, *[*ours, theirs][::order])
        assert [sorted(t.documents) for t in view.terms] == [["guide", "memo"]] * is_one
        assert list(held_in(view)) == [document_id("memo", "Called off")] * is_one


@pytest.mark.parametrize("order", [1, -1])
def test_a_column_s_codes_named_by_themselves_say_nothing_beside_what_another_computes(order):
    codes = [{"table": "hotel.stays", "column": "sort", "value": v, "label": v} for v in "123"]
    structure = {"mapped": True, "code_labels": codes}
    listed = definition("Sort", "A sort is 1, 2 or 3.", usable=True, structure=structure)
    theirs = definition("Sort", "The sort is a stay in state X.", of="memo", read_as_words=True)
    read = read_to(theirs, {"kind": "condition", "condition": where("=", "X")})
    ask = "How many stays of each sort?"
    for one, source in ((None, "guide"), (theirs, "guide"), (read, "memo")):
        view = asked(ask, *[d for d in (listed, one) if d][::order])
        [term] = view.terms
        assert term.source == f"document:{source}"
        assert ("1, 2 or 3" in term.meaning) is (source == "guide")
        assert list(held_in(view)) == [document_id("memo", "Sort")] * (source == "memo")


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
    # Read again to another thing, or to nothing held, neither is sure of what the word is. Read
    # to one thing after that, both are, whatever one was found to be before.
    for one_, two in ((ours, same), (same, ours)):
        now = parted(one_, two.document_id)
        for then in (ruled(two, "3"), two.model_copy(update={"calculation": NOT_HELD})):
            assert dc.as_read(HOTEL, gap, [gap, now, then][::order]) is None
        assert dc.as_read(HOTEL, gap, [gap, now, two][::order]) is not None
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
    assert dc.as_read(HOTEL, gap, [gap, parted(ours, "memo"), copy_]) is not None


# ---- a word its document works out in numbers otherwise than it rules --------------------


TWO_FIGURES = ExampleApart(by_rule="12.50", written="10.00")


def worked_apart(d: DocumentDefinition) -> DocumentDefinition:
    return d.model_copy(update={"example_apart": TWO_FIGURES})


@LANGUAGES
@ORDERS
def test_nothing_is_computed_of_a_word_its_document_says_two_things_of(said, order):
    """Its words are given, and which of the two is meant is its owner's to say."""
    ours, same = guide(said), memo(said, said.again)
    apart, gap = worked_apart(ours), gap_of(said, ours)
    for one, stands in ((ours, True), (apart, False)):
        view = asked(said.ask, one)
        assert bool(held_in(view)) == stands
        [term] = view.terms
        assert said.guide in term.meaning and term.source == "document:guide"
        # So with what is made of it, and with what another document says of the word.
        assert bool(dc.as_read(HOTEL, one, [gap, one][::order])) == stands
        assert bool(dc.as_read(HOTEL, gap, [gap, one][::order])) == stands
        assert bool(held_in(asked(said.ask, *[one, same][::order]))) == stands
        assert bool(forms_of(HOTEL, [one], [])) == stands


@LANGUAGES
def test_a_sentence_its_document_works_out_otherwise_counts_no_rows(said):
    structure = {
        "mapped": True, "table": "hotel.stays", "aggregation": "count",
        "conditions": [where(">=", "2", "guests")],
    }  # fmt: skip
    d = definition(said.word, said.guide, usable=True, structure=structure)
    for one, read in ((d, structure), (worked_apart(d), None)):
        [given] = asked(said.ask, one)._document_definitions
        assert (given.structure, given.usable, given.meaning) == (read, bool(read), said.guide)
        assert given.example_apart == one.example_apart
        assert bool(forms_of(HOTEL, [one], [])) == bool(read)


def told_apart(view: KnowledgeSnapshot, question: str) -> list[dict]:
    """What an answer to the question says of a word its document works out otherwise."""
    said = used_definition_notes(view, question)
    return [n.params for n in said if n.code == "figure.document_example_apart"]


@LANGUAGES
@ORDERS
def test_an_answer_by_such_a_word_tells_what_the_document_s_own_case_comes_to(said, order):
    """Whether or not the question was given what it says: passages that are not one are none."""
    ours, theirs = guide(said), memo(said, said.other, "3")
    beside = worked_apart(in_words(said, said.other, of="guide"))
    page = beside.model_copy(update={"citations": ["document:guide#analysis-1/segment-9"]})
    more = ExampleApart(by_rule="7", written="8")
    others = theirs.model_copy(update={"example_apart": more})
    another = page.model_copy(update={"example_apart": more})
    told = {"word": said.word, "by_rule": "12.50", "written": "10.00"}
    of_memo = told | {"by_rule": "7", "written": "8"}
    for each, terms, two in (
        ([ours], 1, []),
        ([worked_apart(ours)], 1, [told]),
        # Where its rule stands, or where the case does; and by both, once.
        ([ours, beside], 1, [told]),
        ([ours, page], 0, [told]),
        ([worked_apart(ours), page], 0, [told]),
        # Of two cases of one document, one says it.
        ([worked_apart(ours), another], 0, [told, of_memo][::order][:1]),
        # By another document alone, and by each of two: alike once.
        ([ours, worked_apart(theirs)], 0, [told]),
        ([worked_apart(ours), worked_apart(theirs)], 0, [told]),
        ([worked_apart(ours), others], 0, [told, of_memo][::order]),
    ):
        view = asked(said.ask, *each[::order])
        assert (len(view.terms), told_apart(view, said.ask)) == (terms, two), each
        # Nothing of it is said to who asks of something else.
        assert told_apart(view, "2026-12-29?") == []


@LANGUAGES
@ORDERS
def test_an_answer_by_what_is_made_of_such_a_word_tells_it_too(said, order):
    ours, (word, words) = guide(said), said.gap
    gap = gap_of(said, ours)
    ask = said.ask.replace(said.word if said.word in said.ask else said.word.lower(), word)
    for each, two in (
        ([gap, ours], []),
        ([gap, worked_apart(ours)], [said.word]),
        ([worked_apart(gap), ours], [word]),
    ):
        view = asked(ask, *each[::order])
        assert words in view.terms[0].meaning
        assert [told["word"] for told in told_apart(view, ask)] == two
    # What is made of a word is no part of what the word is.
    assert told_apart(asked(said.ask, *each[::order]), said.ask) == []


@LANGUAGES
def test_a_word_the_person_defined_is_theirs_whatever_its_document_works_out(said):
    mine = TermKnowledge(
        term=said.word, meaning="-", source="glossary", added_by="u",
        added_at="2026-12-29T00:00:00Z",
    )  # fmt: skip
    view = apply_changes(snapshot([STAYS]), [TermAdd(term=mine)])
    each = [worked_apart(guide(said))]
    assert told_apart(asked(said.ask, *each), said.ask) != []
    assert told_apart(asked(said.ask, *each, view=view), said.ask) == []


@LANGUAGES
def test_its_owner_is_asked_which_of_the_two_the_document_means(said):
    """Whatever was read of it, or nothing: that comes before all else of it."""
    ours, asks = guide(said), [{"kind": "example_apart", "by_rule": "12.50", "written": "10.00"}]
    assert questions(HOTEL, ours) == []
    left = CalculationLack(name=said.word, why="other", asks="?")
    for read in (
        ours.calculation,
        None,
        ReadCalculation(why="statements_apart", lacks=[left]),
        ReadCalculation(why="open", lacks=[left]),
    ):
        d = ours.model_copy(update={"calculation": read})
        assert questions(HOTEL, worked_apart(d)) == asks
        assert {"kind": "missing", "ask": "?"} in questions(HOTEL, d) or not read or read.held


# ---- a word that is computed while its owner is asked something of it ----------------------


# What the handbook leaves open of its stays.
OPEN = {
    "Stay price": "Are the stays of the staff counted too?",
    "숙박 단가": "직원이 묵은 숙박도 셉니까?",
    "宿泊単価": "従業員の宿泊も数えますか。",
}


def asks_still(d: DocumentDefinition, *asks: str, **more: Any) -> DocumentDefinition:
    left = [CalculationLack(name=f"q{n}", why="which_rows", asks=a) for n, a in enumerate(asks)]
    read = d.calculation.model_copy(update={"still_asks": left, **more})
    return d.model_copy(update={"calculation": read})


def told_open(view: KnowledgeSnapshot, question: str) -> list[dict]:
    said = used_definition_notes(view, question)
    return [n.params for n in said if n.code == "figure.document_left_open"]


@LANGUAGES
@ORDERS
def test_an_answer_by_a_word_whose_owner_is_asked_something_tells_what(said, order):
    """It is computed as it is read, and the figure may be another once that is said."""
    ours, theirs, ask = guide(said), memo(said, said.again), OPEN[said.word]
    d = asks_still(ours, ask)
    view = asked(said.ask, d)
    assert held_in(view) == held_in(asked(said.ask, ours)) != {}
    assert told_open(view, said.ask) == [{"word": said.word, "asks": ask}]
    assert ask in " ".join(n.text for n in used_definition_notes(view, said.ask))
    # Nothing of it is said to who asks of something else, nor where nothing is asked.
    assert told_open(view, "2026-12-30?") == told_open(asked(said.ask, ours), said.ask) == []
    # Of a word two documents define alike, what each leaves open; alike once.
    for other, more in (
        (theirs, []),
        (asks_still(theirs, "2?"), ["2?"]),
        (asks_still(theirs, ask), []),
    ):
        told = told_open(asked(said.ask, *[d, other][::order]), said.ask)
        assert [x["asks"] for x in told] == [ask, *more][:: order if more else 1]
    # Of what is computed by nothing, its owner alone is asked.
    left = ReadCalculation(why="open", lacks=d.calculation.still_asks)
    assert told_open(asked(said.ask, d.model_copy(update={"calculation": left})), said.ask) == []


@LANGUAGES
def test_as_much_of_it_is_said_as_an_answer_has_room_for(said):
    asks = ["a" * 400, "a" * 400, " ", "b?", "c?", "d?"]
    view = asked(said.ask, asks_still(guide(said), *asks))
    assert told_open(view, said.ask) == [
        {"word": said.word, "asks": " / ".join(["a" * MOST_SAID, "b?", "c?"])}
    ]
    assert MOST_ASKED == 3


@LANGUAGES
def test_what_a_person_defines_or_may_not_read_is_asked_of_no_one_by_an_answer(said):
    mine = TermKnowledge(
        term=said.word, meaning="-", source="glossary", added_by="u",
        added_at="2026-12-30T00:00:00Z",
    )  # fmt: skip
    ask = OPEN[said.word]
    d = asks_still(guide(said), ask, rules_of={"guide": 1, "memo": 1}, taken_from=[])
    view = apply_changes(snapshot([STAYS]), [TermAdd(term=mine)])
    assert told_open(asked(said.ask, d, view=view), said.ask) == []
    # It may be in the words of any document it was read with.
    for reads, told in (("guide", []), ("guide memo", [{"word": said.word, "asks": ask}])):
        theirs = asked(said.ask, d, reads=reads)
        assert held_in(theirs) != {} and told_open(theirs, said.ask) == told
        assert (ask in shown(theirs, said.ask)) == bool(told)


@LANGUAGES
def test_its_owner_is_asked_what_it_asks_still(said):
    d = asks_still(guide(said), OPEN[said.word], "", OPEN[said.word], "x" * 501)
    assert questions(HOTEL, d) == [{"kind": "missing", "ask": OPEN[said.word]}]
    # Before all else of it, that its document says two things.
    assert [q["kind"] for q in questions(HOTEL, worked_apart(d))] == ["example_apart"]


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


@LANGUAGES
@ORDERS
def test_what_a_document_works_out_is_no_one_s_who_may_not_read_it(said, order):
    """Neither of its two numbers, nor that there are two: they are told as if it said nothing."""
    ours, theirs = guide(said), worked_apart(memo(said, said.other, "3"))
    both = [ours, theirs][::order]
    for reads in ("guide", "memo", "guide memo"):
        _, found = held_in_view(HOTEL, both, whole=False, reads=lambda d, of=reads: d in of.split())
        assert sorted(d.document_id for d in found) == reads.split()
        given = json.dumps([d.model_dump(mode="json") for d in found])
        assert all((n in given) == ("memo" in reads) for n in ("12.50", "10.00", "example_apart"))
    view, alone = asked(said.ask, *both, reads="guide"), asked(said.ask, ours)
    assert held_in(view) == held_in(alone) != {}
    assert shown(view, said.ask) == shown(alone, said.ask)
    # Who may read both is given neither, for the two do not say one thing, and is told of the
    # memo's; and so is who may read that alone.
    assert held_in(asked(said.ask, *both)) == {}
    for reads in ("", "guide memo", "memo"):
        view = asked(said.ask, *both, reads=reads)
        [told] = told_apart(view, said.ask)
        assert (told["by_rule"], told["written"]) == ("12.50", "10.00")
        assert all(n in shown(view, said.ask) for n in ("12.50", "10.00"))
        # The answer is kept with the memo, and shown later to nobody who may not read it.
        read = read_with(view, view._document_definitions, said.ask, "SELECT 1")
        assert any(key.startswith("memo#") for key in read)


def adopted(d: DocumentDefinition) -> TermKnowledge:
    """The term a person made of it."""
    return TermKnowledge(
        term=d.word, meaning=d.meaning, source=f"document:{d.document_id}", added_by="u",
        added_at="2026-12-27T00:00:00Z", document_definition=d.model_dump(mode="json"),
    )  # fmt: skip


@pytest.mark.parametrize(
    ("kept", "is_given"),
    [
        # A rule of the other document's is in it.
        ({"rules_of": {"guide": 1, "memo": 1}, "taken_from": ["memo"]}, False),
        # It was looked at, and ruled nothing of it.
        ({"rules_of": {"guide": 1, "memo": 1}, "taken_from": []}, True),
        # It says what a word of it means, which the definitions they are given say or do not.
        (
            {"rules_of": {"guide": 1, "memo": 1}, "taken_from": ["memo"], "words_from": ["memo"]},
            True,
        ),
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
        view = apply_changes(view, [TermAdd(term=adopted(d))])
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


MEMO_S = "the memo's own words"
BESIDE = {
    "left_out": {"left_out": [MEMO_S]},
    "grounds": {"grounds": [MEMO_S]},
    "read_anew": {"read_anew": {"words": MEMO_S}},
    "name": {"settled": [SettledRelation(name=MEMO_S, ways=[["a"], ["b"]])]},
    "asks": {"settled": [SettledRelation(name="", asks=MEMO_S, ways=[["a"], ["b"]])]},
}


@pytest.mark.parametrize("is_adopted", [False, True])
@pytest.mark.parametrize("beside", BESIDE.values(), ids=list(BESIDE))
def test_a_calculation_only_read_beside_a_document_is_given_without_what_stands_beside_it(
    beside, is_adopted
):
    """What a reading left out, what it took from the data, what it asked and what a later one
    makes of the words may each be in the words of any document it was read with."""
    said, memo_s = SAID["en"], MEMO_S
    read = {"rules_of": {"guide": 1, "memo": 1}, "taken_from": [], **beside}
    d, view = guide(said, **read), snapshot([STAYS])
    if is_adopted:
        view = apply_changes(view, [TermAdd(term=adopted(d))])
    held = [] if is_adopted else [d]

    def given(reads: str) -> ReadCalculation:
        now, found = held_in_view(view, held, whole=False, reads=lambda at: at in reads.split())
        stored = [t.document_definition for t in now.terms]
        [one] = found or [DocumentDefinition.model_validate(x) for x in stored]
        return one.calculation

    whole, theirs = given("guide memo"), given("guide")
    assert whole == d.calculation
    assert memo_s not in theirs.model_dump_json()
    # What it computes, and all that says whether it still stands, is as it was.
    left = {"left_out", "grounds", "read_anew", "settled"}
    assert theirs.model_dump(exclude=left) == whole.model_dump(exclude=left)
    assert [q.ways for q in theirs.settled] == [q.ways for q in whole.settled]
    assert memo_s in d.calculation.model_dump_json()


@pytest.mark.parametrize("is_adopted", [False, True])
@pytest.mark.parametrize(
    ("kept", "is_given"),
    [
        ({"rules_of": {"guide": 1, "memo": 1}, "taken_from": ["memo"]}, True),
        # Written again by a release that keeps neither, or only what it was read with.
        ({}, False),
        ({"rules_of": {"guide": 1}}, False),
    ],
)
def test_what_is_another_document_s_and_no_longer_says_whose_is_no_one_s_kept_to_part(
    kept, is_given, is_adopted
):
    """2026-12-27: a definition whose calculation carried out the manual's rule was written again
    by the release before, put back for a while, which knew nothing of what it was taken from:
    who may read the guide alone was counted by the manual's rule from then on."""
    said = SAID["ko"]
    d, view = guide(said, written_with={OF_ANOTHER: ""}, **kept), snapshot([STAYS])
    if is_adopted:
        view = apply_changes(view, [TermAdd(term=adopted(d))])
    held = [] if is_adopted else [d]
    # It names no word: for who reads every document, what is computed stands.
    assert held_in(asked(said.ask, *held, view=view))
    assert bool(held_in(asked(said.ask, *held, view=view, reads="guide memo"))) == is_given
    assert not held_in(asked(said.ask, *held, view=view, reads="guide"))
    # One read to nothing held computes nothing by anyone's rule: what it asks is still asked.
    unheld = ReadCalculation(why="open", written_with={OF_ANOTHER: ""})
    assert unheld.comes_from == unheld.told_by == []


def test_a_document_calling_itself_one_says_nothing_of_what_is_another_document_s():
    """That it is another's is kept among the words it is made of, and is none: no document is one
    that may rule of it for saying so."""
    view, d = snapshot([STAYS]), guide(SAID["en"], rules_of={"guide": 1, "manual": 1})
    d.calculation.written_with[OF_ANOTHER] = ""
    other = definition("Folder", "A document: what the desk keeps.", of="memo")
    assert dc.as_read(view, d, [other]) is not None
    d.calculation.written_with["Folder"] = dc.says(other)
    assert dc.as_read(view, d, [other]) is None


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


def test_a_figure_of_a_word_another_document_defines_is_its_words_for_who_may_not_read_that():
    """ "A shared stay is a stay with 2 guests or more that is confirmed", and a memo that says
    which are: its sentence alone is read as less than it says, and that is not given as it."""
    said = "A shared stay is a stay with 2 guests or more that is a confirmed stay."
    structure = {
        "mapped": True, "table": "hotel.stays", "aggregation": "count",
        "conditions": [where(">=", "2", "guests")],
    }  # fmt: skip
    d = definition("Shared stay", said, usable=True, structure=structure)
    rows = {"mapped": True, "table": "hotel.stays", "conditions": [where("!=", "X")]}
    called = {"of": "memo", "usable": True, "structure": rows}
    confirmed = definition("Confirmed stay", "One not called off.", **called)
    both = {"all_of": [where(">=", "2", "guests"), where("!=", "X")]}
    held = HeldDefinition.model_validate(
        {
            "kind": "condition", "table": "hotel.stays", "id": document_id("guide", d.word),
            "term": d.word, "words": said, "whole": True, "condition": both,
        }
    )  # fmt: skip
    d.calculation = ReadCalculation(
        held=held.model_dump(mode="json"),
        written_with={confirmed.word: dc.says(confirmed)},
        taken_from=["memo"],
        words_from=["memo"],
    )
    ask = "How many shared stays are there?"
    assert [*held_in(asked(ask, d, confirmed, reads="guide memo"))] == [held.id]
    theirs = asked(ask, d, confirmed, reads="guide")
    [mine] = theirs._document_definitions
    assert held_in(theirs) == {} and mine.structure is None and mine.meaning == said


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
