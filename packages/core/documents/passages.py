"""The passage of a document a statement stands in, whole, found by code.

An analysis quotes a sentence of what a document says of a word, as often the one that says
what it is for ("Shows how much of the balance is used."), and tells the rest in words of its
own. What is computed by the word stands in the sentences after: of the 535 definitions of 18
projects, the quotes of 490 left out a part of their paragraph, the third and fourth class of a
scale among them (2026-12-25). Read for its calculation (core.query.document_calculation), a
definition is its whole paragraph, where that is of its word: headed by it, or stating nothing
else of the analysis. Elsewhere it is what is quoted of it, as in a sheet, whose lines are each
a record of its own."""

import re
from collections.abc import Sequence

from core.documents.model import DocumentStatement, Segment

_BLANK_LINE = re.compile(r"\r?\n[^\S\r\n]*\r?\n")
# A text taken without its blank lines is no paragraph, however long it runs.
_LONGEST = 2_000
# What a heading is set apart by, no part of its words ("## Net load:", "**Net load**").
_MARKS = "#*_=-:|>· \t"


def paragraph(page: str, start: int, end: int) -> tuple[int, int] | None:
    """From where to where the paragraph runs that `page[start:end]` stands in; None of a
    text of two."""
    before, after = 0, len(page)
    for blank in _BLANK_LINE.finditer(page):
        if blank.end() <= start:
            before = blank.end()
        elif blank.start() >= end:
            after = blank.start()
            break
        else:
            return None
    return before, after


def own_passage(
    word: str,
    statement: DocumentStatement,
    stated: Sequence[DocumentStatement],
    segment: Segment | None,
    column: str = "",
) -> str:
    """The paragraph `statement` says `word` in, where it is of that word alone (module doc);
    "" elsewhere. A rule names its word in its sentence ("counted as ARV") and has no term of
    its own. `stated`: the statements of its analysis. `column`: the column the word was read
    as, whose name a dictionary of the data heads its paragraph by."""
    names = _names(word)
    if statement.term.strip():
        its_own = _names(statement.term)
        if statement.shape:
            its_own |= {name for s in statement.shape.synonyms for name in _names(s)}
        names = names | its_own if names & its_own else set()
    if not names or segment is None or segment.kind == "sheet" or segment.cells:
        return ""
    page, quote = segment.text, statement.evidence.quote
    places = [found.start() for found in re.finditer(re.escape(quote), page)] if quote else []
    spans = dict.fromkeys(paragraph(page, at, at + len(quote)) for at in places)
    heads = {span: _lines(page[slice(*span)])[0] for span in spans if span}
    headed = [
        span for span, head in heads.items() if names & _names(head) or _is_column(head, column)
    ]
    # Written in several places, it is the one its word heads.
    span = headed[0] if len(headed) == 1 else next(iter(spans)) if len(places) == 1 else None
    if span is None or span[1] - span[0] > _LONGEST:
        return ""
    if any(made.start < span[1] and span[0] < made.end for made in segment.generated):
        return ""  # what a model said of a picture there is no word of the document
    found = page[slice(*span)]
    beside = [
        s.term
        for s in stated
        if s is not statement
        and s.evidence.segment == segment.index
        and span[0] <= s.evidence.start < span[1]
        and not names & _names(s.term)
    ]
    if headed:  # and no other word heads a part of it
        lines = {name for line in _lines(found)[1:] for name in _names(line)}
        beside = [term for term in beside if _names(term) & lines]
    return "" if beside else found


def _lines(text: str) -> list[str]:
    return [line.strip(_MARKS) for line in text.splitlines() if line.strip(_MARKS)] or [""]


def _is_column(head: str, column: str) -> bool:
    """Whether a heading is a column's name as the data has it, alone or under its table's."""
    name, said = column.strip().casefold(), head.casefold()
    return bool(name) and (said == name or said.endswith(f".{name}"))


def _names(term: str) -> set[str]:
    """A word and the names it is written with: "Net Return Rate (NRR)", each part alone."""
    head, _, rest = term.partition("(")
    each = (term, head, rest.partition(")")[0])
    return {" ".join(name.split()).casefold() for name in each if name.strip()}
