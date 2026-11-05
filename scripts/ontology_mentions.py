"""Offline ontology mentions, never resolved intent or executable defaults.

Used by the offline retrieval audit. Production selection, prompts, clarification and
SQL are deliberately unchanged. Overlapping mentions and same-name candidates are
retained; matching a word says nothing about negation, comparison or intended roles.
"""

import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Literal

from core.knowledge.forms import basis
from core.knowledge.model import KnowledgeSnapshot

Kind = Literal["table", "column", "metric", "term", "concept", "code", "code_set"]


@dataclass(frozen=True)
class Candidate:
    kind: Kind
    id: str
    label: str
    tables: tuple[str, ...]
    column: str = ""
    value: str = ""
    domain: str = ""
    conditions: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Mention:
    start: int
    end: int
    text: str
    candidates: tuple[Candidate, ...]


def _normalized(text: str) -> tuple[str, list[int]]:
    """Keep original offsets even when width/case normalization expands a character."""
    parts: list[str] = []
    offsets: list[int] = []
    for index, character in enumerate(text):
        for normalized in unicodedata.normalize("NFKC", character).casefold():
            if not normalized.isspace():
                parts.append(normalized)
                offsets.append(index)
    return "".join(parts), offsets


def _ascii_word(character: str) -> bool:
    return character.isascii() and (character.isalnum() or character == "_")


def _forms(item: Any, *, term: bool = False) -> list[str]:
    label = item.term if term else item.label
    description = item.meaning if term else getattr(item, "description", "")
    synonyms = tuple(getattr(item, "synonyms", ()))
    words = [label, *synonyms]
    expected = basis(label, description, synonyms)
    for form in getattr(item, "i18n", {}).values():
        # A stale translation is not current evidence, even in an observational index.
        if not form.needs_review and form.basis == expected:
            words.extend([form.label, *form.synonyms])
    return words


class MentionIndex:
    def __init__(self, snapshot: KnowledgeSnapshot) -> None:
        self._next: list[dict[str, int]] = [{}]
        self._end: dict[int, list[Candidate]] = defaultdict(list)
        known = {table.id: table for table in snapshot.tables}

        def add(words: list[str], candidate: Candidate) -> None:
            if not candidate.tables:
                return
            for word in dict.fromkeys(words):
                normalized, _ = _normalized(word)
                if not normalized:
                    continue
                node = 0
                for character in normalized:
                    following = self._next[node].get(character)
                    if following is None:
                        following = len(self._next)
                        self._next[node][character] = following
                        self._next.append({})
                    node = following
                if candidate not in self._end[node]:
                    self._end[node].append(candidate)

        consumers: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for table in snapshot.tables:
            add(_forms(table), Candidate("table", table.id, table.label, (table.id,)))
            for column in table.columns:
                id_ = f"{table.id}.{column.name}"
                add(
                    _forms(column),
                    Candidate("column", id_, column.label, (table.id,), column=column.name),
                )
                if column.code_domain:
                    consumers[column.code_domain].append((table.id, column.name))
                if column.role in {"dimension", "code", "attribute"}:
                    for value in column.values:
                        add(
                            [value],
                            Candidate("code", id_, value, (table.id,), column.name, value),
                        )
                for value, labels in column.value_labels.items():
                    add(
                        [labels.meaning, labels.display, labels.category],
                        Candidate(
                            "code",
                            id_,
                            labels.meaning,
                            (table.id,),
                            column.name,
                            value,
                            column.code_domain or "",
                        ),
                    )
        for metric in snapshot.metrics:
            if metric.status == "valid" and metric.table in known:
                add(_forms(metric), Candidate("metric", metric.id, metric.label, (metric.table,)))
        for term in snapshot.terms:
            tables = tuple(dict.fromkeys(ref.table for ref in term.refers if ref.table in known))
            add(_forms(term, term=True), Candidate("term", term.term, term.term, tables))
        for concept in snapshot.concepts:
            tables = tuple(
                dict.fromkeys(
                    [b.table for b in concept.bindings if b.aligned and b.table in known]
                    + [b.table for b in concept.role_bindings if b.table in known]
                )
            )
            add(_forms(concept), Candidate("concept", concept.name, concept.label, tables))
        for domain in snapshot.code_domains:
            if domain.table not in known:
                continue
            for table_id, column_name in consumers.get(domain.id, []):
                for value, label in domain.values.items():
                    add(
                        [label],
                        Candidate(
                            "code",
                            domain.id,
                            label,
                            (table_id, domain.table),
                            column_name,
                            value,
                            domain.id,
                            tuple(domain.conditions),
                        ),
                    )
        for group in snapshot.code_sets:
            tables = tuple(
                dict.fromkeys(
                    table
                    for table in [group.table, *(c.rpartition(".")[0] for c in group.columns)]
                    if table in known
                )
            )
            add(
                [group.name],
                Candidate("code_set", group.id, group.name, tables, conditions=tuple(group.key)),
            )

    def find(self, question: str) -> list[Mention]:
        normalized, offsets = _normalized(question)
        matches: list[Mention] = []
        for start in range(len(normalized)):
            # A casefold expansion (e.g. ß -> ss) is not two possible word starts.
            if start and offsets[start] == offsets[start - 1]:
                continue
            node = 0
            for end in range(start, len(normalized)):
                following = self._next[node].get(normalized[end])
                if following is None:
                    break
                node = following
                candidates = self._end.get(node)
                if not candidates or (end + 1 < len(offsets) and offsets[end] == offsets[end + 1]):
                    continue
                left, right = offsets[start], offsets[end] + 1
                # Match Latin names as words, including multiword names. Korean/Japanese
                # particles may immediately follow; their meaning is not interpreted.
                if (
                    normalized[start].isascii()
                    and _ascii_word(normalized[start])
                    and left
                    and _ascii_word(unicodedata.normalize("NFKC", question[left - 1]).casefold())
                ) or (
                    _ascii_word(normalized[end])
                    and right < len(question)
                    and _ascii_word(unicodedata.normalize("NFKC", question[right]).casefold())
                ):
                    continue
                matches.append(Mention(left, right, question[left:right], tuple(candidates)))
        return sorted(matches, key=lambda match: (match.start, -match.end))


def seed_tables(mentions: list[Mention]) -> set[str]:
    """Candidate union for an experiment, never proof of the person's chosen meaning."""
    return {
        table
        for mention in mentions
        for candidate in mention.candidates
        for table in candidate.tables
    }


def expanded_tables(
    snapshot: KnowledgeSnapshot, mentions: list[Mention], question: str
) -> set[str]:
    from core.query.prompt_knowledge import needed_tables

    return needed_tables(snapshot, seed_tables(mentions), question)
