"""The relations a document's question is between, read on the rows where its calculations are
read (application/documents/calculation_readings._Relations): by the document's own measuring
query, once for all that ask between them, and asked as before where they are not read.
Synthetic tables and documents; the model is a fake."""

import sys
from pathlib import Path

import pytest

from application.documents.calculation_readings import (
    MEASURE_SCAN_BYTES,
    REGISTER_RESERVE_S,
    CalculationReader,
    _Relations,
)
from application.documents.document_store import InMemoryDocumentFiles, InMemoryDocumentRepository
from application.knowledge.expansion_store import InMemoryExpansionRepository
from core.analysis.athena import QueryFailed
from core.knowledge.document_definitions import DocumentDefinition

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
sys.path.insert(0, str(Path(__file__).parent))
from test_asked_relations import BY_COPY, BY_FLOOR, Model, asking, far, nearly, rows, which
from test_calculation_readings import published
from test_same_rows import asked as warehouse
from test_same_rows import measured


def charge(word="Loan charge", document="guide"):
    says = f"The {word.lower()} of a loan is its days times the daily rate of its branch."
    return DocumentDefinition(
        document_id=document,
        document_name="Guide.pdf",
        word=word,
        meaning=says,
        kind="metric",
        citations=[],
        quotes=[says],
    )


class Library:
    """A project of the library's tables, its documents and what they ask of the warehouse."""

    def __init__(self, held, remaining_s=lambda: 900.0):
        self.known, self.held = measured(far(), held), held
        self.sent: list[tuple[str, int]] = []
        self.documents = InMemoryDocumentRepository()
        self.files = InMemoryDocumentFiles()
        self.fails: Exception | None = None
        self.model: Model | None = None
        self.remaining_s = remaining_s

    def measure(self, source_id, sql, cap):
        self.sent.append((source_id, cap))
        if self.fails is not None:
            raise self.fails
        return warehouse(self.known, self.held)(cap)(sql)

    def read(self, *definitions, records=None, asks=True, measure=True):
        """The definitions of one document as they are read, by a model that asks each time."""
        document = definitions[0].document_id
        if self.documents.get("p", document) is None:
            self.documents.put_new(published(document))
        wrote = asking(which(BY_COPY, BY_FLOOR)) if asks else asking()
        self.model = Model(*[wrote] * 20)
        reader = CalculationReader(
            self.files,
            self.documents,
            "synthetic",
            lambda: self.model,
            self.remaining_s,
            self.measure if measure else None,
        )
        found = reader(self.known, list(definitions), records or InMemoryExpansionRepository())
        return [d.calculation for d in found]


def test_the_rows_are_read_once_for_all_that_ask_between_the_same_relations():
    library = Library(rows())
    found = library.read(charge(), charge("Late charge"), charge("Short charge"))
    assert [c.held is not None for c in found] == [True] * 3
    assert library.sent == [("s", MEASURE_SCAN_BYTES)]
    facts = [c.settled[0].fact for c in found]
    assert facts[0].paths == [BY_COPY, BY_FLOOR] and facts == [facts[0]] * 3
    # Read again, they are as they were kept: neither the model nor the warehouse is asked.
    assert library.read(charge(), charge("Late charge"))[1] == found[1]
    assert (library.model.calls, len(library.sent)) == (0, 1)


def test_a_question_of_another_document_is_answered_by_what_was_read(monkeypatch):
    library = Library(rows())
    d = charge()
    [d.calculation] = library.read(d)
    monkeypatch.setattr("application.documents.calculation_readings.pending", lambda *_, **__: [d])
    [found] = library.read(charge("Desk charge", "leaflet"))
    assert found.settled[0].fact == d.calculation.settled[0].fact and len(library.sent) == 1


@pytest.mark.parametrize("kind", ["one row", "one side", "no key", "many", "few"])
def test_one_row_that_parts_them_is_asked_about_and_not_read_again(kind):
    library = Library(nearly(kind))
    for _ in range(2):
        [found] = library.read(charge())
        assert (found.held, found.why, found.lacks[0].why) == (None, "open", "which_join")
        assert len(library.sent) == 1
    assert library.model.calls == 0


@pytest.mark.parametrize("failure", [QueryFailed("stopped"), LookupError("no source")])
def test_what_no_one_answered_is_asked_about_until_it_is(failure):
    library = Library(rows())
    library.fails = failure
    [found] = library.read(charge())
    assert (found.held, found.why, found.settled) == (None, "open", [])
    # Another day the warehouse answers.
    library.fails = None
    [found] = library.read(charge())
    assert found.held is not None and len(library.sent) == 2


def test_nothing_is_read_past_the_time_kept_for_the_registration():
    library, unread = Library(rows()), []
    joins = {join.id: join for join in library.known.joins}
    chains = [tuple(joins[i] for i in way) for way in (BY_COPY, BY_FLOOR)]

    def relations(left_s):
        return _Relations(library.known, library.measure, lambda: left_s, [])

    assert relations(REGISTER_RESERVE_S)(unread, chains) is None
    assert (unread, library.sent) == (["lib.loans"], [])
    # With a second more there is time, and what was read then is no longer one unread.
    unread.clear()
    assert relations(REGISTER_RESERVE_S + 1.0)(unread, chains) is not None
    assert (unread, len(library.sent)) == ([], 1)


def test_nothing_is_read_where_no_question_is_asked_or_no_one_may_read():
    library = Library(rows())
    [found] = library.read(charge(), asks=False)
    assert found.held is not None and found.settled == [] and library.sent == []
    [found] = library.read(charge("Late charge"), measure=False)
    assert (found.held, found.why, library.sent) == (None, "open", [])
