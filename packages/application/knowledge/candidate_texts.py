"""A proposal's words in the project's other languages, prepared when it is registered and
kept beside it in the registry: what the review list and detail show in the reader's
language, read as they are, no model asked.

A candidate (ExpansionModel: its records refuse a field they do not know, so a release
before reads them unchanged) holds nothing of this. Its words are kept apart, under
DISPLAY_TEXT#{id} of its candidate and of its case: the forms (TextForm, language ->
label, description, synonyms) and the digest of the base words they were written for
(core.knowledge.forms.basis). A form for other words than the proposal's is never taken
(a late answer for words changed since is fenced out); a language already prepared for
the same words is kept, only those missing are written; nothing here makes a candidate,
moves a case or changes what was decided.
"""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from application.knowledge.expansion_store import ExpansionConflict, ExpansionRepository
from core.knowledge.forms import Item, TextKind, basis, gaps
from core.knowledge.model import STORED, TextForm

KEY = "DISPLAY_TEXT#"
# Writes tried over one written meanwhile.
TRIES = 6


class StoredTexts(BaseModel):
    """The words of one proposal (or its case) in other languages, for the base words of
    `basis`."""

    basis: str
    forms: dict[str, TextForm] = {}


def words_of(value: Mapping[str, Any]) -> tuple[str, str, tuple[str, ...]]:
    """A proposal's base words, from its change as stored (a term's: the term and its
    meaning; a metric's definition, a concept's or a relation type's: label, description,
    synonyms)."""
    nested = value.get("term", value.get("relation", value.get("definition")))
    body = nested if isinstance(nested, dict) else value
    if "term" in body and "meaning" in body:
        return str(body["term"]), str(body["meaning"]), tuple(body.get("synonyms") or ())
    return (
        str(body.get("label") or ""),
        str(body.get("description") or ""),
        tuple(body.get("synonyms") or ()),
    )


def kind_of(value: Mapping[str, Any]) -> TextKind:
    """The translator's kind of a proposal's words (its prompt's item kind)."""
    return {
        "term.add": "term",
        "metric.add": "metric",
        "concept.add": "concept",
        "relation_type.add": "relation_type",
    }.get(str(value.get("kind", "")), "term")  # type: ignore[return-value]


def item(id_: str, value: Mapping[str, Any], held: StoredTexts | None = None) -> Item:
    """A proposal's words as an item of the translator, with the forms held for them."""
    label, description, synonyms = words_of(value)
    now = basis(label, description, synonyms)
    forms = dict(held.forms) if held is not None and held.basis == now else {}
    return Item(kind_of(value), id_, label, description, synonyms, forms)


def read(records: ExpansionRepository, project: str, ids: Iterable[str]) -> dict[str, StoredTexts]:
    found = {}
    for id_ in dict.fromkeys(ids):
        row = records.get(project, KEY + id_)
        if row is not None:
            found[id_] = StoredTexts.model_validate(row.data, context=STORED)
    return found


def put(
    records: ExpansionRepository,
    project: str,
    id_: str,
    words_basis: str,
    forms: Mapping[str, TextForm],
) -> bool:
    """`forms` kept for `id_` whose base words digest `words_basis`: each written for those
    words (its own basis) and in a language not held for them yet. Held forms for other
    words are replaced. Whether anything was written."""
    fitting = {lang: f for lang, f in forms.items() if f.basis == words_basis}
    for _ in range(TRIES):
        row = records.get(project, KEY + id_)
        held = StoredTexts.model_validate(row.data, context=STORED) if row is not None else None
        kept = dict(held.forms) if held is not None and held.basis == words_basis else {}
        merged = {**fitting, **kept}
        if held is not None and held.basis == words_basis and merged == held.forms:
            return False
        if not merged and held is None:
            return False
        body = StoredTexts(basis=words_basis, forms=merged).model_dump(mode="json")
        try:
            records.transact(project, {KEY + id_: row.revision if row else None}, {KEY + id_: body})
            return True
        except ExpansionConflict:
            continue
    raise ExpansionConflict("A proposal's texts are being written; retry")


def view(
    stored: StoredTexts | None, words: tuple[str, str, Sequence[str]], languages: Sequence[str]
) -> dict[str, Any]:
    """What a screen reads of a proposal's words: its base language, each other language's
    form held for its words now, and which languages are ready or still preparing."""
    label, description, synonyms = words
    now = basis(label, description, synonyms)
    forms = dict(stored.forms) if stored is not None and stored.basis == now else {}
    base = languages[0] if languages else ""
    probe = Item("term", "", label, description, tuple(synonyms), forms)
    short = {lang for _, lang in gaps([probe], languages, base)}
    return {
        "base": base,
        "forms": {lang: form.model_dump(mode="json") for lang, form in forms.items()},
        "languages": {
            lang: "preparing" if lang in short else "ready"
            for lang in dict.fromkeys(languages)
            if lang != base
        },
    }


class CandidateTexts:
    """Prepares the words of the proposals an analysis registers (application.knowledge.
    expansion_intake): each one's forms in the project's other languages, those the
    knowledge holds for the same words reused (an item of the same kind whose words digest
    the same), the rest asked of the translator (display_texts.TextPreparer), kept beside
    each candidate (put)."""

    def __init__(self, preparer: Any, languages: Any) -> None:
        self.preparer = preparer
        self.languages = languages

    def prepare(
        self,
        records: ExpansionRepository,
        project: str,
        proposals: Sequence[tuple[str, Mapping[str, Any]]],
        known: Any = None,
    ) -> int:
        """Each (candidate id, its change as stored)'s missing forms written; `known`: the
        knowledge in use, whose forms of the same words are reused. How many written."""
        from core.knowledge.forms import items as snapshot_items
        from core.knowledge.forms import taking

        languages = tuple(self.languages(project))
        if len(languages) < 2 or not proposals:
            return 0
        base = languages[0]
        reuse: dict[tuple[str, str], dict[str, TextForm]] = {}
        if known is not None:
            for found in snapshot_items(known):
                for lang, form in found.forms.items():
                    if form.basis == found.basis:
                        reuse.setdefault((found.kind, found.basis), {}).setdefault(lang, form)
        held = read(records, project, [id_ for id_, _ in proposals])
        wanted = []
        for id_, value in proposals:
            it = item(id_, value, held.get(id_))
            forms = {**reuse.get((it.kind, it.basis), {}), **it.forms}
            wanted.append(Item(it.kind, it.id, it.label, it.description, it.synonyms, forms))
        todo = gaps(wanted, languages, base)
        said = self.preparer(todo, base) if todo else None
        written = 0
        for it in wanted:
            forms = dict(it.forms)
            if said is not None:
                mine = [g for g in said.forms if (g.kind, g.id) == (it.kind, it.id)]
                forms, _ = taking(it, forms, mine, base)
            written += put(records, project, it.id, it.basis, forms)
        return written
