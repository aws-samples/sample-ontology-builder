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
"""

import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from typing import NamedTuple

from core.knowledge.document_definitions import CODED, DocumentDefinition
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
    held: dict[str, set[Column]] = defaultdict(set)
    for table in whole.tables:
        for column in table.columns:
            held[column.name.casefold()].add((table.id, column.name))
        for name, (_, field) in field_columns(table).items():
            held[field.keys[-1].casefold()].add((table.id, name))

    def of(d: DocumentDefinition) -> Column | None:
        word = d.word.strip()
        places = held.get(word.casefold(), set())
        place = next(iter(places)) if len(places) == 1 else None
        if place is None or place[1] != word or d.by_rule:
            return None
        named = CODED.search(word) or any(f"`{word}`" in said for said in [*d.quotes, d.meaning])
        return place if named else None

    return of


def columns_told(
    whole: KnowledgeSnapshot, definitions: Iterable[DocumentDefinition]
) -> dict[Column, list[ColumnSaid]]:
    """What each document says of each column by its name, in the order of `definitions`: the
    first sayings of it (MOST_SAID), each of every document that says so."""
    of = columns_named(whole)
    said: dict[Column, dict[tuple[str, str], list[str]]] = defaultdict(lambda: defaultdict(list))
    for d in definitions:
        if (place := of(d)) is None:
            continue
        words = said[place][d.document_id, d.document_name or d.document_id]
        quoted = [" ".join(q.split()) for q in d.quotes if q.strip()]
        words += [w for w in quoted or [" ".join(d.meaning.split())] if w not in words]
    found = {}
    for place, each in said.items():
        lines = [ColumnSaid(*by, _shown(" ".join(words))) for by, words in each.items()]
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
