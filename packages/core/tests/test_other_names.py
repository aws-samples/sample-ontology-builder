"""The names a document says one word by (core.documents.other_names): the short one, the whole,
and the two written as one."""

import pytest
from test_calculation_rules import said

from core.documents.model import DocumentStatement, StatementShape
from core.documents.other_names import other_names

# A word, its short name, and the word as an overview writes it with that.
NAMES = {
    "en": ("Length of stay", "LOS", "Length of stay (LOS)"),
    "ko": ("체류 일수", "체일", "체류 일수(체일)"),
    "ja": ("滞在日数", "滞日", "滞在日数（滞日）"),  # noqa: RUF001 (as a page in Japanese writes it)
}


def stated(term: str, *names: str, shaped: bool = True, kind: str = "metric") -> DocumentStatement:
    """A statement of a word, which says that it has those names (`shaped`: or whose shape
    nobody read)."""
    shape = StatementShape(synonyms=[*names]) if shaped else None
    return said(0, kind, f"What {term} is.", term).model_copy(update={"shape": shape})


def names(*statements: DocumentStatement) -> dict[str, list[str]]:
    of = other_names(statements)
    return {s.term: found for s in statements if (found := of(s.term))}


@pytest.mark.parametrize("language", NAMES)
def test_a_word_its_short_name_and_the_two_written_as_one_are_one(language):
    word, short, both = NAMES[language]
    whole = names(stated(word, short), stated(short), stated(both, shaped=False))
    assert whole == {word: [short, both], short: [word, both], both: [word, short]}
    # Each beside the one other there is; the word itself may be written nowhere alone.
    assert names(stated(word, short), stated(both, shaped=False)) == {word: [both], both: [word]}
    assert names(stated(both, short), stated(short)) == {both: [short], short: [both]}
    # Two statements that each give the other's name say it as well.
    assert names(stated(word, short), stated(short, word)) == {word: [short], short: [word]}
    assert names(stated(word, short), stated(short, both)) == {word: [short], short: [word]}
    # However a word is spaced, and in any case.
    loose = [stated(f" {word.upper()} ", short.lower()), stated(f"{word}  ({short} )")]
    assert names(*loose) == {loose[0].term: [loose[1].term], loose[1].term: [loose[0].term.strip()]}


@pytest.mark.parametrize("language", NAMES)
def test_a_name_said_once_is_not_known_to_be_the_word_s(language):
    word, short, both = NAMES[language]
    assert names(stated(word, short), stated(short)) == {}
    # Nor by two statements of one word.
    again = stated(word, short).model_copy(update={"id": "s1", "text": f"How {word} is told."})
    assert names(stated(word, short), again, stated(short)) == {}
    assert names(stated(word), stated(short), stated(both, shaped=False)) == {}
    assert other_names([stated(word, short), stated(short, word)])("Beds") == []


def test_what_tells_two_kinds_of_a_word_apart_is_no_name_of_it():
    kinds = [stated("Price"), stated("Price (net)"), stated("Price (gross)"), stated("Net")]
    assert names(*kinds) == {}
    of_two = [stated("Price (net)"), stated("Cost (net)"), stated("Net", "Price")]
    assert names(*of_two) == {}


def test_a_name_that_two_words_have_is_neither_s():
    """Two scores of one page, both called RS for short."""
    first, second = "Room score", "Rate score"
    each = [stated(first, "RS"), stated(second, "RS"), stated("RS", first)]
    assert names(*each) == {}
    assert names(*each, stated(f"{first} (RS)"), stated(f"{second} (RS)")) == {}
    # Whichever of them says so: a word of two other names is not told from a name of two words.
    assert names(stated("RS", first, second), stated(first), stated(f"{first} (RS)")) == {}
    assert names(stated(first, "RS", "Score"), stated("RS", first)) == {}
    # With one of them alone it is that one's.
    assert names(*each[::2]) == {first: ["RS"], "RS": [first]}


def test_the_two_written_as_one_is_no_third_name():
    """An overview's words of it are the word's and its short name's, whoever calls it by them."""
    word, short, both = NAMES["en"]
    of = other_names([stated(word, both, short), stated(short)])
    assert of(word) == of(short) == []  # its own name with the short one is no second to say so
    of = other_names([stated(short, both), stated(word, both, short), stated(both)])
    assert (of(word), of(short), of(both)) == ([short, both], [word, both], [short, word])
