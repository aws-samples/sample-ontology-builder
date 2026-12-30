"""What a question is given of its documents' statements: the statements found with all they
are computed with, whichever document says it, and the rules of everything of each; then the
rest of each document about its tables that fits whole, and of those nothing places."""

import json
from datetime import UTC, datetime

import pytest

from core.documents import given_rules as module
from core.documents.evidence import GivenRule, of_question, of_tables, prepared
from core.documents.given_rules import (
    EVERYTHING_DEFINED,
    About,
    come_to,
    computed_with,
    documents_defining,
    found_sheets,
    given_rules,
    placed_elsewhere,
    plain,
    said_by,
    tables_read,
    words_said,
)
from core.documents.kept_evidence import Said, Sheet
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    ConceptBinding,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from core.query.document_repeats import Repeats
from core.query.document_uncounted import Counted, Uncounted
from core.query.document_units import KeptUnit, Unit
from core.query.kept_units import GivenUnit
from core.query.repeated_rows import Upheld
from core.query.spec import Condition, OneRow
from core.query.uncounted_rows import LeftOut

NOW = datetime(2026, 12, 24, tzinfo=UTC)


def snapshot(**held) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id=f"dw.{name}",
                source_id="dw",
                database="dw",
                name=name,
                columns=[ColumnKnowledge(name="state", type="varchar", role="dimension")],
            )
            for name in ("loans", "scans", "staff")
        ],
        joins=[],
        code_domains=[],
        metrics=held.pop("metrics", []),
        concepts=held.pop("concepts", []),
        **held,
    )


def term(word: str, source: str, **held) -> TermKnowledge:
    return TermKnowledge(
        term=word, meaning=word, source=source, added_by="document", added_at=NOW, **held
    )


def said(text: str, kind: str = "rule", *, word: str = "", about=(), segment=0, start=0) -> Said:
    return Said(kind, text, word, tuple(about), text, segment, "", start)


def sheet(document: str, *statements: Said, links=(), names=None) -> Sheet:
    return Sheet(document, f"{document}.md", tuple(statements), names or {}, tuple(links))


def words(given: list[dict[str, str]]) -> list[str]:
    return [g["says"] for g in given]


def met(*places: int) -> tuple[tuple[int, float], ...]:
    """What the question comes to in a document, the first of it the nearest."""
    return tuple((place, n / 12) for n, place in enumerate(places))


RETURNS = sheet(
    "returns",
    said("A loan is returned on its first accepted scan."),
    said("On-time percentage is timely returns over completed loans.", "metric", word="On-time"),
    said("A missing due day stays in the denominator."),
    said("The bulletin replaces version 2.", "fact"),
)


def test_a_short_document_about_the_tables_is_given_whole_in_its_order():
    given = given_rules(snapshot(), ["dw.loans"], [About(RETURNS, met(2))])
    assert words(given) == [s.text for s in RETURNS.said]
    assert given[0] == {
        "document": "returns.md",
        "kind": "rule",
        "says": "A loan is returned on its first accepted scan.",
    }
    assert given[1]["about"] == "On-time" and given[3]["kind"] == "fact"


def test_a_statement_carries_its_other_languages_beside_what_the_writer_reads():
    told = said("Own accounts are never counted.")._replace(texts="ko:자사 계정")
    [given] = given_rules(snapshot(), ["dw.loans"], [About(sheet("d", told))])
    assert prepared(given) == "ko:자사 계정"
    assert "자사" not in json.dumps(given, ensure_ascii=False)
    assert prepared({"says": "A rule given by hand."}) == ""


def test_a_statement_known_to_be_of_other_tables_alone_is_left_out():
    links = [("e1", "table", "dw.staff"), ("e2", "column", "dw.loans.state"), ("e3", "table", "x")]
    names = {"e1": ("Staff", "Crew"), "e2": ("Loan state",)}
    mixed = sheet(
        "handbook",
        said("Staff work in shifts.", about=["e1"]),
        said("A lost loan is written off.", about=["e2"]),
        said("Staff who lend are counted once.", about=["e1", "e2"]),
        said("A thing no table is known of.", about=["e3", "e4"]),
        links=links,
        names=names,
    )
    given = given_rules(snapshot(), ["dw.loans"], [About(mixed)])
    assert words(given) == [s.text for s in mixed.said[1:]]
    assert [g.get("about") for g in given] == ["Loan state", "Staff / Loan state", None]
    assert words(given_rules(snapshot(), ["dw.staff"], [About(mixed)])) == [
        mixed.said[0].text,
        mixed.said[2].text,
        mixed.said[3].text,
    ]


@pytest.mark.parametrize(
    ("kind", "item"), [("metric", "m"), ("term", "Overdue"), ("concept", "Loan")]
)
def test_a_metric_a_term_and_a_concept_are_of_the_tables_they_read(kind, item):
    known = snapshot(
        metrics=[
            MetricKnowledge(
                id="m",
                name="m",
                label="m",
                table="dw.loans",
                aggregation="count",
                target_column=None,
                time_column=None,
                status="valid",
            )
        ],
        terms=[term("Overdue", "person", refers=[TermRef(table="dw.loans"), TermRef()])],
        concepts=[
            Concept(
                name="Loan",
                label="Loan",
                identifiers=[],
                bindings=[ConceptBinding(table="dw.loans", columns=["state"])],
            )
        ],
    )
    one = sheet("d", said("Kept a year.", about=["e"]), links=[("e", kind, item)])
    assert words(given_rules(known, ["dw.loans"], [About(one)])) == ["Kept a year."]
    assert given_rules(known, ["dw.staff"], [About(one)]) == []
    assert placed_elsewhere(known, one)
    unknown = sheet("d", said("Kept a year.", about=["e"]), links=[("e", kind, "gone")])
    assert not placed_elsewhere(known, unknown)


def long(count: int, *, words_of=lambda i: "", kind_of=lambda i: "rule", gap: int = 400) -> Sheet:
    """A document of statements of a hundred characters: past what a question is given at
    MOST_CHARACTERS / 100 of them."""
    return sheet(
        "book",
        *(
            said(f"{i:03d} ".ljust(100, "x"), kind_of(i), word=words_of(i), start=i * gap)
            for i in range(count)
        ),
    )


def test_of_a_long_document_the_statements_found_and_the_rules_beside_them_come_first(monkeypatch):
    book = long(200, words_of=lambda i: "word" if i == 21 else "")

    def given() -> list[int]:
        found = given_rules(snapshot(), ["dw.loans"], [About(book, met(20, 60))])
        return [int(w[:3]) for w in words(found)]

    # Up to BESIDE away on either side; a definition of another word is not beside it.
    beside = [17, 18, 19, 20, 22, 23, *range(57, 64)]
    monkeypatch.setattr(module, "MOST_CHARACTERS", 1_300)
    assert given() == beside
    # Then the document as it goes on, as much as fits.
    monkeypatch.setattr(module, "MOST_CHARACTERS", 2_099)
    assert given() == [*range(7), *beside]


def test_the_nearest_rules_are_given_first_where_not_all_fit(monkeypatch):
    monkeypatch.setattr(module, "MOST_CHARACTERS", 400)
    given = given_rules(snapshot(), ["dw.loans"], [About(long(100), met(60, 20))])
    assert [int(w[:3]) for w in words(given)] == [19, 20, 21, 60]
    # Nothing found in it: none of it is given.
    assert given_rules(snapshot(), ["dw.loans"], [About(long(100))]) == []


def test_a_fact_is_given_with_its_whole_document_or_where_the_question_comes_to_it(monkeypatch):
    """What a survey holds is loaded nowhere: a fact, and the answer to who asks for it
    (2026-12-25)."""
    monkeypatch.setattr(module, "MOST_CHARACTERS", 1_000)
    book = long(200, kind_of=lambda i: "fact" if i in (3, 20) else "rule")
    given = words(given_rules(snapshot(), ["dw.loans"], [About(book, met(20))]))
    assert [int(w[:3]) for w in given] == [0, 1, 2, 17, 18, 19, 20, 21, 22, 23]
    # Not where nothing of it is come to, and its document does not fit.
    assert given_rules(snapshot(), ["dw.loans"], [About(book)]) == []


def test_rules_on_another_page_are_not_beside(monkeypatch):
    monkeypatch.setattr(module, "MOST_CHARACTERS", 12_000)
    pages = sheet(
        "book",
        *(said("a".ljust(6_100, "x"), segment=i, start=0) for i in range(2)),
        said("b", segment=1, start=module.BESIDE),
        said("c", segment=1, start=module.BESIDE + 1),
    )
    assert [w[0] for w in words(given_rules(snapshot(), ["dw.loans"], [About(pages, met(1))]))] == [
        "a",
        "b",
    ]


def handbook(pad: int = 0) -> Sheet:
    """A handbook of two figures: a rule of everything on its first page, one of each figure
    pages from it, and a word one of them is built on."""
    filler = "x" * pad
    return Sheet(
        "book",
        "book.md",
        (
            said("Days are counted in UTC.", segment=0),
            said("A completed loan has been scanned.", "definition", word="Completed loan"),
            said(f"Timely returns over completed loans. {filler}", "metric", word="On-time rate"),
            said(f"Fines charged. {filler}", "metric", word="Fine total", segment=4),
            said("A second scan moves nothing.", segment=6),
            said("A waived fine is not charged.", segment=7),
            said("The manual is kept by the desk.", segment=8),
            said("Ask the desk for the key.", segment=9),
        ),
        {},
        (),
        bears=((2, 4), (3, 5), (1, 4)),
        every=(0,),
        read=frozenset({0, 4, 5, 6}),
    )


def test_what_a_figure_is_computed_with_is_what_bears_on_it_and_what_its_words_name():
    # The rate's rule, the word it is built on; a rule of both is had once.
    def with_(*places: int) -> list[int]:
        found = computed_with(snapshot(), [handbook()], [(0, i) for i in places])
        assert {n for n, _ in found} <= {0}
        return [i for _, i in found]

    assert with_(2) == [2, 4, 1]
    assert with_(3) == [3, 5]
    assert with_(3, 2) == [3, 2, 5, 4, 1]
    assert with_() == []


def test_what_one_is_computed_with_is_followed_in_turn_and_bounded(monkeypatch):
    chain = sheet(
        "d",
        *(
            said(f"Built on step {i + 1}." if i < 5 else "The end.", "metric", word=f"Step {i}")
            for i in range(6)
        ),
    )
    assert computed_with(snapshot(), [chain], [(0, 0)]) == [(0, i) for i in range(6)]
    monkeypatch.setattr(module, "MOST_WITH_ONE", 3)
    assert computed_with(snapshot(), [chain], [(0, 0)]) == [(0, 0), (0, 1), (0, 2)]


def note() -> Sheet:
    """A finance note the handbook leaves a part of its cost to: the word again, what an
    expense is, and the rules that bear on them."""
    return Sheet(
        "note",
        "note.md",
        (
            said("Amounts are in pounds."),
            said("This says which money is in net cost.", "definition", word="net cost"),
            said("Expenses are surveyors' fees.", "definition", word="Expenses"),
            said("Salvage counts at 85 per cent."),
            said("The accountant has biscuits.", "fact"),
        ),
        {},
        (),
        bears=((1, 3),),
        every=(0,),
        read=frozenset({0, 3}),
    )


def manual(pad: int = 0) -> Sheet:
    """A handbook saying what net cost is, its expenses left to the note, and much else."""
    return Sheet(
        "manual",
        "manual.md",
        (
            said("Training files are never counted."),
            said("Net cost is what was paid plus expenses.", "metric", word="Net cost"),
            said("Speed is days to settle.", "metric", word="Speed"),
            *(said(f"Page {i}. {'x' * pad}", segment=i) for i in range(3, 9)),
        ),
        {},
        (),
        every=(0,),
        read=frozenset({0, *range(3, 9)}),
    )


def test_a_part_another_document_states_is_given_with_the_figure_it_is_of(monkeypatch):
    # The word again and the expenses, in the note alone; its rules follow.
    found = computed_with(snapshot(), [manual(), note()], [(0, 1)])
    assert found == [(0, 1), (1, 1), (1, 2), (1, 3)]
    # The handbook alone would fill the room: the note's part comes before its pages.
    monkeypatch.setattr(module, "MOST_CHARACTERS", 300)
    about = [About(manual(pad=60), met(1, 2)), About(note())]
    given = given_rules(snapshot(), ["dw.loans"], about)
    assert [(g["document"], g["says"]) for g in given] == [
        ("manual.md", "Training files are never counted."),
        ("manual.md", "Net cost is what was paid plus expenses."),
        ("manual.md", "Speed is days to settle."),
        ("note.md", "Amounts are in pounds."),
        ("note.md", "This says which money is in net cost."),
        ("note.md", "Expenses are surveyors' fees."),
        ("note.md", "Salvage counts at 85 per cent."),
        ("note.md", "The accountant has biscuits."),
    ]
    # So is one nothing ties to a table, found by the word alone.
    loose = given_rules(snapshot(), ["dw.loans"], [About(manual(pad=60), met(1, 2))], [note()])
    assert loose == given


def test_the_first_thing_found_of_each_document_comes_before_the_second_of_any(monkeypatch):
    def pages(name: str) -> Sheet:
        said_of = (said(f"{name} {i} {'x' * 40}", "metric", word=f"{name}{i}") for i in range(3))
        return sheet(name, *said_of)

    monkeypatch.setattr(module, "MOST_CHARACTERS", 140)
    given = given_rules(
        snapshot(), ["dw.loans"], [About(pages("a"), met(0, 1, 2)), About(pages("b"), met(2, 1, 0))]
    )
    assert [g["says"][:3] for g in given] == ["a 0", "a 1", "b 2"]


def test_the_rules_of_all_a_document_defines_come_after_those_of_the_question_s_own(monkeypatch):
    """A style guide's rules of wording, each of everything it defines, left no room for the
    note that says what the rate is made of (2026-12-25)."""
    guide = sheet(
        "guide",
        said("A rate is a share of a hundred.", "definition", word="rate"),
        *(said(f"House rule {i} {'x' * 60}") for i in range(8)),
    )._replace(every=tuple(range(1, 9)))
    money = sheet(
        "money",
        said("The realised rate is net revenue per thousand.", "metric", word="realised rate"),
        said("Net revenue is what was invoiced less credits.", "definition", word="Net revenue"),
        said("Credits are whole pounds."),
        said("The accountant has biscuits."),
    )._replace(bears=((1, 2),), read=frozenset({2, 3}))
    monkeypatch.setattr(module, "MOST_CHARACTERS", 240)
    # The guide is come to first and has two rules' room; what the rate is made of is had.
    given = given_rules(snapshot(), ["dw.loans"], [About(guide, met(0)), About(money, met(0))])
    assert words(given) == [guide.said[0].text, guide.said[1].text, *words_of_(money, 0, 1, 2)]
    # One rule of everything is as near as one of its own; of the two, its own comes first.
    few = guide._replace(every=(1,))
    monkeypatch.setattr(module, "MOST_CHARACTERS", 230)
    given = given_rules(snapshot(), ["dw.loans"], [About(few, met(0)), About(money, met(0))])
    assert words(given) == [few.said[0].text, few.said[1].text, *words_of_(money, 0, 1, 2)]


def test_a_rule_of_several_things_leads_from_one_to_the_others(monkeypatch):
    book = sheet(
        "d",
        said("The fee charged.", "metric", word="Fee"),
        said("The fine charged.", "metric", word="Fine"),
        said("Fines are written off after a year."),
        said("Fees and fines are never summed."),
        said("Vans are washed.", "definition", word="Van"),
    )._replace(bears=((0, 3), (1, 3), (1, 2)), read=frozenset({2, 3}))
    order = [i for _, i in _nearest(book, 0)]
    assert order == [0, 3, 1, 2]
    # What names a word as part of a longer one it says names that one alone.
    rates = sheet(
        "d",
        said("Paid by the realised rate.", "metric", word="Fee"),
        said("A share.", "definition", word="Rate"),
        said("Net per thousand.", "definition", word="Realised rate"),
        said("Half the rate, then the realised rate.", "metric", word="Fine"),
    )
    assert [i for _, i in _nearest(rates, 0)] == [0, 2]
    assert [i for _, i in _nearest(rates, 3)] == [3, 1, 2]


def test_what_says_the_words_of_a_name_apart_leads_to_it_after_what_says_it():
    """ "A hundred less the scores of the reviews that count" is of the score of a review."""
    book = sheet(
        "d",
        said("The mean of the scores of the reviews.", "metric", word="Quality"),
        said("A hundred less the penalties.", "metric", word="Review score"),
        said("A count of reviews.", "metric", word="Load"),
        *(said(f"Page {i}.", "definition", word=f"Thing {i}") for i in range(9)),
        said("Rounded to one place."),
    )._replace(bears=((0, 12),))
    assert [i for _, i in _nearest(book, 0)] == [0, 12, 1]
    # A word most of what is said has tells no name from another, and one alone is no name's.
    common = book._replace(
        said=(*book.said[:3], *(s._replace(text="The score of it.") for s in book.said[3:]))
    )
    assert [i for _, i in _nearest(common, 0)] == [0, 12]
    assert 2 not in [i for _, i in _nearest(book, 0)]


def test_a_name_met_only_in_part_or_in_words_said_everywhere_leads_nowhere():
    """The words of a name are met where a statement says no more than them, and tell a thing
    from the others where a quarter of the statements say them or fewer."""

    def of(count: int, text: str = "The mean of the scores of the reviews.") -> list[int]:
        book = sheet(
            "d",
            said(text, "metric", word="Quality"),
            said("A score of a review.", "metric", word="Review score"),
            *(said(f"Page{i}", "definition", word=f"Thing{i}") for i in range(count - 2)),
        )
        return [i for _, i in _nearest(book, 0)]

    assert of(8) == [0, 1] and of(7) == [0]
    assert of(8, "Reviews, scores.") == [0, 1] and of(8, "The scores.") == [0]


def test_a_statement_s_own_name_and_the_last_word_it_says_are_read_as_any_other_words():
    # "Rate" is but a part of the name the statement is of: no part of what it is made of.
    rates = sheet(
        "d",
        said("The realised rate is net of credits", "metric", word="Realised rate"),
        said("A share.", "definition", word="Rate"),
        said("Money given back.", "definition", word="Credits"),
    )
    rates = rates._replace(said=(rates.said[0]._replace(quote="See table 2."), *rates.said[1:]))
    assert [i for _, i in _nearest(rates, 0)] == [0, 2]


def test_a_fact_defines_nothing_it_is_about_and_what_it_says_is_said_there():
    # "Realised rate" is no word of the document's here: the fact says "rate", which is.
    rates = sheet(
        "d",
        said("The realised rate was 40% in May.", "fact", word="Realised rate"),
        said("A share.", "definition", word="Rate"),
    )
    assert [i for _, i in _nearest(rates, 0)] == [0, 1]


@pytest.mark.parametrize("everything", [True, False])
def test_the_more_a_rule_ties_together_the_further_each_of_it_is(everything):
    """The things of one rule, and the rules of all a document defines: up to four of them are
    nearer than what a statement says the words of apart, more are further."""

    def order(count: int) -> list[int]:
        text = "The mean of the scores of the reviews."
        tied = range(2, 2 + count)
        book = sheet(
            "d",
            said(text, "metric", word="Quality") if everything else said(text),
            said("Told by readers.", "metric", word="Review score"),
            *(said(f"T{i}", word="" if everything else f"Thing{i}") for i in tied),
            *(said(f"P{i}", "definition", word=f"Page{i}") for i in range(12)),
        )
        of = {"every": tuple(tied)} if everything else {"bears": tuple((i, 0) for i in tied)}
        return [i for _, i in _nearest(book._replace(**of), 0)]

    assert order(4) == [0, 2, 3, 4, 5, 1]
    assert order(5) == [0, 1, 2, 3, 4, 5, 6]


def test_a_rule_leads_to_what_it_bears_on_and_to_no_rule_of_everything():
    """One of two things leads from one to the other, naming neither; the rules of all a
    document defines are of what defines something, not of a rule beside them."""
    book = sheet(
        "d",
        said("The fee charged.", "metric", word="Fee"),
        said("What is owed.", "metric", word="Fine"),
        said("They are never summed."),
        said("Counted in pounds."),
    )._replace(bears=((0, 2), (1, 2)), read=frozenset({2, 3}))
    assert [i for _, i in _nearest(book, 0)] == [0, 2, 1]
    every = book._replace(bears=(), every=(3,))
    assert [i for _, i in _nearest(every, 2)] == [2]
    assert [i for _, i in _nearest(every, 0)] == [0, 3]


def test_the_nearest_is_first_however_what_is_found_is_given():
    library = module._Library(snapshot(), [sheet("d", said("a"), said("b"), said("c"))])
    found = library.nearest({(0, 0): 2.0, (0, 1): 1.0, (0, 2): 0.0})
    assert [i for _, i in found] == [2, 1, 0]


def test_the_question_goes_no_further_than_the_farthest_nor_through_more_than_the_most(monkeypatch):
    chain = sheet(
        "d", *(said(f"Built on step {i + 1}.", "metric", word=f"Step {i}") for i in range(9))
    )
    assert _nearest(chain, 0) == [(0, i) for i in range(5)]
    monkeypatch.setattr(module, "FARTHEST", 9.0)
    assert _nearest(chain, 0) == [(0, i) for i in range(9)]
    monkeypatch.setattr(module, "MOST_NEAREST", 4)
    assert _nearest(chain, 0) == [(0, i) for i in range(4)]


def _nearest(one: Sheet, *places: int) -> list[tuple[int, int]]:
    library = module._Library(snapshot(), [one])
    return list(library.nearest({(0, i): 0.0 for i in places}))


def words_of_(one: Sheet, *places: int) -> list[str]:
    return [one.said[i].text for i in places]


def test_of_a_long_document_a_figure_is_given_with_its_rules_wherever_they_stand(monkeypatch):
    book = handbook(pad=600)
    monkeypatch.setattr(module, "MOST_CHARACTERS", 900)
    given = given_rules(snapshot(), ["dw.loans"], [About(book, met(2))])
    # In the document's order: the rule of everything, the word it is built on, the figure
    # and its rule; the other figure's are left out, and one whose bearing was not read too,
    # which stands beside nothing found.
    assert [(g["says"].split(".")[0], g.get("bears_on")) for g in given] == [
        ("Days are counted in UTC", EVERYTHING_DEFINED),
        ("A completed loan has been scanned", None),
        ("Timely returns over completed loans", None),
        ("A second scan moves nothing", "On-time rate; Completed loan"),
    ]


def test_a_rule_says_all_it_bears_on_given_or_not(monkeypatch):
    """A rule whose figure is left out for want of room is still that figure's: with nothing
    said of it, its writer reads one that "may be of any"."""
    whole = given_rules(snapshot(), ["dw.loans"], [About(handbook(), met(2))])
    assert [g.get("bears_on") for g in whole] == [
        EVERYTHING_DEFINED,
        None,
        None,
        None,
        "On-time rate; Completed loan",
        "Fine total",
        None,
        None,
    ]
    monkeypatch.setattr(module, "MOST_CHARACTERS", 700)
    [scan] = [
        g
        for g in given_rules(snapshot(), ["dw.loans"], [About(handbook(pad=600), met(1))])
        if g["says"] == "A second scan moves nothing."
    ]
    assert scan["bears_on"] == "On-time rate; Completed loan"


def test_what_is_most_to_the_point_is_given_first_where_not_all_fit(monkeypatch):
    book = handbook(pad=100)
    monkeypatch.setattr(module, "MOST_CHARACTERS", 160)
    fines = given_rules(snapshot(), ["dw.loans"], [About(book, met(3, 2))])
    # The fines and their rule, then what is of everything; no room is left for the rate.
    assert [g["says"].split(".")[0] for g in fines] == [
        "Fines charged",
        "A waived fine is not charged",
    ]


def test_a_rule_known_to_bear_on_nothing_found_is_not_given_for_standing_beside_it(monkeypatch):
    def beside(read: frozenset[int]) -> list[str]:
        pages = sheet(
            "d",
            said("The figure.", "metric", word="Figure"),
            said("A rule beside.", start=10),
            said("z" * 500, segment=3),
        )._replace(read=read)
        monkeypatch.setattr(module, "MOST_CHARACTERS", 100)
        return words(given_rules(snapshot(), ["dw.loans"], [About(pages, met(0))]))

    assert beside(frozenset()) == ["The figure.", "A rule beside."]
    assert beside(frozenset({1})) == ["The figure."]


def test_what_the_question_is_of_is_given_before_the_rest_of_any_document(monkeypatch):
    """A short page of exceptions is not crowded out by the handbook before it: all of it is
    about the question's tables."""
    page = sheet(
        "page",
        said("An exception.", start=0, about=["e"]),
        said("Another.", start=9_000, about=["e"]),
        links=[("e", "table", "dw.loans")],
    )
    monkeypatch.setattr(module, "MOST_CHARACTERS", 320)
    given = given_rules(snapshot(), ["dw.loans"], [About(handbook(pad=100), met(2)), About(page)])
    said_of = {
        d: [g["says"].split(".")[0] for g in given if g["document"] == d]
        for d in ("book.md", "page.md")
    }
    assert said_of["page.md"] == ["An exception", "Another"]
    assert said_of["book.md"] == [
        "Days are counted in UTC",
        "A completed loan has been scanned",
        "Timely returns over completed loans",
        "A second scan moves nothing",
    ]


def test_a_statement_of_other_tables_leads_to_nothing_of_its_document(monkeypatch):
    """The question's words come near to a figure of the staff: neither it nor the rule of it
    comes before what the document says of the loans."""
    book = sheet(
        "book",
        said("A lost loan is written off.", about=["e1"]),
        said("Hours worked.", "metric", word="Hours", about=["e2"]),
        said("Breaks are not hours."),
        links=[("e1", "table", "dw.loans"), ("e2", "table", "dw.staff")],
    )._replace(bears=((1, 2),), read=frozenset({2}))
    monkeypatch.setattr(module, "MOST_CHARACTERS", 30)
    given = given_rules(snapshot(), ["dw.loans"], [About(book, met(1))])
    assert words(given) == ["A lost loan is written off."]


def leave(count: int = 6) -> Sheet:
    """Rules of staff leave, one of them naming a branch as the loans do."""
    return sheet(
        "leave",
        said("Each branch keeps its own calendar.", about=["e"]),
        *(said(f"Leave rule {i}.") for i in range(count)),
        links=[("e", "table", "dw.loans")],
    )


def test_a_document_of_other_matters_takes_no_room_the_ones_of_the_question_need(monkeypatch):
    book = handbook()
    rest = sum(len(s.text) for s in book.said)
    monkeypatch.setattr(module, "MOST_CHARACTERS", rest + 40)
    # Shorter than what the handbook has left, and about the tables by one statement of seven:
    # the handbook, half of it to the point, is given whole before it.
    given = given_rules(snapshot(), ["dw.loans"], [About(leave()), About(book, met(2))])
    assert [g["says"] for g in given if g["document"] == "book.md"] == [s.text for s in book.said]
    assert [g["says"] for g in given if g["document"] == "leave.md"] == [
        "Each branch keeps its own calendar."
    ]
    # Of nothing known to be of the question, the whole or nothing.
    apart = [sheet("leave", *leave().said)]
    given = given_rules(snapshot(), ["dw.loans"], [About(book, met(2))], apart)
    assert {g["document"] for g in given} == {"book.md"}


def test_what_fits_of_a_document_is_its_rules_before_what_bears_on_nothing_and_its_facts(
    monkeypatch,
):
    pages = sheet(
        "d",
        said("The desk is on the left.", "fact"),
        said("Vans are washed on Mondays."),
        said("The figure is a count.", "metric", word="Figure"),
        said("A return is a scan.", "definition", word="Return", segment=3),
        said("A second scan moves nothing.", segment=4),
        said("Ask the desk.", segment=5),
    )._replace(read=frozenset({1, 4}), bears=((3, 4),))

    def given(most: int) -> list[int]:
        monkeypatch.setattr(module, "MOST_CHARACTERS", most)
        found = given_rules(snapshot(), ["dw.loans"], [About(pages, met(2))])
        return [i for i, s in enumerate(pages.said) if s.text in words(found)]

    sizes = [len(s.text) for s in pages.said]
    order = [2, 3, 4, 5, 1, 0]
    for n in range(1, len(order) + 1):
        assert given(sum(sizes[i] for i in order[:n])) == sorted(order[:n])
    # As the document goes on: what comes after one that does not fit waits for it.
    assert given(sizes[2] + sizes[3] - 1) == [2]


def test_what_nothing_places_is_given_last_each_only_whole(monkeypatch):
    notes = [sheet("a", said("One."), said("And more of it.")), sheet("b", said("Two.", "fact"))]

    def given() -> list[str]:
        return words(given_rules(snapshot(), ["dw.loans"], [About(RETURNS)], notes))[4:]

    assert given() == ["One.", "And more of it.", "Two."]
    room = sum(len(s.text) for s in RETURNS.said)
    monkeypatch.setattr(module, "MOST_CHARACTERS", room + 23)
    assert given() == ["One.", "And more of it.", "Two."]
    # The shortest alone where both do not fit; none where it does not.
    monkeypatch.setattr(module, "MOST_CHARACTERS", room + 22)
    assert given() == ["Two."]
    monkeypatch.setattr(module, "MOST_CHARACTERS", room + 3)
    assert given() == []


def definition(word: str, document: str, **held) -> DocumentDefinition:
    return DocumentDefinition(word=word, meaning=word, document_id=document, **held)


def test_a_definition_reads_the_tables_of_its_structure_its_columns_and_its_calculation():
    assert tables_read(definition("w", "d")) == set()
    assert tables_read(definition("w", "d", named=[("a", "x"), ("b", "y")])) == {"a", "b"}
    structure = {
        "table": "a",
        "conditions": [{"table": "b"}],
        "comparisons": [{"table": "c"}],
        "related_rows": [{"table": "d"}],
        "code_labels": [{"table": "e"}],
        "reads": [{"rows": "f", "table": "g"}],
    }
    assert tables_read(definition("w", "d", structure=structure)) == set("abcdefg")
    held = ReadCalculation(held={"table": "h"})
    assert tables_read(definition("w", "d", calculation=held)) == {"h"}


def test_documents_are_found_by_what_the_question_says_then_by_what_its_tables_are():
    known = snapshot(
        terms=[
            term("On-time", "document:said"),
            term("Kept", "person"),
            term("Taken in", "document:adopted", document_definition={"word": "Taken in"}),
        ]
    )
    known._document_definitions = [
        definition("Loan day", "tables", named=[("dw.loans", "state")]),
        definition("Shift", "other", named=[("dw.staff", "state")]),
        definition("On-time", "said", named=[("dw.loans", "state")]),
    ]
    assert documents_defining(known, ["dw.loans"]) == ["said", "tables"]
    assert documents_defining(known, []) == ["said"]
    assert placed_elsewhere(known, sheet("other")) and not placed_elsewhere(known, sheet("else"))


def test_the_statements_of_a_word_the_question_says_are_found_in_its_own_document():
    known = snapshot(terms=[term("On-Time  rate", "document:returns"), term("Fee", "document:x")])
    one = sheet(
        "returns",
        said("a", "metric", word="on-time rate"),
        said("b"),
        said("c", "metric", word="Fee"),
        said("d", "definition", word="On-time rate"),
    )
    assert words_said(known, one) == (0, 3)


FINANCE = sheet(
    "finance",
    said("Net revenue per thousand words.", "metric", word="Realised rate"),
    said("What was invoiced less credits.", "definition", word="Net revenue"),
    said("Margins are not reported."),
)
STYLE = sheet(
    "style",
    said("A share of a hundred.", "definition", word="Rate"),
    said("The share of jobs delivered in time.", "metric", word="Punctuality"),
    said("A job handed over.", "definition", word="Delivery"),
)


def test_a_question_comes_to_what_it_says_then_to_what_it_is_near_to_and_what_its_tables_are():
    known = snapshot(terms=[term("Delivery", "document:style"), term("Fee", "document:style")])
    sheets = {"finance": FINANCE, "style": STYLE}
    links = {"style": found_sheets_of("style", STYLE.said[2].text, STYLE.said[1].text, "gone")}

    def come(*asked: str, linked=None) -> dict[str, dict[int, float]]:
        return come_to(snapshot(), asked, sheets, linked or {})

    # The longest word said, no word of the other document that is but a part of it.
    said_ = come("What was the realised rate per client?")
    assert said_["finance"][0] == 0 and 0 not in said_.get("style", {})
    # What its words come near to is a step further, and one more beside a word it says.
    near = come("How much of what was invoiced is left less the credits?")
    assert near["finance"] == {1: 1.0}
    assert come("Realised rate, and what was invoiced less credits?")["finance"][1] == 2.0
    # A rule of no word is come to by its own.
    assert come("Which margins are reported?")["finance"] == {2: 1.0}
    # The question it follows, a step further; the nearer of the two where both come to it.
    after = come("And in March?", "What was the realised rate?")
    assert after["finance"][0] == 1
    assert come("The realised rate in March?", "And the realised rate?")["finance"][0] == 0
    # What the question is read with as the document's is a step, what is of its tables two.
    assert come_to(known, ["?"], sheets, links) == {"style": {2: 1, 1: 2}}
    assert come("?") == {}


def test_what_a_question_comes_near_to_is_further_the_less_near_and_the_longer_ago():
    def come(*asked: str) -> dict[int, float]:
        return come_to(snapshot(), asked, {"finance": FINANCE}, {})["finance"]

    # The nearest of two things a step away, the other a twelfth of a step more.
    near = come("How much is invoiced per thousand words, less credits?")
    assert near == {1: 1.0, 0: pytest.approx(1 + 1 / 12)}
    assert come("?", "How much of what was invoiced is left less the credits?") == {1: 2.0}


def test_a_word_is_said_but_where_it_is_part_of_a_longer_one_said_there():
    names = ("Rate", "Rate of return", "Realised rate", "Fee", "Net rate")
    book = sheet(
        "d", *(said(n, "definition", word=n) for n in names), said("b", "fact", word="Desk")
    )

    def of(text: str) -> list[str]:
        return [book.said[i].term for _, i in said_by(snapshot(), {"d": book}, text)]

    assert of("the rate") == ["Rate"]
    # Its beginning, its end; beside one, not in it, a shorter word is said.
    assert of("the rate of return") == ["Rate of return"]
    assert of("the realised rate, and the fee") == ["Realised rate", "Fee"]
    assert of("the fee, and the realised rate") == ["Realised rate", "Fee"]
    # Two that share a word are both said. A fact defines nothing it is about.
    assert of("the net rate of return by desk") == ["Rate of return", "Net rate"]


def found_sheets_of(document: str, *texts: str) -> Sheet:
    return sheet(document, *(said(text) for text in texts))


def test_a_document_that_is_not_opened_says_what_was_found_of_it():
    from core.documents.evidence import DocumentEvidence

    def found(document: str, text: str, about: str = "") -> DocumentEvidence:
        return DocumentEvidence(
            document_id=document,
            document=f"{document}.md",
            kind="rule",
            text=text,
            quote=text,
            segment=3,
            about=about,
        )

    sheets = found_sheets([found("b", "1", "loan"), found("a", "2"), found("b", "3")])
    assert [s.document_id for s in sheets] == ["b", "a"]
    assert given_rules(snapshot(), [], [About(s) for s in sheets]) == [
        {"document": "b.md", "kind": "rule", "about": "loan", "says": "1"},
        {"document": "b.md", "kind": "rule", "says": "3"},
        {"document": "a.md", "kind": "rule", "says": "2"},
    ]


def test_what_an_owner_declined_is_given_no_more_nor_a_rule_of_it_alone():
    """A definition rejected, or kept apart from the figure it names, was still a statement
    every writer read (2026-12-24)."""
    book = sheet(
        "book",
        said("A key account is a vendor whose flag is Y.", "definition", word="Key account"),
        said("A key account in dispute is left out."),
        said("A closed vendor is left out."),
        said("A vendor is a registered seller.", "definition", word="Vendor"),
        said("Sums are rounded once."),
    )._replace(bears=((0, 1), (0, 2), (3, 2)), every=(4,), read=frozenset({1, 2, 4}))

    def given(*declined: tuple[str, str]) -> list[tuple[int, str | None]]:
        found = given_rules(snapshot(), ["dw.loans"], [About(book, met(0))], declined=declined)
        at = {s.text: i for i, s in enumerate(book.said)}
        return [(at[g["says"]], g.get("bears_on")) for g in found]

    everything = [
        (0, None),
        (1, "Key account"),
        (2, "Key account; Vendor"),
        (3, None),
        (4, EVERYTHING_DEFINED),
    ]
    assert given() == given(("other", "key account")) == everything
    # By its word, or by its own words (a rule of no word is registered by them alone).
    left = [(2, "Vendor"), (3, None), (4, EVERYTHING_DEFINED)]
    assert given(("book", "key account")) == left
    assert given(("book", "a key account is a vendor whose flag is y.")) == left
    assert given(("book", "a key account in dispute is left out.")) == [
        (0, None),
        (2, "Key account; Vendor"),
        (3, None),
        (4, EVERYTHING_DEFINED),
    ]


def test_documents_defining_one_word_each_say_so_of_the_other():
    """A question of the word is asked which is meant: given both with nothing said, the
    writer took one (2026-12-24)."""
    first = sheet(
        "handbook",
        said("Active: a login in 30 days.", "definition", word="Active customer"),
        said("Active customers are shown by branch.", word="Active customer"),
        said("A branch is a registered office.", "definition", word="Branch"),
    )
    second = sheet(
        "notice",
        said("Active: an order in 90 days.", "definition", word="active  customer"),
        said("A branch is a registered office.", "definition", word="Branch"),
    )
    found = given_rules(snapshot(), ["dw.loans"], [About(first), About(second)])
    assert [g.get("also_defined_in") for g in found] == [
        "notice.md",
        None,
        None,
        "handbook.md",
        None,
    ]
    assert list(found[0]) == ["document", "kind", "about", "also_defined_in", "says"]
    # Left out by its owner, or not given, a document defines nothing again.
    kept = given_rules(
        snapshot(), ["dw.loans"], [About(first), About(second)], (), [("notice", "active customer")]
    )
    assert not any("also_defined_in" in g for g in kept)


def test_a_statement_known_to_be_of_the_tables_asked_alone_is_for_the_code_to_carry_out():
    """The sales were shown in dollars by the rule of a travel expense policy (2026-12-24)."""
    book = sheet(
        "book",
        said("Fines are the sums charged.", "metric", word="Fines", about=["e"]),
        said("Fines are shown in US dollars."),
        said("Staff are paid in yen.", about=["s"]),
        said("Months are counted from today."),
        said("On-time is a rate.", "metric", word="On-time"),
        links=[("e", "table", "dw.loans"), ("s", "table", "dw.staff")],
    )._replace(bears=((0, 1),), every=(3,))
    travel = sheet("travel", said("Amounts are in US dollars."), said("A hotel is one night."))

    def tied(known: KnowledgeSnapshot, tables: list[str]) -> list[str]:
        found = given_rules(known, tables, [About(book)], [travel])
        return [g["says"].split(".")[0] for g in found if of_tables(g)]

    assert tied(snapshot(), ["dw.loans"]) == [
        "Fines are the sums charged",
        "Fines are shown in US dollars",
        "Months are counted from today",
    ]
    # A word whose definition reads one of them is of them, whatever its entity is linked to.
    known = snapshot()
    known._document_definitions = [
        DocumentDefinition(
            word="on-time", meaning="m", kind="metric", document_id="book", document_name="b",
            named=[("dw.scans", "state")],
        )
    ]  # fmt: skip
    assert tied(known, ["dw.scans"]) == ["Months are counted from today", "On-time is a rate"]
    assert tied(snapshot(), ["dw.scans"]) == []
    # What is said of no document's place (a rule given by hand) is as it was.
    assert of_tables({"says": "x"}) and of_tables(GivenRule(says="x"))


def test_a_rule_of_what_is_asked_is_of_the_question_though_no_table_of_it_is_known():
    """A word held as words alone reads no table: a rule of the yield a question asked, that
    cuttings marked spoilt do not count, was taken for another matter's (2026-12-27)."""
    book = sheet(
        "book",
        said("The yield of a plot is the mean of its cuttings.", "metric", word="Yield"),
        said("Cuttings marked spoilt do not count."),
        said("Staff are paid on Fridays."),
        said("A branch is a registered office.", "definition", word="Branch"),
    )._replace(bears=((0, 1), (3, 2)), read=(1, 2))

    def told(*about: int) -> dict[str, tuple[bool, bool, bool]]:
        found = given_rules(snapshot(), ["dw.loans"], [About(book, met(*about))])
        return {
            g["says"].split()[0]: (of_tables(g), g.asked, of_question(g))
            for g in found
            if isinstance(g, GivenRule)
        }

    asked, unknown = (False, True, True), (False, False, False)
    assert told(0) == {"The": asked, "Cuttings": asked, "Staff": unknown, "A": unknown}
    assert set(told().values()) == {unknown}
    # Of one that is of its tables, the question need not come to it.
    known = snapshot()
    known._document_definitions = [
        DocumentDefinition(
            word="Yield", meaning="m", kind="metric", document_id="book", document_name="b",
            named=[("dw.loans", "state")],
        )
    ]  # fmt: skip
    found = given_rules(known, ["dw.loans"], [About(book)])
    assert [(of_tables(g), of_question(g)) for g in found] == [(True, True)] * 2 + [
        (False, False)
    ] * 2
    # One given by hand is the question's.
    assert of_question({"says": "x"}) and of_question(GivenRule(says="x"))


def test_a_rule_of_which_groups_are_shown_is_marked_for_the_code_alone():
    book = sheet(
        "book",
        said("A loan is one item lent once.", "definition", word="Loan", about=["e"]),
        said("A branch of no loan is listed all the same.", about=["e"]),
        said("Loans of staff do not count.", about=["e"]),
        links=[("e", "table", "dw.loans")],
    )._replace(bears=((0, 1), (0, 2)), read=frozenset({1, 2}), groups=frozenset({1}))
    found = given_rules(snapshot(), ["dw.loans"], [About(book)])
    assert [(g.groups, of_question(g)) for g in found if isinstance(g, GivenRule)] == [
        (False, True),
        (True, True),
        (False, True),
    ]
    # Never among what the writer reads, whose bytes are as they were.
    assert not any("groups" in g for g in found)
    assert GivenRule(says="x").groups is False


def test_all_that_is_written_to_give_the_statements_is_bounded_too(monkeypatch):
    """Six hundred short definitions were written in 68,000 characters (2026-12-24)."""
    words_ = sheet("glossary", *(said(f"W{i}.", "definition", word=f"word {i}") for i in range(90)))
    monkeypatch.setattr(module, "MOST_WRITTEN", 3_000)
    found = given_rules(snapshot(), ["dw.loans"], [About(words_, met(5, 7))])
    assert len(json.dumps(found, ensure_ascii=False)) <= 3_000 + 2 * len(found)
    assert {"W5.", "W7."} <= set(words(found)) and len(found) > 20


def once(table: str = "dw.loans", *statements: str) -> Repeats:
    row = OneRow(table=table, each=["state"])
    return Repeats(statements=[*(statements or ["s1"])], quote="is one loan", row=row)


@pytest.mark.parametrize(
    "rule",
    [
        "Two slips of one number are one loan.",
        "번호가 같은 전표 두 장은 한 번의 대출이다.",
        "同じ番号の伝票が二枚あれば一回の貸出とみなす。",
    ],
)
def test_a_rule_code_holds_is_given_first_with_what_code_reads_of_it(monkeypatch, rule: str):
    """Its writer is told of it whatever else there is no room for, for the code counts by it."""
    book = sheet(
        "book",
        said("On-time percentage is timely returns over loans.", "metric", word="On-time"),
        said(rule, segment=1),
        said("And of the later one nothing is counted.", segment=2),
        said("Vans are washed on Mondays.", segment=3),
    )
    held = book._replace(repeats=(((1, 2), once()),))

    def given(one: Sheet, *of: str) -> list[dict[str, str]]:
        return given_rules(snapshot(), [*(of or ["dw.loans"])], [About(one, met(0))])

    found = given(held)
    assert words(found) == [s.text for s in book.said]
    upheld = Upheld(document_id="book", document="book.md", repeats=once())
    assert [g.repeats for g in found] == [[], [upheld], [upheld], []]
    # Never among what the writer reads by itself, whose bytes are as they were.
    assert found == given(book) and all(g.repeats == [] for g in given(book))
    # Of two such rules, each statement those it says.
    two = book._replace(repeats=(((1,), once()), ((3,), once("dw.loans", "s3"))))
    assert [[x.repeats.statements for x in g.repeats] for g in given(two)] == [
        [], [["s1"]], [], [["s3"]],
    ]  # fmt: skip
    # Of a question of other tables, only what else it says.
    assert [g.repeats for g in given(held, "dw.staff")] == [[]] * 4
    # What the question comes to is asked for by it, the rule itself no less.
    assert [g.asked for g in found] == [True, False, False, False]
    asked = given_rules(snapshot(), ["dw.loans"], [About(held, met(1))])
    assert [g.asked for g in asked] == [False, True, False, False]
    # Where not all of it fits, it comes before the rest; one an owner declined is not given.
    room = sum(len(s.text) for s in book.said[1:3])
    monkeypatch.setattr(module, "MOST_CHARACTERS", room)
    assert [g.repeats for g in given(held)] == [[upheld], [upheld]]
    monkeypatch.setattr(module, "MOST_CHARACTERS", room - 1)
    assert words(given(held)) == [rule]
    out = given_rules(
        snapshot(), ["dw.loans"], [About(held)], declined=frozenset({("book", plain(rule))})
    )
    assert rule not in words(out)


def test_a_rule_of_the_question_s_tables_is_given_whatever_its_words_are_linked_to():
    """Its document names a slip of the staff; the rows it is of are the loans'."""
    book = sheet(
        "book",
        said("Two slips of one number are one.", about=["e"]),
        said("Hours of staff.", about=["e"]),
        links=[("e", "table", "dw.staff")],
    )
    given = given_rules(snapshot(), ["dw.loans"], [About(book)])
    assert words(given) == []
    given = given_rules(snapshot(), ["dw.loans"], [About(book._replace(repeats=(((0,), once()),)))])
    assert words(given) == ["Two slips of one number are one."] and given[0].repeats


def none_of_ours(*tables: str) -> Uncounted:
    return Uncounted(
        statement="s1",
        quote="is in none of our figures",
        out=Condition(table="dw.loans", column="state", op="=", value="X"),
        by=["Loans", "Late loans"],
        tables=[Counted(table=t) for t in (tables or ("dw.loans",))],
    )


@pytest.mark.parametrize(
    "rule",
    [
        "A cancelled loan is in none of our figures.",
        "취소한 대출은 어느 집계에도 넣지 않는다.",
        "取り消した貸出はどの集計にも含めない。",
    ],
)
def test_a_rule_of_rows_in_no_figure_goes_with_what_code_leaves_out_by_it(rule: str):
    book = sheet(
        "book",
        said("On-time percentage is timely returns over loans.", "metric", word="On-time"),
        said(rule, segment=1),
        said("Vans are washed on Mondays.", segment=2),
    )
    held = book._replace(uncounted=((1, none_of_ours("dw.loans", "dw.fines")),))
    left = LeftOut(
        document_id="book", document="book.md", rule=none_of_ours("dw.loans", "dw.fines")
    )

    def given(one: Sheet, *of: str) -> list[dict[str, str]]:
        return given_rules(snapshot(), [*(of or ["dw.loans"])], [About(one, met(0))])

    found = given(held)
    assert [g.uncounted for g in found] == [[], [left], []]
    # What the writer reads of them is as it was, and code reads the rule wherever it leaves
    # rows out of a table the question reads.
    assert found == given(book) and all(g.uncounted == [] for g in given(book))
    assert [g.uncounted for g in given(held, "dw.fines")] == [[], [left], []]
    assert [g.uncounted for g in given(held, "dw.staff")] == [[]] * 3
    # Beside one of rows written twice, each code holds is said by its own statement.
    both = held._replace(repeats=(((1,), once()),))
    assert [(len(g.repeats), len(g.uncounted)) for g in given(both)] == [(0, 0), (1, 1), (0, 0)]
    # Two of them, each with its own statement.
    two = held._replace(uncounted=(*held.uncounted, (2, none_of_ours())))
    assert [[x.rule for x in g.uncounted] for g in given(two)] == [
        [],
        [none_of_ours("dw.loans", "dw.fines")],
        [none_of_ours()],
    ]


def test_a_rule_of_rows_in_no_figure_is_given_whatever_its_words_are_linked_to():
    book = sheet(
        "book",
        said("A cancelled loan is in none of our figures.", about=["e"]),
        links=[("e", "table", "dw.staff")],
    )
    assert words(given_rules(snapshot(), ["dw.loans"], [About(book)])) == []
    held = About(book._replace(uncounted=((0, none_of_ours()),)))
    [told] = given_rules(snapshot(), ["dw.loans"], [held])
    assert told["says"] == "A cancelled loan is in none of our figures." and told.uncounted
    assert (
        given_rules(
            snapshot(),
            ["dw.loans"],
            [held],
            declined=frozenset({("book", plain("A cancelled loan is in none of our figures."))}),
        )
        == []
    )


def in_cents(kept: int = 1, given: int = 2) -> tuple[tuple[int, int], KeptUnit]:
    """A fine of the loans' file, by the places of what says in which unit it is kept and of what
    says in which it is given."""

    def said_at(place: int, name: str) -> Unit:
        return Unit(
            statement=f"s{place}", quote=name, names=dict.fromkeys(("en", "ko", "ja"), name)
        )

    one = KeptUnit(
        table="dw.loans",
        columns=["fine"],
        kept=said_at(kept, "cents"),
        given=said_at(given, "dollars"),
        by=100,
    )
    return (kept, given), one


@pytest.mark.parametrize(
    "says",
    [
        ("The loans file is written in cents.", "Our reports are in dollars."),
        ("대출 파일은 센트로 적는다.", "보고서는 달러로 쓴다."),
        ("貸出ファイルはセントで記録する。", "報告書はドルで書く。"),
    ],
)
def test_a_unit_goes_with_the_rule_that_says_it_where_both_it_and_the_other_are_given(
    monkeypatch, says: tuple[str, str]
):
    book = sheet(
        "book",
        said("On-time percentage is timely returns over loans.", "metric", word="On-time"),
        said(says[0], "fact", segment=1),
        said(says[1], segment=2),
        said("Vans are washed on Mondays.", segment=3),
    )
    held = book._replace(units=(in_cents(),))
    unit = GivenUnit(document_id="book", document="book.md", unit=in_cents()[1])

    def given(one: Sheet, *of: str, **more) -> list[dict[str, str]]:
        about = [About(one, met(0))]
        return given_rules(snapshot(), [*(of or ["dw.loans"])], about, **more)

    found = given(held)
    assert [g.units for g in found] == [[], [unit], [], []]
    # What the writer reads of them here is as it was: which columns those are is said for it
    # where it is shown them (query/kept_units.shown_rules).
    assert found == given(book) and all(g.units == [] for g in given(book))
    assert [g.units for g in given(held, "dw.staff")] == [[]] * 4
    # One statement that says both.
    both = book._replace(units=(in_cents(1, 1),))
    assert [len(g.units) for g in given(both)] == [0, 1, 0, 0]
    # They come before the rest; with room for the first alone, or the other declined, nothing is
    # turned by half of what the document says.
    room = sum(len(s) for s in says)
    monkeypatch.setattr(module, "MOST_CHARACTERS", room)
    assert [(g["says"], len(g.units)) for g in given(held)] == [(says[0], 1), (says[1], 0)]
    monkeypatch.setattr(module, "MOST_CHARACTERS", room - 1)
    assert [(g["says"], len(g.units)) for g in given(held)] == [(says[0], 0)]
    monkeypatch.undo()
    declined = given(held, declined=frozenset({("book", plain(says[1]))}))
    assert says[1] not in words(declined) and not any(g.units for g in declined)


def test_what_says_a_unit_is_given_whatever_its_words_are_linked_to():
    """Its document names the staff; the columns it is of are the loans'."""
    book = sheet(
        "book",
        said("The file is written in cents.", "fact", about=["e"]),
        said("Reports are in dollars.", about=["e"]),
        links=[("e", "table", "dw.staff")],
    )
    assert words(given_rules(snapshot(), ["dw.loans"], [About(book)])) == []
    held = About(book._replace(units=(in_cents(0, 1),)))
    told = given_rules(snapshot(), ["dw.loans"], [held])
    assert [len(g.units) for g in told] == [1, 0]
