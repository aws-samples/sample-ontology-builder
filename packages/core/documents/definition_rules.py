"""The rules of a document that bear on one definition of it, as they are given to who reads
its calculation (core.query.document_calculation).

A figure is said in one sentence, and what it counts, leaves out or takes for a value nobody
wrote down in others, pages away and of no word of the figure's. Which rule bears on what was
read once with the document (core.documents.bearings): here are those of one definition, whole
and in the document's order, so that each can be answered for. A question is given more, by
what its words name in turn (given_rules.computed_with), as much as fits: nothing hangs there
on a rule left out being known to be.

Another document may change it: a memo says from which day a handbook's figure is counted
otherwise, in rules of its own words (`rules_saying`). One that defines the word itself rules
of it as of its own definition, and those rules seldom say it again: "two moves of one day are
one" hung on what a memo calls a distance, and a guide's reading of that distance, given only
the rules that say the word, summed every move (2026-12-24). They are asked of its bearings
(`rules_on`'s `beside`), as its own reading asks them.
"""

from collections import defaultdict
from collections.abc import Callable, Collection, Sequence
from typing import NamedTuple

from core.documents.bearings import BEARING, DocumentBearings
from core.documents.given_rules import plain
from core.documents.model import DocumentStatement


class Rule(NamedTuple):
    """A rule as the document's analysis says it, and the document's own words where those
    are others."""

    says: str
    quote: str = ""
    # The name of its document, where that is not the definition's own.
    of: str = ""

    def words(self) -> str:
        return f"{self.says}\n{self.quote}" if self.quote else self.says


def rules_on(
    statements: Sequence[DocumentStatement],
    bearings: DocumentBearings,
    words: Collection[str],
    said: Collection[str],
    beside: Collection[str] = (),
) -> list[Rule]:
    """The rules of a document that bear on what defines one of `words`, or on a rule that
    does, and those of everything it defines; with them each rule no reading placed, which may
    be one. What the analysis says of a definition past the words quoted of it (`said`, given
    beside them) is a rule of it too. None where the document states none of `words`.

    `beside`: words read as another document defines them. What this one rules of its own
    definition of one is ruled of that word; the definition is no rule of the other, and which
    of the two holds is their owner's to say."""
    asked, also = {plain(w) for w in words}, {plain(w) for w in beside}
    of: dict[str, list[str]] = defaultdict(list)
    for b in bearings.bearings:
        for thing in b.on:
            of[thing].append(b.statement)
    stated = [s for s in statements if s.term.strip() and plain(s.term) in asked | also]
    met = dict.fromkeys(s.id for s in stated)
    if not met:
        return []
    ahead = list(met)
    for thing in ahead:  # what it finds is looked up in its turn
        for rule in of[thing]:
            if rule not in met:
                met[rule] = None
                ahead.append(rule)
    taken = {*met, *(b.statement for b in bearings.bearings if b.every), *bearings.unread}
    taken -= {s.id for s in stated if s.kind not in BEARING and plain(s.term) not in asked}
    return _given([s for s in statements if s.id in taken], said)


def rules_saying(
    statements: Sequence[DocumentStatement],
    says: Callable[[str], Collection[str]],
    said: Collection[str],
) -> list[Rule]:
    """The rules of another document that say a word the definition is of or is built on
    (`says`: which of them a text says), whatever that document defines: they may change how
    it is computed."""
    return _given(
        [s for s in statements if s.kind in BEARING and (says(s.text) or says(s.evidence.quote))],
        said,
    )


def _given(statements: Sequence[DocumentStatement], said: Collection[str]) -> list[Rule]:
    """Statements as rules, one said twice once, those said by what is given already left."""
    whole = [plain(x) for x in said]
    given: dict[str, Rule] = {}
    for s in statements:
        text, quote = plain(s.text), s.evidence.quote.strip()
        if text not in given and not any(text in x for x in whole):
            given[text] = Rule(s.text.strip(), "" if plain(quote) == text else quote)
    return list(given.values())
