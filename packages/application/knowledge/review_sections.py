"""Where a decision card stands for the person reviewing: what it is, in their words
(category), where it came from (origin), and where it waits (section). A card is asked by
what choosing changes in answers, and one whose choice changes no answer now is not asked.

Sections:
- ``now``: what to look at; every card a recent question was asked back on (blocked) is.
- ``in_flow``: a document's definition against a figure of the data, not blocked. A
  question computing that figure already asks which is meant (query/definition_choice),
  and the card comes to ``now`` (blocked) once one did: asked where it matters, not ahead.
- ``quiet``: answers are the same whether it is decided or not (rule Q1 below).

Rule Q1, "answers stay as they are": a card of a document's definition conflicting with no
figure of the data, only with terms all of an approved source's descriptions
(``source-context:``, a person approved them with the source). The question path reads a
word a term defines by the term: never asked back, never counted or noted by the document
(definition_choice._held_by_word, its ``defined``). Open or decided, every answer is the
same; only someone choosing the document's words changes one, and that stays open to them.
Nothing is written: the card only moves. A term removed or changed breaks the rule at the
next read and the card comes back. Terms a person wrote (a conversation's, an edit's) or
made by document links (``document-links``) are left out: a person's own word read otherwise
by a document is theirs to know, and links' terms have no approval behind them.
"""

from collections.abc import Iterable, Sequence
from typing import Any, Literal

from core.knowledge.document_definitions import DocumentDefinition, terms_named
from core.knowledge.model import KnowledgeSnapshot

Section = Literal["now", "in_flow", "quiet"]
SECTIONS: tuple[Section, ...] = ("now", "in_flow", "quiet")
Origin = Literal["document", "person", "analysis"]
TermFrom = Literal["source", "links", "document", "person"]


def term_from(source: str) -> TermFrom:
    """Who a term's words are: an approved source's descriptions, document links, a
    document adopted, or a person (a conversation, an edit, anything else)."""
    if source.startswith("source-context:"):
        return "source"
    if source == "document-links":
        return "links"
    if source.startswith("document:"):
        return "document"
    return "person"


def terms_shown(
    snapshot: KnowledgeSnapshot | None, held: Sequence[DocumentDefinition]
) -> list[dict[str, str]]:
    """The terms the card's documents' definitions conflict with, as a card shows them:
    the term, its meaning and whose words they are (term_from)."""
    if snapshot is None:
        return []
    found: dict[str, dict[str, str]] = {}
    for d in held:
        named = {t.term: t for t in terms_named(snapshot, d.word)}
        for word in d.terms:
            t = named.get(word)
            if t is not None and t.term not in found:
                found[t.term] = {"term": t.term, "meaning": t.meaning, "from": term_from(t.source)}
    return list(found.values())


def category(item: dict[str, Any]) -> str:
    """What the card is, as the person reads it (the screen says each in their language)."""
    definitions = item.get("definitions")
    if definitions:
        return "document_vs_metric" if definitions.get("data") else "document_vs_term"
    key = item["id"]
    for prefix, name in (
        ("metric:", "calculation"),
        ("definition_pair:", "same_name"),
        ("exclusion:", "exclusion"),
        ("exclusion_scope:", "exclusion"),
        ("identity:", "identity"),
        ("no_value:", "no_value"),
        ("change:", "prepared_change"),
    ):
        if key.startswith(prefix):
            return name
    return "other"


def origin(item: dict[str, Any]) -> Origin:
    """Where the card came from: a document's definition, a person's prepared change, or
    the analysis of the data."""
    if item.get("definitions"):
        return "document"
    if item.get("kind") == "pending" or item["id"].startswith("change:"):
        return "person"
    return "analysis"


def section(item: dict[str, Any]) -> Section:
    """Where the card waits (module docstring)."""
    if item.get("blocked"):
        return "now"
    kind = category(item)
    if kind == "document_vs_metric":
        return "in_flow"
    terms = (item.get("definitions") or {}).get("terms") or []
    if kind == "document_vs_term" and terms and all(t["from"] == "source" for t in terms):
        return "quiet"
    return "now"


def placed(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each card with its category, origin and section."""
    return [
        {**item, "category": category(item), "origin": origin(item), "section": section(item)}
        for item in items
    ]


def section_counts(items: Iterable[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """The cards not deferred by origin and section: the review's summary line."""
    counts: dict[str, dict[str, int]] = {}
    for item in items:
        if item.get("state") == "deferred":
            continue
        by = counts.setdefault(item.get("origin") or origin(item), dict.fromkeys(SECTIONS, 0))
        by[item.get("section") or section(item)] += 1
    return counts


def document_digest(
    definitions: Sequence[DocumentDefinition],
    rules: int,
    kept: Sequence[DocumentDefinition],
    cards: Iterable[dict[str, Any]],
) -> dict[str, int]:
    """What one document's analysis made, as its summary says it: the definitions it
    states (`definitions`) and its rules of no word (`rules`); of those kept for questions
    (`kept`), the other names of the data's figures (equivalent) and the lists of figures
    (members); and of the cards holding its definitions, how many wait in each section."""
    placed_cards = [c for c in cards if c.get("state") != "deferred"]
    return {
        "definitions": len(definitions),
        "rules": rules,
        "other_names": sum(bool(d.equivalent) for d in kept),
        "lists": sum(bool(d.members) for d in kept),
        "formulas": sum(bool(getattr(d, "named", None)) for d in kept),
        **{s: sum((c.get("section") or section(c)) == s for c in placed_cards) for s in SECTIONS},
    }
