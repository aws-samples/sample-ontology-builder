"""What a question is given of its documents' statements: each document about its tables
whole where that is short enough, the statements found and the rules beside them of a longer
one, and those nothing places only where they all fit."""

from datetime import UTC, datetime

import pytest

from core.documents import given_rules as module
from core.documents.given_rules import (
    About,
    documents_defining,
    found_sheets,
    given_rules,
    placed_elsewhere,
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


RETURNS = sheet(
    "returns",
    said("A loan is returned on its first accepted scan."),
    said("On-time percentage is timely returns over completed loans.", "metric", word="On-time"),
    said("A missing due day stays in the denominator."),
    said("The bulletin replaces version 2.", "fact"),
)


def test_a_short_document_about_the_tables_is_given_whole_in_its_order():
    given = given_rules(snapshot(), ["dw.loans"], [About(RETURNS, (2,))])
    assert words(given) == [s.text for s in RETURNS.said]
    assert given[0] == {
        "document": "returns.md",
        "kind": "rule",
        "says": "A loan is returned on its first accepted scan.",
    }
    assert given[1]["about"] == "On-time" and given[3]["kind"] == "fact"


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
    """A document past what a question is given: statements of a hundred characters."""
    return sheet(
        "book",
        *(
            said(f"{i:03d} ".ljust(100, "x"), kind_of(i), word=words_of(i), start=i * gap)
            for i in range(count)
        ),
    )


def test_of_a_long_document_the_statements_found_and_the_rules_beside_them_are_given():
    book = long(100, words_of=lambda i: "word" if i == 21 else "")
    given = given_rules(snapshot(), ["dw.loans"], [About(book, (20, 60))])
    # Up to BESIDE away on either side; a definition of another word is not beside it.
    beside = [17, 18, 19, 20, 22, 23, *range(57, 64)]
    assert [int(w[:3]) for w in words(given)] == beside


def test_the_nearest_rules_are_given_first_where_not_all_fit(monkeypatch):
    monkeypatch.setattr(module, "MOST_CHARACTERS", 400)
    given = given_rules(snapshot(), ["dw.loans"], [About(long(100), (60, 20))])
    assert [int(w[:3]) for w in words(given)] == [19, 20, 21, 60]
    # Nothing found in it: none of it is given.
    assert given_rules(snapshot(), ["dw.loans"], [About(long(100))]) == []


def test_a_fact_is_given_with_its_whole_document_alone():
    book = long(100, kind_of=lambda i: "fact" if i == 20 else "rule")
    assert given_rules(snapshot(), ["dw.loans"], [About(book, (20,))]) == []


def test_rules_on_another_page_are_not_beside():
    pages = sheet(
        "book",
        *(said("a".ljust(3_100, "x"), segment=i, start=0) for i in range(2)),
        said("b", segment=1, start=module.BESIDE),
        said("c", segment=1, start=module.BESIDE + 1),
    )
    assert [w[0] for w in words(given_rules(snapshot(), ["dw.loans"], [About(pages, (1,))]))] == [
        "a",
        "b",
    ]


def test_what_nothing_places_is_given_last_and_only_whole(monkeypatch):
    notes = [sheet("a", said("One.")), sheet("b", said("Two.", "fact"))]
    given = given_rules(snapshot(), ["dw.loans"], [About(RETURNS)], notes)
    assert words(given)[-2:] == ["One.", "Two."]
    room = sum(len(s.text) for s in RETURNS.said) + 8
    monkeypatch.setattr(module, "MOST_CHARACTERS", room)
    assert words(given_rules(snapshot(), ["dw.loans"], [About(RETURNS)], notes)) == words(given)
    monkeypatch.setattr(module, "MOST_CHARACTERS", room - 1)
    assert len(given_rules(snapshot(), ["dw.loans"], [About(RETURNS)], notes)) == 4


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
