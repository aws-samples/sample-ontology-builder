"""The other names a document gives a word it defines (core.query.document_names): what a reading of
its words writes as one, held to the clause that says so; kept where two readings found it; and a
question that says it is given the definition, unless something else goes by that name. A theatre's
seats; the models are fakes."""

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from figure_sql import answered
from test_query_semantics import column, run, snapshot, table

from core.knowledge.document_definitions import (
    DocumentDefinition,
    ReadCalculation,
    as_shown,
    held_in_view,
    with_names,
    with_names_read,
)
from core.knowledge.edit import TermAdd, apply_changes
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TermKnowledge
from core.query import document_calculation as dc
from core.query.definition_choice import document_terms, with_document_held
from core.query.document_names import names_found, well_formed
from core.query.firewall import DataScope, visible
from core.query.held import held_in

SHOWS = table(
    "theatre.shows",
    [
        column("show_id", "string", "identifier"),
        column("sold", "bigint", "measure"),
        column("seats", "bigint", "measure"),
        column("kept_back", "bigint", "measure"),
    ],
    key_columns=["show_id"],
)
KNOWN = snapshot([SHOWS])
ROWS = {"theatre.shows": [("a", 30, 40, 2), ("b", 10, 40, 2)]}

# Of each language: the word, how it is computed, the clause that gives it another name and that
# name, one that only tells the two apart, and a question that says the name.
SAID = {
    "en": (
        "Seat fill",
        "Seat fill is the seats sold over the seats of the hall.",
        "The box office calls it the house rate.",
        "house rate",
        "It is not to be mixed up with the house rate, which is of those who came.",
        "What was the average house rate?",
    ),
    "ko": (
        "객석 점유율",
        "객석 점유율은 판 좌석을 전체 좌석으로 나눈 값이다.",
        "로비에서는 흔히 찬율이라고 부른다.",
        "찬율",
        "찬율과는 다르다. 찬율은 들어온 사람으로 센다.",
        "평균 찬율은 얼마야?",
    ),
    "ja": (
        "客席充足率",
        "客席充足率は、売れた席を全席で割った値である。",
        "劇場の人は入り率と呼んでいる。",
        "入り率",
        "入り率とは別のもので、そちらは来場者で数える。",
        "平均の入り率はいくらですか?",
    ),
}
LANGUAGES = pytest.mark.parametrize("language", SAID)


def definition(word: str, *quotes: str, of: str = "guide", **extra: Any) -> DocumentDefinition:
    return DocumentDefinition(
        word=word,
        meaning="\n".join(quotes),
        kind="metric",
        document_id=of,
        document_name=f"{of}.pdf",
        quotes=list(quotes),
        citations=[f"document:{of}#analysis-1/segment-0"],
        **extra,
    )


def name(said: str, quote: str, of: str = "the_same") -> dict[str, str]:
    return {"name": said, "quote": quote, "of": of}


def fill(*names: Any, **extra: Any) -> dict[str, Any]:
    written = {"kind": "figure", "figure": "shows.sold / shows.seats"} | extra
    return written | ({"also_called": list(names)} if names else {})


class Writes:
    """A model that writes one record after another."""

    def __init__(self, *records: dict[str, Any]):
        self.records = list(records)

    def converse(self, **request: Any) -> dict[str, Any]:
        wrote = answered(request, self.records.pop(0))
        call = {"toolUseId": "t", "name": dc.TOOL, "input": wrote}
        return {
            "output": {"message": {"role": "assistant", "content": [{"toolUse": call}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
            "stopReason": "tool_use",
        }


def read(d: DocumentDefinition, *records: dict[str, Any]) -> ReadCalculation:
    model = Writes(*records)
    found = dc.read(model, "m", KNOWN, d, [d], "the catalog")
    assert not model.records
    return found


def given(
    question: str,
    *each: DocumentDefinition,
    view: KnowledgeSnapshot = KNOWN,
    reads: str = "",
) -> KnowledgeSnapshot:
    """What a question is written with: for a person of all of the data, or for one kept to some
    of it who may read the documents of `reads`."""
    view, found = held_in_view(
        view, each, whole=not reads, reads=lambda document: document in reads.split()
    )
    view = view.model_copy()
    view._document_definitions = found
    terms = document_terms(view, question)
    told = apply_changes(view, [TermAdd(term=t) for t in terms]) if terms else view.model_copy()
    told._document_definitions = found
    return with_document_held(told, question)


# ---- what a reading writes ---------------------------------------------------------------


@LANGUAGES
def test_a_name_two_readings_find_is_kept_with_the_calculation(language):
    word, how, gives, other, apart, _ = SAID[language]
    d = definition(word, f"{how} {gives}")
    named = fill(name(other, gives))
    found = read(d, named, named)
    assert found.held is not None and found.also_called == {other: 2}
    # As it is written first, and by how many readings: a name one alone found is told so.
    assert read(d, named, fill()).also_called == {other: 1}
    assert read(d, fill(), fill()).also_called == {}
    # The words may name it to tell the two apart: by one reading that says so it is no name.
    other_thing = fill(name(other, apart, "another"))
    d = definition(word, f"{how} {apart}")
    assert read(d, other_thing, other_thing).also_called == {other: 0}
    assert read(d, fill(name(other, apart)), other_thing).also_called == {other: 0}


def test_names_are_kept_of_a_definition_that_is_not_held():
    word, how, gives, other, *_ = SAID["en"]
    d = definition(word, f"{how} {gives}")
    asks = {"missing": [{"name": "a hall", "why": "other", "asks": "Of which hall?"}]}
    open_ = read(d, fill(name(other, gives), **asks))
    assert (open_.held, open_.why, open_.also_called) == (None, "open", {other: 1})
    # A number the words do not write: told once in each reading, and lost by both.
    wrong = fill(name(other, gives), figure="shows.sold / shows.seats * 7")
    lost = read(d, wrong, wrong, wrong, wrong)
    assert lost.held is None and lost.also_called == {other: 2}
    # One told of it that writes no name the second time has found it all the same, once.
    mended = read(d, wrong, fill(), fill())
    assert mended.held is not None and mended.also_called == {other: 1}


@pytest.mark.parametrize(
    ("said", "why"),
    [
        (name("house rate", "The box office calls it the house rate."), ""),
        # In another case, and without the mark the clause ends in.
        (name("House Rate", "the box office calls it the house rate"), ""),
        (name("house rate", "Elsewhere it is called the house rate."), "no words of it"),
        (name("day rate", "The box office calls it the house rate."), "not in the clause"),
        (name("house rate", "house rate"), "no clause that says so"),
        (name("Seat fill", "Seat fill is the seats sold over the seats"), "its own word"),
        (name("SF", "Seat fill (SF) is the seats sold"), "a form of its word"),
        (name("t", "The box office calls it the house rate."), "one letter"),
        (name("40", "on a hall of 40 it is told by hand"), "a number"),
        (name("The box office calls it the house rate. It is told by hand on the night of the"
              " show itself", "The box office calls it the house rate. It is told by hand on the"
              " night of the show itself, on"), "a sentence"),
    ],
)  # fmt: skip
def test_a_name_is_one_the_words_write_in_the_clause_that_gives_it(said, why):
    words = (
        "Seat fill (SF) is the seats sold over the seats of the hall. The box office calls it "
        "the house rate. It is told by hand on the night of the show itself, on a hall of 40 it "
        "is told by hand."
    )
    word = "Seat fill (SF)" if why == "a form of its word" else "Seat fill"
    found = names_found(word, words, [well_formed([said])] * 2)
    assert found == ({} if why else {said["name"]: 2})


def test_a_name_that_is_not_written_as_one_fails_nothing_beside_it():
    word, how, gives, other, *_ = SAID["en"]
    d = definition(word, f"{how} {gives}")
    right = name(other, gives)
    broken = [{"name": other}, "house rate", right | {"why": "x"}, right | {"of": "perhaps"}]
    for each in (broken, [*broken, right], json.dumps([right]), "house rate", None, 3):
        found = read(d, *[fill(also_called=each)] * 2)
        assert found.held is not None
        kept = each == json.dumps([right]) or (isinstance(each, list) and right in each)
        assert found.also_called == ({other: 2} if kept else {})
    # Twice in one reading, it is found once.
    assert names_found(word, f"{how} {gives}", [well_formed([right, right])]) == {other: 1}


def test_a_name_may_stand_beside_the_sentence_that_is_quoted():
    """The analysis quotes what computes it; its paragraph goes on."""
    word, how, gives, other, *_ = SAID["en"]
    d, named = definition(word, how), fill(name(other, gives))
    assert read(d, named, named).also_called == {}
    d._passage = f"{how} {gives}"
    assert read(d, named, named).also_called == {other: 2}


def test_the_reader_is_asked_for_the_names_last():
    """What it computes is written before it: a name is no part of that."""
    asked = dc.tool_spec()["toolSpec"]["inputSchema"]["json"]
    assert list(asked["properties"])[-1] == "also_called"
    assert set(asked["$defs"]["OtherName"]["properties"]) == {"name", "quote", "of"}


# ---- which of them are kept ------------------------------------------------------------------


def stated(d: DocumentDefinition, by: dict[str, int] | None = None) -> tuple:
    return d, None if by is None else ReadCalculation(why="open", also_called=by)


def test_a_name_is_one_where_two_readings_of_what_a_document_says_find_it():
    """The analysis's own reading of the statement is one of them."""
    d = definition("Seat fill", "Seat fill is the seats sold over the seats of the hall.")
    said = d.model_copy(update={"also_called": ["House rate"]})
    for of, by, names in (
        (said, None, []),
        (said, {}, []),
        (said, {"house rate": 1}, ["House rate"]),
        (said, {"house rate": 0}, []),
        (d, {"house rate": 1}, []),
        (d, {"house rate": 2}, ["house rate"]),
        (d, {"house rate": 2, "the fill": 1, "takings": 0}, ["house rate"]),
        (said, {"the fill": 2}, ["the fill"]),
    ):
        [found] = with_names_read([stated(of, by)])
        assert found.also_called == names, (of.also_called, by)
        # What was kept of the names once is what is kept of them again.
        assert with_names_read([(found, None if by is None else ReadCalculation(also_called=by))])


def test_a_name_is_of_the_word_in_whichever_of_its_statements_it_stands():
    """A word its document says in several statements is one, and what was read of them is kept
    with the first. Another document's word of the same letters is its own."""
    first = definition("Seat fill", "Seat fill is the seats sold over the seats of the hall.")
    later = definition("Seat  Fill", "Seat fill is told by the week.", also_called=["house rate"])
    memo = definition("Seat fill", "Seat fill is what we are paid by.", of="memo")
    found = with_names_read([stated(first, {"house rate": 1}), stated(later), stated(memo)])
    assert [d.also_called for d in found] == [["house rate"], ["house rate"], []]
    # What one of two readings of each statement found, each reading of it missed too.
    plain = later.model_copy(update={"also_called": []})
    for of_first, of_later in ((1, 1), (2, 0), (0, 2)):
        by = [stated(d, {"house rate": n}) for d, n in ((first, of_first), (plain, of_later))]
        assert [d.also_called for d in with_names_read(by)] == [[], []]


# ---- what a question is given by them ----------------------------------------------------------


@LANGUAGES
def test_a_question_that_says_the_other_name_is_given_the_definition(language):
    """And its writer the name, beside the word: it was given nothing and asked what is meant."""
    word, how, gives, other, _, question = SAID[language]
    d = definition(word, f"{how} {gives}", read_as_words=True)
    named = fill(name(other, gives))
    d.calculation = read(d, named, named)
    assert not given(question, d).terms
    [d] = with_names_read([(d, d.calculation)])
    known = given(question, d)
    [term] = known.terms
    assert (term.term, term.synonyms) == (word, [other])
    [held] = held_in(known).values()
    assert run(known, dc.alone(held), ROWS) == [(0.5,)]
    # By its own word it is what it was, the name beside it.
    [term] = given(question.replace(other, word), d).terms
    assert (term.term, term.synonyms, term.held is None) == (word, [other], False)
    assert not given("How many shows were there?", d).terms


HOUSE = "What was the average house rate?"


def seat_fill(**extra: Any) -> DocumentDefinition:
    d = definition("Seat fill", SAID["en"][1], read_as_words=True, also_called=["house rate"])
    return d.model_copy(update=extra)


def test_a_name_that_something_else_goes_by_is_not_the_definition_s():
    """What a question that says it means is what goes by that name; so it was before."""
    metric = MetricKnowledge(
        id="house", name="house", label="House rate", table="theatre.shows", aggregation="sum",
        target_column="sold", time_column=None,
    )  # fmt: skip
    unusable = metric.model_copy(update={"status": "invalid"})
    rate = TermKnowledge(
        term="Hall price", synonyms=["house rate"], meaning="What a hall costs.", source="user",
        added_by="a person", added_at=datetime(2026, 12, 28, tzinfo=UTC),
    )  # fmt: skip
    label = SHOWS.columns[3].model_copy(update={"label": "House rate"})
    labelled = SHOWS.model_copy(update={"columns": [*SHOWS.columns[:3], label]})
    synonym = SHOWS.columns[3].model_copy(update={"synonyms": ["House rate"]})
    likened = SHOWS.model_copy(update={"columns": [*SHOWS.columns[:3], synonym]})
    other = definition("House rate", "The house rate is of those who came.", read_as_words=True)
    called = definition(
        "Hall price",
        "A hall price is what a hall costs.",
        read_as_words=True,
        also_called=["house rate"],
    )
    for view, others, terms in (
        (KNOWN, [], ["Seat fill"]),
        (KNOWN, [other], ["House rate"]),
        # Two words that go by one name: which is meant the question does not say.
        (KNOWN, [called], []),
        (KNOWN.model_copy(update={"metrics": [metric]}), [], []),
        # One that no question can be computed by is not meant.
        (KNOWN.model_copy(update={"metrics": [unusable]}), [], ["Seat fill"]),
        (KNOWN.model_copy(update={"terms": [rate]}), [], ["Hall price"]),
        (KNOWN.model_copy(update={"tables": [labelled]}), [], []),
        # What the analysis likens a column to is no one's word for it.
        (KNOWN.model_copy(update={"tables": [likened]}), [], ["Seat fill"]),
    ):
        found = [t.term for t in given(HOUSE, seat_fill(), *others, view=view).terms]
        assert found == terms, (others, terms)
        # By its own word it is found all the same.
        said = given("What was the average seat fill?", seat_fill(), *others, view=view)
        [term] = [t for t in said.terms if t.term == "Seat fill"]
        assert term.synonyms == (["house rate"] if terms == ["Seat fill"] else [])


def test_what_has_no_other_name_is_given_as_it_was():
    d = seat_fill(also_called=[])
    view, [same] = held_in_view(KNOWN, [d], whole=True, reads=lambda _: True)
    assert view is KNOWN and same._names == []
    [term] = given("What was the average seat fill?", d).terms
    assert term.synonyms == []
    # Nor does what one question is read with change what is kept for the next.
    kept = seat_fill()
    _, [found] = with_names(KNOWN, [kept])
    assert (found._names, kept._names) == (["house rate"], [])


def test_a_name_is_given_to_who_may_read_its_document_and_what_it_names():
    """A person kept to some of the data: of a document they may read, and none that writes what is
    kept from them."""
    whole = snapshot([SHOWS, table("theatre.staff", [column("wage", "double", "measure")])])
    column_kept = frozenset({"theatre.shows.kept_back"})
    scoped = visible(whole, DataScope(denied_columns=column_kept, documents=frozenset({"x"})))
    d = seat_fill(
        read_as_words=False, named=[("theatre.shows", "sold"), ("theatre.shows", "seats")]
    )
    secret = d.model_copy(update={"also_called": ["kept_back", "house rate"]})
    for view, reads, of, names in (
        (scoped, "guide", d, ["house rate"]),
        (scoped, "memo", d, None),
        (scoped, "guide", secret, ["house rate"]),
        (whole, "", secret, ["house rate"]),
    ):
        found = given(HOUSE, of, view=view, reads=reads).terms
        assert [t.synonyms for t in found] == ([] if names is None else [names]), (reads, of)
    # A name that writes a column kept from them, and is no column's name itself.
    wordy = d.model_copy(update={"also_called": ["fill with kept_back"]})
    said = "What was the average fill with kept_back?"
    assert [t.synonyms for t in given(said, wordy, view=whole).terms] == [["fill with kept_back"]]
    assert not given(said, wordy, view=scoped, reads="guide").terms


@LANGUAGES
def test_a_term_adopted_from_a_definition_goes_by_its_names_too(language):
    """And by those the person gave it; not by one that something else goes by since."""
    word, how, gives, other, _, question = SAID[language]
    d = definition(word, f"{how} {gives}", read_as_words=True)
    named = fill(name(other, gives))
    d.calculation = read(d, named, named)
    [d] = with_names_read([(d, d.calculation)])
    adopted = TermKnowledge(
        term=word, synonyms=["the fill"], meaning=d.meaning, source="document:guide",
        added_by="a person", added_at=datetime(2026, 12, 28, tzinfo=UTC),
        document_definition=d.model_dump(mode="json"),
    )  # fmt: skip
    view = KNOWN.model_copy(update={"terms": [adopted]})
    for said in (question, "What was the average for the fill?"):
        known = given(said, view=view)
        [term] = known.terms
        assert (term.synonyms, term.held is None) == (["the fill", other], False)
        [held] = held_in(known).values()
        assert run(known, dc.alone(held), ROWS) == [(0.5,)]
    assert given("How many shows were there?", view=view).terms[0].held is None
    # The knowledge itself keeps the term as the person has it.
    assert view.terms == [adopted]
    since = definition(other, "A rate of those who came.", of="memo", read_as_words=True)
    known = given(question, since, view=view)
    assert {t.term: t.synonyms for t in known.terms} == {word: ["the fill"], other: []}
    assert not held_in(known)


def test_every_term_a_definition_is_given_as_goes_by_its_names():
    """A list of figures, one read as rows of the catalog, and one that is a column's codes."""
    rows = {"mapped": True, "table": "theatre.shows", "aggregation": "count"}
    code = {"table": "theatre.shows", "column": "show_id", "value": "a", "label": "a"}
    for of in (
        {"members": [{"word": "Takings", "definition": "Takings"}]},
        {"structure": rows},
        {"structure": {"mapped": True, "code_labels": [code]}},
    ):
        d = seat_fill(read_as_words=False, usable=True, **of)
        for question in (HOUSE, "What was the average seat fill?"):
            [term] = given(question, d).terms
            assert (term.term, term.synonyms) == ("Seat fill", ["house rate"]), of


def test_a_word_of_two_documents_goes_by_the_names_of_both():
    """Where they define one thing. Each gives it another name, and a question may say either."""
    word, how, gives, other, *_ = SAID["en"]
    named = fill(name(other, gives))
    guide = definition(word, f"{how} {gives}", read_as_words=True, also_called=[other])
    guide.calculation = read(guide, named, named)
    also = "The board has it as the hall load."
    memo = definition(
        word, f"{how} {also}", of="memo", read_as_words=True, also_called=["hall load"]
    )
    memo.calculation = read(memo, fill(name("hall load", also)), fill(name("hall load", also)))
    for said in (word, other, "hall load"):
        known = given(f"What was the average {said}?", guide, memo)
        [term] = known.terms
        assert term.synonyms == [other, "hall load"], said
        [held] = held_in(known).values()
        assert run(known, dc.alone(held), ROWS) == [(0.5,)]


def test_the_names_are_shown_as_what_the_document_says():
    """A person kept to part of the data is shown of an adopted term what its document says itself,
    and its names are that."""
    adopted = TermKnowledge(
        term="Seat fill", meaning="What was sold.", source="document:guide", added_by="a person",
        added_at=datetime(2026, 12, 28, tzinfo=UTC),
        document_definition=seat_fill().model_dump(mode="json"),
    )  # fmt: skip
    [shown] = as_shown(KNOWN.model_copy(update={"terms": [adopted]})).terms
    assert shown.document_definition["also_called"] == ["house rate"]
