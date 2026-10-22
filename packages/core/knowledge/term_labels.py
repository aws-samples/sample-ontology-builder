"""A code's name from the project's own terms: the value a term is the word for.

A column of codes may hold the very words a project's terms define (a registry's service
codes "JC", "JFM", "JDAI", where a person's term says JC is Zeno Configure, "JFM" is a
synonym of the service KE, and a source context's term says the service JAI is written
JDAI inside). With no code table or catalog comment for that column, its values were shown
as raw codes, though the knowledge says what they are (2026-10-23 review P, case 7).

A column of code or dimension values two or more of which are the words of services (a
scope term, service_choice's, or a synonym of one, as written) is a list of services. Each
of its values is labelled by the term that names it: its meaning, and the name a screen
shows,

- a service's word: that service, with its first other name ("KE (Zeno E-SYNC)");
- a term pointing at no table or column whose meaning names one service as a whole word
  (the term JDAI, "JAI는 내부적으로 JDAI로 ..."): that service ("JAI (Zeno Asset
  Intelligence)").

Never another column's values: a value alone that happens to be a word (a country "KE"),
or a code another term defines (one service's error 31001 is not another's), is no
service's name. A label a code table, a
comment or a person gave is never replaced; those derived here carry the term
(ValueLabel.term) and are derived again at every publish, so a term removed takes its
labels with it.
"""

import re

from core.knowledge.concept_roles import scope_terms
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TermKnowledge, ValueLabel

# The column roles whose values may be a list of the project's words.
VALUE_ROLES = frozenset({"code", "dimension"})
# Values of a column that are services' words, at least, for it to be a list of services.
TERMED_VALUES = 2
# A label's meaning, as long as a source context's term gives one (source_context.project).
MEANING = 500


def _shown(term: TermKnowledge, *, other_than: str = "") -> str:
    """A service's name with its first other name ("JC (Zeno Configure)")."""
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


def _labelled(
    column: ColumnKnowledge,
    services: dict[str, TermKnowledge],
    aliases: dict[str, TermKnowledge],
    every: list[TermKnowledge],
) -> ColumnKnowledge:
    own = {v: label for v, label in column.value_labels.items() if not label.term}
    derived: dict[str, ValueLabel] = {}
    if column.role in VALUE_ROLES:
        values = [v for v in dict.fromkeys([*column.values, *own]) if v not in own]
        named = [v for v in values if v.strip() in services]
        if len(named) >= TERMED_VALUES:
            # A list of services: each by its service, and a value another term says is a
            # name of one (JDAI) by that one.
            for value in values:
                word = value.strip()
                if word in services:
                    term = services[word]
                    derived[value] = ValueLabel(
                        meaning=term.meaning[:MEANING],
                        display=_shown(term, other_than=word),
                        term=term.term,
                    )
                elif word in aliases and (service := _named_service(aliases[word].meaning, every)):
                    derived[value] = ValueLabel(
                        meaning=aliases[word].meaning[:MEANING],
                        display=_shown(service, other_than=word),
                        term=aliases[word].term,
                    )
    labels = {**derived, **own}
    if labels == column.value_labels:
        return column
    return column.model_copy(update={"value_labels": labels})


def with_term_labels(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """The snapshot with each column of services' codes labelled by the terms naming them
    (module docstring), the labels derived before taken off first."""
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
    tables = []
    changed = False
    for table in snapshot.tables:
        columns = [_labelled(c, services, aliases, every) for c in table.columns]
        if any(a is not b for a, b in zip(columns, table.columns, strict=True)):
            changed = True
            table = table.model_copy(update={"columns": columns})
        tables.append(table)
    return snapshot.model_copy(update={"tables": tables}) if changed else snapshot
