"""The rules of a document that bear on one definition of it, as they are given to who reads
its calculation (core.query.document_calculation).

A figure is said in one sentence, and what it counts, leaves out or takes for a value nobody
wrote down in others, pages away and of no word of the figure's. Which rule bears on what was
read once with the document (core.documents.bearings): here are those of one definition, whole
and in the document's order, so that each can be answered for. A question is given more, by
what its words name in turn (given_rules.computed_with), as much as fits: nothing hangs there
on a rule left out being known to be.
"""

from collections import defaultdict
from collections.abc import Collection, Sequence
from typing import NamedTuple

from core.documents.bearings import DocumentBearings
from core.documents.given_rules import plain
from core.documents.model import DocumentStatement


class Rule(NamedTuple):
    """A rule as the document's analysis says it, and the document's own words where those
    are others."""

    says: str
    quote: str = ""

    def words(self) -> str:
        return f"{self.says}\n{self.quote}" if self.quote else self.says


def rules_on(
    statements: Sequence[DocumentStatement],
    bearings: DocumentBearings,
    words: Collection[str],
    said: Collection[str],
) -> list[Rule]:
    """The rules of a document that bear on what defines one of `words`, or on a rule that
    does, and those of everything it defines; with them each rule no reading placed, which may
    be one. What the analysis says of a definition past the words quoted of it (`said`, given
    beside them) is a rule of it too. None where the document states none of `words`."""
    asked = {plain(w) for w in words}
    of: dict[str, list[str]] = defaultdict(list)
    for b in bearings.bearings:
        for thing in b.on:
            of[thing].append(b.statement)
    met = dict.fromkeys(s.id for s in statements if s.term.strip() and plain(s.term) in asked)
    if not met:
        return []
    ahead = list(met)
    for thing in ahead:  # what it finds is looked up in its turn
        for rule in of[thing]:
            if rule not in met:
                met[rule] = None
                ahead.append(rule)
    taken = {*met, *(b.statement for b in bearings.bearings if b.every), *bearings.unread}
    whole = [plain(x) for x in said]
    given: dict[str, Rule] = {}
    for s in statements:
        text, quote = plain(s.text), s.evidence.quote.strip()
        if s.id in taken and text not in given and not any(text in x for x in whole):
            given[text] = Rule(s.text.strip(), "" if plain(quote) == text else quote)
    return list(given.values())
