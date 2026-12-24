"""A code's name from the project's own terms: the value a term is the word for.

A column of codes may hold the very words a project's terms define (a registry's service
codes "AC", "AFM", "ADX", where a person's term says AC is Alpha Configure, "AFM" is a
synonym of the service AE, and a source context's term says the service AX is written
ADX inside). With no code table or catalog comment for that column, its values would be
shown as raw codes, though the knowledge says what they are.

A column of code or dimension values two or more of which are the words of services (a
scope term, service_choice's, or a synonym of one, as written) is a list of services. Each
of its values is labelled by the term that names it: its meaning, and the name a screen
shows,

- a service's word: that service, with its first other name ("AE (Alpha Firmware)");
- a term pointing at no table or column whose meaning names one service as a whole word
  (the term ADX, "AX는 내부적으로 ADX로 ..."): that service ("AX (Alpha Asset
  Insight)").

Never another column's values: a value alone that happens to be a word (a country "AE"),
or a code another term defines (one service's error 31001 is not another's), is no
service's name. A label a code table, a
comment or a person gave is never replaced; those derived here carry the term
(ValueLabel.term) and are derived again at every publish, so a term removed takes its
labels with it.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

from core.knowledge.concept_roles import scope_terms
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TermKnowledge, ValueLabel

# The column roles whose values may be a list of the project's words.
VALUE_ROLES = frozenset({"code", "dimension"})
# Values of a column that are services' words, at least, for it to be a list of services.
TERMED_VALUES = 2
# A label's meaning, as long as a source context's term gives one (source_context.project).
MEANING = 500


def _shown(term: TermKnowledge, *, other_than: str = "") -> str:
    """A service's name with its first other name ("AC (Alpha Configure)")."""
    other = next((s for s in term.synonyms if s.strip() and s != other_than), "")
    return f"{term.term} ({other})" if other and other != term.term else term.term


def _named_service(meaning: str, services: list[TermKnowledge]) -> TermKnowledge | None:
    """The one service the text names as a whole word, if exactly one."""
    found = [
        s
        for s in services
        if re.search(rf"(?<![0-9A-Za-z_]){re.escape(s.term)}(?![0-9A-Za-z_])", meaning)
    ]
    return found[0] if len(found) == 1 else None


@dataclass(frozen=True)
class _Words:
    """What the terms call a service: each word of a service, and each term that may say it
    is a service's other name."""

    every: list[TermKnowledge]
    services: dict[str, TermKnowledge]
    aliases: dict[str, TermKnowledge]

    @classmethod
    def of(cls, snapshot: KnowledgeSnapshot) -> _Words:
        every = scope_terms(snapshot)
        services: dict[str, TermKnowledge] = {}
        for term in every:
            for word in [term.term, *term.synonyms]:
                if word.strip():
                    services.setdefault(word.strip(), term)
        # A term pointing at nothing, whose meaning may say it is a service's other name.
        aliases = {
            t.term.strip(): t
            for t in snapshot.terms
            if not t.refers
            and t.term.strip()
            and not t.source.startswith("conversation:")
            and t.term.strip() not in services
        }
        return cls(every, services, aliases)

    def label(self, value: str) -> ValueLabel | None:
        """A value of a list of services: by its service, and one another term says is a
        name of a service (ADX) by that one."""
        word = value.strip()
        if word in self.services:
            term = shown = self.services[word]
        elif word in self.aliases and (
            service := _named_service(self.aliases[word].meaning, self.every)
        ):
            term, shown = self.aliases[word], service
        else:
            return None
        return ValueLabel(
            meaning=term.meaning[:MEANING], display=_shown(shown, other_than=word), term=term.term
        )


def _labelled(column: ColumnKnowledge, words: _Words) -> ColumnKnowledge:
    own = {v: label for v, label in column.value_labels.items() if not label.term}
    derived: dict[str, ValueLabel] = {}
    if column.role in VALUE_ROLES:
        values = [v for v in dict.fromkeys([*column.values, *own]) if v not in own]
        named = [v for v in values if v.strip() in words.services]
        if len(named) >= TERMED_VALUES:
            derived = {v: label for v in values if (label := words.label(v)) is not None}
    labels = {**derived, **own}
    if labels == column.value_labels:
        return column
    return column.model_copy(update={"value_labels": labels})


def with_term_labels(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """The snapshot with each column of services' codes labelled by the terms naming them
    (module docstring), the labels derived before taken off first."""
    words = _Words.of(snapshot)
    return _with_columns(snapshot, lambda column: _labelled(column, words))


def labelled_as_seen(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """One person's view with the labels its columns were given at publish by the terms
    naming their codes made again of the terms the view holds, as it words them: a label is
    a term's meaning and another's name, and neither is shown where its term is not. The
    column was found a list of services on the whole knowledge, and is one still where the
    view holds one of them alone."""
    words = _Words.of(snapshot)

    def seen(column: ColumnKnowledge) -> ColumnKnowledge:
        if not any(label.term for label in column.value_labels.values()):
            return column
        labels = {
            value: made
            for value, label in column.value_labels.items()
            if (made := words.label(value) if label.term else label) is not None
        }
        if labels == column.value_labels:
            return column
        return column.model_copy(update={"value_labels": labels})

    return _with_columns(snapshot, seen)


def _with_columns(
    snapshot: KnowledgeSnapshot, of: Callable[[ColumnKnowledge], ColumnKnowledge]
) -> KnowledgeSnapshot:
    tables = []
    changed = False
    for table in snapshot.tables:
        columns = [of(c) for c in table.columns]
        if any(a is not b for a, b in zip(columns, table.columns, strict=True)):
            changed = True
            table = table.model_copy(update={"columns": columns})
        tables.append(table)
    return snapshot.model_copy(update={"tables": tables}) if changed else snapshot
