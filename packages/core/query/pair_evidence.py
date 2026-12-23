"""Locate both keys in one cited passage. The catalog must resolve them unambiguously."""

import re
from collections.abc import Iterator
from functools import cache

from core.knowledge.document_definitions import PairWords
from core.knowledge.forms import basis
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot
from core.query.subject_evidence import subject_names
from core.query.words import bounded


def _names(column: ColumnKnowledge) -> Iterator[str]:
    yield column.label
    yield from column.synonyms
    if column.i18n:
        digest = basis(column.label, column.description, column.synonyms)
        for form in column.i18n.values():
            if form.needs_review or form.basis != digest:
                continue
            yield form.label
            yield from form.synonyms


def identifies(view: KnowledgeSnapshot, parent: str, words: PairWords) -> bool:
    """The subject reference must reach the measured parent. Competing tables and
    multiple identifiers of one table must not make the same passage mean two routes.
    A short alias inside a longer name cannot alone prove a second column."""
    tables = {t.id: t for t in view.tables}
    quote = words.quote.casefold()

    @cache
    def spans(name: str) -> tuple[tuple[int, int], ...]:
        # Contained in a script without spaces between words, where no edge tells one.
        edges = (r"(?<![\w.])", r"(?!\w|\.\w)") if bounded(name) else ("", "")
        pattern = edges[0] + re.escape(name) + edges[1]
        return tuple(m.span() for m in re.finditer(pattern, quote))

    def mentions(table: str, col: ColumnKnowledge) -> set[tuple[int, int]]:
        names = {f"{table}.{col.name}".casefold()}
        names.update(n.strip().casefold() for n in _names(col) if len(n.strip()) > 1)
        return {span for name in names for span in spans(name)}

    aliases = subject_names(view, parent)
    choices: set[tuple[str, str, str]] = set()
    for edge in view.joins:
        if edge.parent_table != parent or len(edge.pairs) != 1:
            continue
        child = tables.get(edge.child_table)
        if child is None:
            continue
        ref = edge.pairs[0][0]
        subject = next((c for c in child.columns if c.name == ref), None)
        if subject is None:
            continue
        located = mentions(child.name, subject)
        for alias in aliases.get((child.id, ref), set()):
            if len(alias.strip()) > 1:
                located.update(spans(alias.strip().casefold()))
        if not located:
            continue
        for group in child.columns:
            if group.name == ref or group.role != "identifier":
                continue
            named = mentions(child.name, group)
            if any(b <= c or d <= a for a, b in located for c, d in named):
                choices.add((child.id, ref, group.name))
                if len(choices) > 1:
                    return False
    return choices == {(words.table, words.subject_reference, words.group_key)}
