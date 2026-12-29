"""What the documents say of the catalog's columns, each by the column's own name.

A manual's list of what a record holds ("`nz_lv`: how loud the belt ran, 9 where nobody
listened") defines no word of the business: its words are names of columns. Where the source
says nothing of such a column that line is all anyone knows of it, and it stood where the
reading of a figure a page away could not see it: what the reading took the column for by its
name was then asked of a person, with the answer in the same book (2026-12-27: four figures
of one manual). So it is shown beside the column, as the document's, never in the place of
what the catalog or the source says of it.

A line is a column's only where nothing else can be meant: its word is the column's name letter
for letter, it is written as a name and not as a word of a sentence ("amount", "status" are
both), and nothing else of the catalog, a field of a JSON column among it, has that name in any
case. That is told on the whole knowledge, never on a person's view of it: a namesake kept from
them would make the line look to be of the one column they see.

A question is shown the lines of the definitions its person is given (told_in_view): of the
documents they may read and of the columns they see, no other.
"""

import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from functools import cache
from typing import NamedTuple

from core.knowledge.document_definitions import CODED, DocumentDefinition, with_document_labels
from core.knowledge.json_columns import field_columns
from core.knowledge.model import KnowledgeSnapshot

# A column: its table's id and its own name.
type Column = tuple[str, str]

# How much of what one document says of a column is shown beside it, and how many sayings of
# one column: a name every page explains in its own way would fill the catalog.
SHOWN = 1000
MOST_SAID = 4
# What a text cut short may end in the middle of: a number, a code or a name.
_HALF_SAID = re.compile(r"[\w.,%-]+$", re.ASCII)


class ColumnSaid(NamedTuple):
    """What one document says of a column, in its own words."""

    document_id: str
    document: str
    says: str


def columns_named(whole: KnowledgeSnapshot) -> Callable[[DocumentDefinition], Column | None]:
    """The column of the `whole` knowledge a definition's word is the name of (module doc)."""

    @cache
    def held() -> dict[str, set[Column]]:
        found: dict[str, set[Column]] = defaultdict(set)
        for table in whole.tables:
            for column in table.columns:
                found[column.name.casefold()].add((table.id, column.name))
            for name, (_, field) in field_columns(table).items():
                found[field.keys[-1].casefold()].add((table.id, name))
        return found

    def of(d: DocumentDefinition) -> Column | None:
        word = d.word.strip()
        named = CODED.search(word) or any(f"`{word}`" in said for said in [*d.quotes, d.meaning])
        if not named or d.by_rule:
            return None
        places = held().get(word.casefold(), set())
        place = next(iter(places)) if len(places) == 1 else None
        return place if place is not None and place[1] == word else None

    return of


def columns_told(
    whole: KnowledgeSnapshot, definitions: Iterable[DocumentDefinition]
) -> dict[Column, list[ColumnSaid]]:
    """What each document says of each column by its name, in the order of `definitions`: the
    first sayings of it (MOST_SAID), each of every document that says so."""
    of = columns_named(whole)
    return _lines((place, d) for d in definitions if (place := of(d)) is not None)


def _lines(
    each: Iterable[tuple[Column, DocumentDefinition]],
) -> dict[Column, list[ColumnSaid]]:
    said: dict[Column, dict[tuple[str, str], list[str]]] = defaultdict(lambda: defaultdict(list))
    for place, d in each:
        words = said[place][d.document_id, d.document_name or d.document_id]
        quoted = [" ".join(q.split()) for q in d.quotes if q.strip()]
        words += [w for w in quoted or [" ".join(d.meaning.split())] if w not in words]
    found = {}
    for place, by_document in said.items():
        lines = [ColumnSaid(*by, _shown(" ".join(words))) for by, words in by_document.items()]
        first = list(dict.fromkeys(line.says for line in lines))[:MOST_SAID]
        found[place] = [line for line in lines if line.says in first]
    return found


def _shown(words: str) -> str:
    """As much of them as is shown, said to be cut, and no number or code cut in two."""
    return words if len(words) <= SHOWN else _HALF_SAID.sub("", words[:SHOWN]) + "…"


def with_columns_told(
    snapshot: KnowledgeSnapshot, told: dict[Column, list[ColumnSaid]]
) -> KnowledgeSnapshot:
    """`snapshot` with what the documents say of its columns (_document_columns), and nothing an
    earlier reader's view of it held."""
    shown = {}
    for (table, column), each in told.items():
        by: dict[str, dict[str, None]] = defaultdict(dict)
        for said in each:
            by[said.says][said.document] = None
        shown[f"{table}.{column}"] = [
            {"document": ", ".join(names), "says": says} for says, names in by.items()
        ]
    if shown == snapshot._document_columns:
        return snapshot
    snapshot = snapshot.model_copy()
    snapshot._document_columns = shown
    return snapshot


def as_told(
    whole: KnowledgeSnapshot,
    definitions: Sequence[DocumentDefinition],
    lines: dict[Column, list[ColumnSaid]] | None = None,
) -> KnowledgeSnapshot:
    """The `whole` knowledge as a document is read onto it: its codes by the names the documents'
    `definitions` give them, and its columns each with what these say of it (`lines`: that, where
    it was gathered already). A code nobody but a document names has a meaning nowhere else."""
    named = whole.model_copy()
    named._document_definitions = [*definitions]
    told = columns_told(whole, definitions) if lines is None else lines
    return with_columns_told(with_document_labels(named), told)


def of_their_columns(
    whole: KnowledgeSnapshot, held: Sequence[DocumentDefinition]
) -> list[DocumentDefinition]:
    """`held`, each whose word is the name of a column told which (_of_column): on the `whole`
    knowledge, before anything of it is kept from the person a question is read for."""
    of, found = columns_named(whole), []
    for d in held:
        if (place := of(d)) is not None:
            d = d.model_copy()
            d._of_column = place
        found.append(d)
    return found


def told_in_view(view: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """A person's view with what the definitions they are given (_document_definitions) say of
    the columns they see, each by the column's name (of_their_columns)."""
    named = [(d._of_column, d) for d in view._document_definitions if d._of_column is not None]
    seen = {(t.id, c.name) for t in view.tables for c in t.columns} if named else set()
    return with_columns_told(view, _lines((at, d) for at, d in named if at in seen))
