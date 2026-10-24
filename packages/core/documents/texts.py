"""A document analysis's words in the project's other languages, prepared with it.

An analysis is written in the project's base language: its summary, what its statements
say (a word and its text), the classes and relation types it proposes (a label and a
description). Their words in each other language of the project are forms of the same
item (core.knowledge.forms: TextForm, its `basis` the digest of the base words), written
by the knowledge's translator (core.knowledge.translate) when the analysis is published,
and kept on the analysis: every screen and the document's graph read them from there, no
model asked when one is shown. Nothing else is a form's: ids, the entities' names, quotes
and where they are, the relations and their status stay the analysis's own, once.

A form is taken only for the words it was written for (forms.taking: a late answer for
words changed since is dropped). A language some item still misses a form in is
`preparing` (PreparedTexts): shown so, never as if the base words were that language's.
"""

from collections.abc import Iterable, Sequence
from typing import Any

from core.documents.model import DocumentAnalysis, PreparedTexts
from core.knowledge.forms import Generated, Item, TextKind, gaps, taking
from core.knowledge.model import TextForm


def items(analysis: DocumentAnalysis) -> list[Item]:
    """Every item of the analysis that has words, with its forms: the summary, each
    statement (its term as a label, its text as a description), each proposed class
    (a concept's words) and relation type."""
    found = []
    if analysis.summary.strip():
        found.append(Item("summary", "summary", "", analysis.summary, (), analysis.summary_i18n))
    for s in analysis.statements:
        found.append(Item("statement", s.id, s.term, s.text, (), s.i18n))
    for c in analysis.class_proposals:
        found.append(Item("concept", c.name, c.label, c.description, (), c.i18n))
    for r in analysis.relation_proposals:
        found.append(Item("relation_type", r.name, r.label, "", (), r.i18n))
    return found


def missing(analysis: DocumentAnalysis, languages: Sequence[str]) -> list[tuple[Item, str]]:
    """Each item and language of `languages` (its first the base) it has no form for that
    fits its words."""
    return gaps(items(analysis), languages, languages[0]) if languages else []


def readiness(analysis: DocumentAnalysis, languages: Sequence[str]) -> PreparedTexts | None:
    """Which of `languages` (the base first) every item has its words in."""
    if not languages:
        return None
    short = {lang for _, lang in missing(analysis, languages)}
    return PreparedTexts(
        base=languages[0],
        languages={
            lang: "preparing" if lang in short else "ready"
            for lang in dict.fromkeys(languages[1:])
            if lang != languages[0]
        },
    )


def reused(analysis: DocumentAnalysis, previous: DocumentAnalysis | None) -> DocumentAnalysis:
    """`analysis` with the forms `previous` (the document's analysis before) wrote for the
    same words: an item of the same kind whose base words digest the same takes the form
    of each language it has none fitting in. Nothing is asked again for words already
    prepared."""
    if previous is None:
        return analysis
    held: dict[tuple[TextKind, str], dict[str, TextForm]] = {}
    for item in items(previous):
        for lang, form in item.forms.items():
            if form.basis == item.basis:
                held.setdefault((item.kind, item.basis), {}).setdefault(lang, form)
    if not held:
        return analysis
    return _rebuilt(
        analysis,
        lambda item: {
            **{
                lang: form
                for lang, form in held.get((item.kind, item.basis), {}).items()
                if not _fits(item, lang)
            },
            **{lang: form for lang, form in item.forms.items() if _fits(item, lang)},
        },
    )


def with_generated(
    analysis: DocumentAnalysis, generated: Iterable[Generated], languages: Sequence[str]
) -> tuple[DocumentAnalysis, int]:
    """The analysis with the forms the model wrote that fit its items now, its readiness
    said again; and how many were dropped (an item gone, or its words changed since)."""
    by_item: dict[tuple[str, str], list[Generated]] = {}
    for g in generated:
        by_item.setdefault((g.kind, g.id), []).append(g)
    base = languages[0] if languages else ""
    taken = 0

    def rebuild(item: Item) -> dict[str, TextForm]:
        nonlocal taken
        forms, n = taking(item, dict(item.forms), by_item.get((item.kind, item.id), []), base)
        taken += n
        return forms

    written = _rebuilt(analysis, rebuild)
    written = written.model_copy(update={"texts": readiness(written, languages)})
    return written, sum(len(v) for v in by_item.values()) - taken


def _fits(item: Item, lang: str) -> bool:
    form = item.forms.get(lang)
    return form is not None and form.basis == item.basis


def _rebuilt(analysis: DocumentAnalysis, forms_of: Any) -> DocumentAnalysis:
    """The analysis with each item's forms as `forms_of(item)` says; nothing else of it
    changed."""
    by_key = {(i.kind, i.id): i for i in items(analysis)}

    def of(kind: TextKind, id_: str) -> dict[str, TextForm]:
        item = by_key.get((kind, id_))
        return dict(forms_of(item)) if item is not None else {}

    update: dict[str, Any] = {
        "statements": [
            s.model_copy(update={"i18n": of("statement", s.id)}) for s in analysis.statements
        ],
        "class_proposals": [
            c.model_copy(update={"i18n": of("concept", c.name)}) for c in analysis.class_proposals
        ],
        "relation_proposals": [
            r.model_copy(update={"i18n": of("relation_type", r.name)})
            for r in analysis.relation_proposals
        ],
    }
    if ("summary", "summary") in by_key:
        update["summary_i18n"] = of("summary", "summary")
    return analysis.model_copy(update=update)


def shown_texts(forms: dict[str, TextForm], field: str = "description") -> dict[str, str]:
    """A form's one field by language (a statement's text): what the graph and an answer's
    evidence carry beside the base words."""
    return {lang: text for lang, form in forms.items() if (text := getattr(form, field))}


def meaning_revision(analysis: dict[str, Any]) -> str:
    """The digest an agent's citation pins an analysis by (its JSON, as the API reads it or
    as it is stored), without its words in other languages: what it says and decided, the
    same however many languages it is shown in. Preparing its words (a retry, the
    backfill) writes no new analysis version and moves no pin; any other change does. An
    analysis with no words prepared digests as its whole JSON did."""
    from core.knowledge.proposal_identity import fingerprint

    said = {k: v for k, v in analysis.items() if k not in {"summary_i18n", "texts"}}
    for field in ("statements", "class_proposals", "relation_proposals"):
        if isinstance(said.get(field), list):
            said[field] = [
                {k: v for k, v in item.items() if k != "i18n"} if isinstance(item, dict) else item
                for item in said[field]
            ]
    return fingerprint(said)


def pins(analysis: dict[str, Any], revision: str | None) -> bool:
    """Whether a citation's pinned `revision` is this analysis: its meaning_revision, or
    the whole-JSON digest a release before pinned by (2b385c754 review #4: a turn pinned
    then and resumed after an upgrade, nothing changed since, is the same analysis)."""
    from core.knowledge.proposal_identity import fingerprint

    if not revision:
        return False
    return revision in {meaning_revision(analysis), fingerprint(analysis)}
