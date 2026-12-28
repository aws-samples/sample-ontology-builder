"""The definitions that say what a calculation's codes are, found by the codes it reads.

A figure names the rows it counts by a word of its own ("the refunds of a month"), and the
catalog says which code those are. What is ruled of every row of the kind ("a line struck out
counts in no figure") hangs on what the document calls such a row and lists its codes under,
pages away or in another document, and no word of the figure's says that name: read without
the rule, the figure counted what was struck out, and nothing told that a rule was left
(2026-12-26: six of the ten wrong of fifty-three held in eight businesses' documents). So it
is looked for by the codes themselves, table, column and value, never by a word: in what the
definition was read to before its calculation is, and again in what the calculation reads
(application/documents/calculation_readings).

Whose the meaning of a code is, where several documents name it, the names tell that the words
write which the calculation is made of (`named_by_others`). A guide that calls a code "closed at
the desk" and leaves "the written-off repairs" out of a figure does not say that this code is a
write-off: the manual does, and the query that left the code out was given to who may not read
the manual (2026-12-28).
"""

from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Set
from typing import Any

from core.knowledge.document_definitions import DocumentDefinition, columns_of_one_key
from core.knowledge.model import KnowledgeSnapshot

# A code of a column (its table, the column, the value), or a table alone: every row of it.
type Place = tuple[str, ...]


def places_read(part: Any, table: str = "") -> Iterator[Place]:
    """The codes a structure or a held calculation, as stored, tells rows apart by, and the
    tables it reads."""
    if isinstance(part, list):
        for each in part:
            yield from places_read(each, table)
    if not isinstance(part, dict):
        return
    table = part.get("table") or table
    if table:
        yield (table,)
    if table and part.get("column"):
        value = part.get("value")
        for each in value if isinstance(value, list) else [value]:
            if each not in (None, ""):
                yield table, part["column"], str(each)
    for each in part.values():
        yield from places_read(each, table)


def places_told(d: DocumentDefinition) -> set[Place]:
    """The codes a definition says the meaning of, whole or in part, and the table each row of
    which is what it is of."""
    read = d.said_whole or d.partial or {}
    told: set[Place] = {
        (c["table"], c["column"], str(c["value"])) for c in read.get("code_labels") or []
    }
    if read.get("mapped") and read.get("table") and not any(read.get(k) for k in _SOME):
        told.add((read["table"],))
    return told


# What of a structure is of some of its table's rows, or of one column of them.
_SOME = ("column", "conditions", "comparisons", "related_rows", "code_labels", "reads")


def names_told(
    snapshot: KnowledgeSnapshot, definitions: Iterable[DocumentDefinition]
) -> dict[Place, dict[str, set[str]]]:
    """By each code the definitions say the meaning of, the documents that do, each with what it
    calls the code (a name by its forms: "called off (void)" is "void" too); and by the same value
    of every column that holds the same key (a store's, a rental's store), as a reader is shown
    those names (document_definitions.with_document_labels)."""
    from core.query.definition_choice import word_forms

    alike = columns_of_one_key(snapshot)
    found: dict[Place, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for d in definitions:
        for c in (d.said_whole or d.partial or {}).get("code_labels") or []:
            called = [name for name in (c["label"], *c.get("aliases", ())) if name.strip()]
            names = {*called, *(form for name in called for form in word_forms(name))}
            at = (c["table"], c["column"])
            for column in {at, *alike.get(at, ())}:
                found[*column, str(c["value"])][d.document_id] |= names
    return found


def named_by_others(
    names: Mapping[str, Iterable[str]], document: str, value: str, words: str, said: Set[str]
) -> set[str]:
    """The other documents that say what a code means, of those that name it (`names`, one of
    names_told), where a definition of `document` is read to it. `words`: all that the calculation
    is made of, and `said`, the names of any code that they say (names_said.said_alone).

    Of a code this document does not name, each that does. Else those that alone give it a name
    the words say; nobody, where they write what this one calls it or the code itself; and where
    they say no name of it, each that calls it what this one does not: it may be any of theirs. A
    name that holds the code ("cancelled by phone", of `cancelled`) says no more than that does."""
    from core.query.document_statements import said as writes
    from core.query.names_said import spellings

    if document not in names:
        return {*names}
    own = spellings(value).union(*map(spellings, names[document]))
    is_word = _a_word(value)

    def alone(theirs: Iterable[str]) -> set[str]:
        more = [n for n in theirs if not (is_word and writes(value, [n]))]
        return set[str]().union(*(each for n in more if own.isdisjoint(each := spellings(n))))

    others = {by: alone(theirs) for by, theirs in names.items() if by != document}
    if by_name := {by for by, each in others.items() if each & said}:
        return by_name
    by_word = set[str]().union(*map(spellings, filter(_a_word, names[document])))
    if by_word & said or (is_word and writes(value, [words])):
        return set()
    return {by for by, each in others.items() if each}


def _a_word(said: str) -> bool:
    """Whether a name, or a code, is a word that a text says by writing it: never a number, nor
    one so short that a sentence may hold it by chance ("3 days", "a repair")."""
    number = said.strip().lstrip("+-").replace(".", "", 1).isdigit()
    return not number and len(said) > (2 if said.isascii() else 1)
