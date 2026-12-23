"""Which of the things a document defines a question may be of, by the words they share."""

import pytest

from core.documents import meant_statements as module
from core.documents.kept_evidence import Said, Sheet
from core.documents.meant_statements import meant, words_of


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
    assert meant([question], [LIBRARY])["library"][0] == 0


def test_a_statement_defining_no_word_and_a_fact_are_not_found():
    assert meant(["A branch with no loans shown as zero"], [LIBRARY]) == {"library": (0,)}
    assert meant(["Shelf count of open copies"], [LIBRARY]) == {}


def test_a_thing_is_found_by_the_words_of_a_rule_that_bears_on_it():
    plain = sheet(
        "d", said("Net", "What is left."), said("", "Refunded orders never count.", "rule")
    )
    assert meant(["orders refunded"], [plain]) == {}
    assert meant(["orders refunded"], [plain._replace(bears=((0, 1),))]) == {"d": (0,)}


def test_the_nearest_come_first_across_the_documents_and_the_far_ones_are_left(monkeypatch):
    first = sheet(
        "a", said("Parcel weight", "Kilograms of a parcel."), said("Route", "A van's stops.")
    )
    second = sheet("b", said("Parcel delay", "Hours a parcel arrives late."))
    assert meant(["parcel delay hours"], [first, second]) == {"b": (0,)}
    monkeypatch.setattr(module, "NEAR", 0.0)
    found = meant(["parcel delay hours"], [first, second])
    assert found == {"b": (0,), "a": (0,)} and list(found) == ["b", "a"]
    monkeypatch.setattr(module, "MOST", 1)
    assert meant(["parcel delay hours"], [first, second]) == {"b": (0,)}


def test_what_is_asked_now_comes_before_what_it_follows():
    book = sheet("d", said("Parcel weight", "Kilograms."), said("Fine total", "Money charged."))
    assert meant(["and the fines?", "parcel weight by branch"], [book]) == {"d": (1, 0)}
    assert meant(["parcel weight", "parcel weight by branch"], [book]) == {"d": (0,)}
    # One that says nothing of any adds none, and takes none away.
    assert meant(["그리고?", "parcel weight"], [book]) == {"d": (0,)}
    assert meant([], [book]) == {} and meant(["parcel"], []) == {}


def test_words_are_met_in_any_script_and_ending():
    assert {"貸出", "出数"} <= set(words_of("貸出数"))
    assert {"か", "数"} <= set(words_of("か 数"))
    assert {"대출", "출건"} <= set(words_of("대출건"))
    assert "loan" in words_of("Loans") and "return" in words_of("returning")
    assert {"on_time", "on", "time"} <= set(words_of("on_time"))
    # A short word keeps its s, and its beginning is itself.
    assert words_of("gas") == ["gas"] and words_of("branch") == ["branch"]
