"""The other name a document says one word by.

A page says what the length of stay is and that it is called LOS for short, a chapter on it says
how a house's LOS is made, and an overview of the document writes the word with both ("Length of
stay (LOS)"). Each is a statement of a word, and each word was read by itself: the length of stay
without what is said of the LOS, which nothing on its page names, and two of the three were held
as another number than the document computes (2026-12-28). What it says of a word by one name it
says of it by the other.

Two words are one where the document says so twice: a statement of the one gives it the other for
a name (StatementShape.synonyms), a statement of the other gives it the first, or a statement's
word is the two written as one, a name in a bracket after the word. By one of these alone they are
not known to be ("Price (net)" is no price called net, and one reading took a word beside a word
for its name). Nor where the document gives either of them a third: "RS" may be short for two
scores, and what it says of the RS is then of one of them, and not told of which."""

import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Sequence

from core.documents.given_rules import plain
from core.documents.model import DocumentStatement

# A word with another name of it in a bracket at its end.
_WITH_ITS_NAME = re.compile(r"(.*[^\s(])\s*\(\s*([^()]*[^\s()])\s*\)")


def other_names(statements: Sequence[DocumentStatement]) -> Callable[[str], list[str]]:
    """By a word, the others of `statements` that are the same word, each as it is written where
    it comes first."""
    words: dict[str, str] = {}
    # What says that two are one, by the pair: which of them a statement is of, or a word is both.
    says: dict[frozenset[str], set[str]] = defaultdict(set)
    for s in statements:
        if not (written := _letters(s.term)):
            continue
        words.setdefault(written, s.term.strip())
        word, name = _apart(written)
        if name:
            says[frozenset((word, name))].add(written)
        for other in s.shape.synonyms if s.shape is not None else ():
            called, _ = _apart(_letters(other))
            if called and called != word:
                says[frozenset((word, called))].add(word)
    beside: dict[str, set[str]] = defaultdict(set)
    for one, other in says:
        beside[one].add(other)
        beside[other].add(one)
    twice = {pair for pair, by in says.items() if len(by) > 1}
    same = {x: pair for pair in twice for x in pair if all(len(beside[y]) == 1 for y in pair)}

    def named(word: str) -> list[str]:
        own = _letters(word)
        pair = same.get(_apart(own)[0], frozenset())
        return [written for x, written in words.items() if x != own and _apart(x)[0] in pair]

    return named


def _letters(word: str) -> str:
    return plain(unicodedata.normalize("NFKC", word))


def _apart(word: str) -> tuple[str, str]:
    """A word, and the name written after it in a bracket ("" of one with none)."""
    both = _WITH_ITS_NAME.fullmatch(word)
    return (both[1], both[2]) if both else (word, "")
