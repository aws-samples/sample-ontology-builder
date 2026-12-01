"""A document analysis's words in the project's other languages, prepared with it.

An analysis is written in the project's base language: its summary, what its statements
say (a word and its text), the classes and relation types it proposes (a label and a
description). Their words in each other language of the project are forms of the same
item (core.knowledge.forms: TextForm, its `basis` the digest of the base words), written
by the knowledge's translator (core.knowledge.translate) when the analysis is published,
and kept on the analysis: every screen and the document's graph read them from there, no
model asked when one is shown. Nothing else is a form's: ids, the entities' names, quotes
and where they are, the relations and their status stay the analysis's own, once.

Its other words are prepared the same way, each one text (kind `document_text`, kept in
`document_texts` by an id): its overview (the document's type, its purpose, each topic and
finding), each relation's label, each attribute's name (once, however many entities have
it), and its pages' readings (each page's type, purpose, summary, key information and
uncertainties), whose words the segments hold and the analysis keeps beside (`page_words`,
written when it is published: page_words). A value, a quote stays as written; a named
thing's name stays the analysis's own, its words in another language (`entity/<id>/name`)
shown beside it, never in its place.

A form is taken only for the words it was written for (forms.taking: a late answer for
words changed since is dropped). A language some item still misses a form in is
`preparing` (PreparedTexts): shown so, never as if the base words were that language's.
"""

from collections.abc import Iterable, Sequence
from typing import Any

from core.documents.model import DocumentAnalysis, PageAnalysis, PreparedTexts
from core.knowledge.forms import Generated, Item, TextKind, gaps, taking
from core.knowledge.model import TextForm


def page_words(pages: Iterable[tuple[int, PageAnalysis | None]]) -> dict[str, str]:
    """The words of each page's reading by text id: its type, purpose and summary, and
    each item of its key information and uncertainties."""
    found: dict[str, str] = {}
    for index, page in pages:
        if page is None:
            continue
        for field in ("document_type", "purpose", "summary"):
            if text := getattr(page, field).strip():
                found[f"page/{index}/{field}"] = text
        for field, said in (("key", page.key_information), ("doubt", page.uncertainties)):
            for n, text in enumerate(said):
                if text.strip():
                    found[f"page/{index}/{field}/{n}"] = text.strip()
    return found


def document_words(analysis: DocumentAnalysis) -> dict[str, tuple[str, str]]:
    """Its other words by text id: each one's text, and what it is (for the translator)."""
    found: dict[str, tuple[str, str]] = {}
    overview = analysis.overview
    if overview is not None:
        if overview.document_type.strip():
            found["overview/type"] = (overview.document_type.strip(), "the document's type")
        if overview.purpose.strip():
            found["overview/purpose"] = (overview.purpose.strip(), "the document's purpose")
        for n, topic in enumerate(overview.topics):
            if topic.strip():
                found[f"overview/topic/{n}"] = (topic.strip(), "a topic of the document")
        for n, finding in enumerate(overview.findings):
            if finding.text.strip():
                found[f"overview/finding/{n}"] = (finding.text.strip(), "a finding of the document")
    for r in analysis.relations:
        if r.label.strip():
            found[f"relation/{r.id}"] = (r.label.strip(), "a relation between two named things")
    for e in analysis.entities:
        # Its name as a reader in another language reads it, shown beside the name as the
        # document wrote it (the name itself is never changed: what it is matched and found
        # by). A code, a number, a person's or a place's own name comes back as written.
        if e.name.strip():
            found[f"entity/{e.id}/name"] = (
                e.name.strip(),
                "the name of a thing the document names, for a reader in another language "
                "(a business word translated; a code, a number, a person's, a place's or an "
                "organization's own name kept exactly as written)",
            )
        for a in e.attributes:
            if a.name.strip():
                found.setdefault(
                    f"attribute/{a.name.strip()}", (a.name.strip(), "a property's name")
                )
    for id_, text in analysis.page_words.items():
        found[id_] = (text, "a page's reading")
    return found


def items(analysis: DocumentAnalysis) -> list[Item]:
    """Every item of the analysis that has words, with its forms: the summary, each
    statement (its term as a label, its text as a description), each proposed class
    (a concept's words) and relation type, and its other words (document_words)."""
    found = []
    if analysis.summary.strip():
        found.append(Item("summary", "summary", "", analysis.summary, (), analysis.summary_i18n))
    for s in analysis.statements:
        found.append(Item("statement", s.id, s.term, s.text, (), s.i18n))
    for c in analysis.class_proposals:
        found.append(Item("concept", c.name, c.label, c.description, (), c.i18n))
    for r in analysis.relation_proposals:
        found.append(Item("relation_type", r.name, r.label, "", (), r.i18n))
    for id_, (text, about) in document_words(analysis).items():
        found.append(
            Item("document_text", id_, "", text, (), analysis.document_texts.get(id_, {}), about)
        )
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
    update["document_texts"] = {
        id_: forms
        for (kind, id_) in by_key
        if kind == "document_text" and (forms := of("document_text", id_))
    }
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

    said = {
        k: v
        for k, v in analysis.items()
        if k not in {"summary_i18n", "texts", "page_words", "document_texts"}
    }
    for field in ("statements", "class_proposals", "relation_proposals"):
        if isinstance(said.get(field), list):
            said[field] = [
                {k: v for k, v in item.items() if k != "i18n"} if isinstance(item, dict) else item
                for item in said[field]
            ]
    return fingerprint(said)


def pins(analysis: dict[str, Any], revision: str | None) -> bool:
    """Whether a citation's pinned `revision` is this analysis: its meaning_revision, or
    the whole-JSON digest a release before pinned by (a turn pinned then and resumed
    after an upgrade, nothing changed since, is the same analysis)."""
    from core.knowledge.proposal_identity import fingerprint

    if not revision:
        return False
    return revision in {meaning_revision(analysis), fingerprint(analysis)}
