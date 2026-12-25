"""Which of the things a document defines a question may be of, by the words they share."""

import pytest

from core.documents import meant_statements as module
from core.documents.kept_evidence import Said, Sheet
from core.documents.meant_statements import meant, ruled, stems_of, words_of


def said(word: str, text: str, kind: str = "metric", texts: str = "") -> Said:
    return Said(kind, text, word, (), text, 0, texts, 0)


def sheet(document: str, *statements: Said, bears=()) -> Sheet:
    return Sheet(document, f"{document}.md", tuple(statements), {}, (), bears=tuple(bears))


LIBRARY = sheet(
    "library",
    said(
        "On-time percentage",
        "Loans returned by their due day over completed loans.",
        texts="정시 반납률: 기한 안에 돌아온 대출의 비율",
    ),
    said("Fine total", "Money charged for damaged covers.", texts="연체료 합계"),
    said("", "A branch with no loans is shown as zero.", "rule"),
    said("Shelf count", "Copies standing on open shelves.", "fact"),
)


@pytest.mark.parametrize(
    "question",
    [
        "How many loans were returned by the day they were due?",
        "지점마다 기한 안에 돌아온 대출은 몇 퍼센트인가?",
        "Which branch is returning its loans best?",
    ],
)
def test_a_thing_is_found_by_what_is_written_of_it_in_any_of_its_languages(question):
    [found] = meant([question], [LIBRARY])
    assert found[0] == ("library", 0)


def test_a_statement_defining_no_word_and_a_fact_are_not_found():
    assert meant(["A branch with no loans shown as zero"], [LIBRARY]) == [[("library", 0)]]
    assert meant(["Shelf count of open copies"], [LIBRARY]) == [[]]


def test_a_thing_is_found_by_the_words_of_a_rule_that_bears_on_it():
    plain = sheet(
        "d", said("Net", "What is left."), said("", "Refunded orders never count.", "rule")
    )
    assert meant(["orders refunded"], [plain]) == [[]]
    assert meant(["orders refunded"], [plain._replace(bears=((0, 1),))]) == [[("d", 0)]]


def test_the_nearest_come_first_across_the_documents_and_the_far_ones_are_left(monkeypatch):
    first = sheet(
        "a", said("Parcel weight", "Kilograms of a parcel."), said("Route", "A van's stops.")
    )
    second = sheet("b", said("Parcel delay", "Hours a parcel arrives late."))
    assert meant(["parcel delay hours"], [first, second]) == [[("b", 0)]]
    monkeypatch.setattr(module, "NEAR", 0.0)
    assert meant(["parcel delay hours"], [first, second]) == [[("b", 0), ("a", 0)]]
    monkeypatch.setattr(module, "MOST", 1)
    assert meant(["parcel delay hours"], [first, second]) == [[("b", 0)]]


def test_a_thing_just_as_near_as_it_has_to_be_is_found(monkeypatch):
    # Written alike, each is as near as the other.
    book = sheet("d", said("Parcel weight", "Grams."), said("Parcel delay", "Hours."))
    monkeypatch.setattr(module, "NEAR", 1.0)
    assert meant(["parcels"], [book]) == [[("d", 0), ("d", 1)]]


def test_each_text_asked_finds_its_own():
    book = sheet("d", said("Parcel weight", "Kilograms."), said("Fine total", "Money charged."))
    assert meant(["and the fines?", "parcel weight by branch"], [book]) == [[("d", 1)], [("d", 0)]]
    # One that says nothing of any finds none.
    assert meant(["그리고?", "parcel weight"], [book]) == [[], [("d", 0)]]
    assert meant([], [book]) == [] and meant(["parcel"], []) == [[]]


def test_a_statement_of_no_word_is_found_by_its_own_words(monkeypatch):
    """ "Margins are not reported" bears on nothing the document defines, and is the answer to
    a question of margins (2026-12-25)."""
    book = sheet(
        "d",
        said("Margin", "What is left of a price."),
        said("", "Margins are not reported.", "rule", texts="마진은 보고하지 않습니다"),
        said("", "Prices are in pence.", "rule"),
        said("", "A van is washed on Mondays.", "fact"),
    )
    assert ruled(["margins reported by client"], [book]) == [[("d", 1)]]
    assert ruled(["고객별 마진을 보고해"], [book]) == [[("d", 1)]]
    assert ruled(["the vans washed"], [book]) == [[("d", 3)]]
    # What defines a word is none of them; the last word of a text is met as any other.
    assert ruled(["what is left"], [book]) == [[("d", 3)]]
    unended = sheet("d", said("", "Never paid", "rule", texts="지급하지 않음"))
    assert ruled(["what was paid"], [unended]) == [[("d", 0)]]
    # As near as half the first of them; no more than the most.
    asked = "are margins reported in pence, and prices?"
    assert ruled([asked, "parcels"], [book]) == [[("d", 2), ("d", 1)], []]
    monkeypatch.setattr(module, "MOST_RULED", 1)
    assert [len(found) for found in ruled([asked], [book])] == [1]


def test_words_are_met_in_any_script_and_ending():
    assert {"貸出", "出数"} <= set(words_of("貸出数"))
    assert {"か", "数"} <= set(words_of("か 数"))
    assert {"대출", "출건"} <= set(words_of("대출건"))
    assert "loan" in words_of("Loans") and "return" in words_of("returning")
    assert {"on_time", "on", "time"} <= set(words_of("on_time"))
    # A short word keeps its s, and its beginning is itself.
    assert words_of("gas") == ["gas"] and words_of("branch") == ["branch"]


def test_a_word_is_told_from_another_by_its_beginning_or_its_letters():
    assert stems_of("Reviews of a review, reviewed") == {"review", "of", "a"}
    assert stems_of("Gas in cases") == {"gas", "in", "case"} and stems_of("Fees") == {"fee"}
    assert stems_of("貸出数") == {"貸出", "出数"} and stems_of("か") == {"か"}
    assert {"대출"} <= stems_of("대출") and stems_of("") == set()
