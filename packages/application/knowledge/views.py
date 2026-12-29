"""A stored version of the knowledge as one person may see it: the one way it is read for
anyone, on every screen, by the API and MCP, and by the question a person asks.

What a member kept to part of the data may read is said by two permissions, and neither
says anything of the other: the tables, columns and rows of their scope, and the documents
an owner granted them (application.projects.document_access). A definition a document
states is kept from those who may not read the document, whatever tables it is about, and
so is what it became once approved: the term, the figure defined as it says, the kind of
thing it introduced. The version's evidence says whose each of an item's words is
(evidence.words_of): a document's name for a column, or its sentence in a figure a person has
since corrected, is the document's whoever the item is by; what a person wrote in its place is
theirs, whatever the item still names as its source (evidence.persons).
"""

from collections.abc import Iterable

from application.artifacts import ArtifactStore
from application.knowledge import evidence
from core.knowledge.document_definitions import (
    DocumentDefinition,
    adopted,
    as_shown,
    documents_in,
)
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.knowledge.wording import Words, items, spoken, target_of, unread, without
from core.query.firewall import EVERYTHING, DataScope, visible


def view_of(
    artifacts: ArtifactStore,
    whole: KnowledgeSnapshot,
    scope: DataScope,
    *,
    asking: bool = False,
) -> KnowledgeSnapshot:
    """`whole`, a version's knowledge as it is stored, as a person of `scope` may see it.
    Its evidence is read for a person kept to part of the data alone: one of all of it reads
    every document. Evidence that cannot be read is no leave to show what it would say:
    the read fails, and with it what was asked. `asking`: to compute a question by, with how the
    definitions adopted from documents are computed, for who asks to hold to what the person may
    read of them (document_definitions.held_in_view); else none of that is in it (as_shown)."""
    if scope == EVERYTHING:
        return whole
    kept = evidence.read(artifacts, whole.project_id, whole.version)
    words, own = evidence.words_of(kept, whole), evidence.persons(kept)
    view = visible(whole, scope, words=words, own=own, for_display=not asking)
    return view if asking else as_shown(_identities_told(view))


def _identities_told(view: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """The view without what says who a row is by an identifier its person may not see: only a
    question of theirs is held to it (row_identity.withheld)."""

    def told(table: TableKnowledge) -> TableKnowledge:
        kept = [i for i in table.row_identities if i.instead]
        same = len(kept) == len(table.row_identities)
        return table if same else table.model_copy(update={"row_identities": kept})

    return view.model_copy(update={"tables": [told(t) for t in view.tables]})


def words_in(artifacts: ArtifactStore, whole: KnowledgeSnapshot, scope: DataScope) -> Words:
    """Whose each text `view_of` shows a person of `scope` is that is a document's, by the
    documents they may read: what a model given that view of it has read (wording.read_in). A
    text that is not theirs to read is not told of either."""
    kept = evidence.read(artifacts, whole.project_id, whole.version)
    words = spoken(evidence.words_of(kept, whole), whole)
    if scope == EVERYTHING:
        return words
    return {
        target: {
            text: theirs
            for text, ways in texts.items()
            if (theirs := [way for way in ways if all(map(scope.reads_source, way))])
        }
        for target, texts in words.items()
    }


def spoken_of(
    artifacts: ArtifactStore,
    whole: KnowledgeSnapshot,
    held: Iterable[DocumentDefinition],
    scope: DataScope,
) -> bool:
    """Whether anything `whole` says, or one of the documents' definitions `held` beside it,
    or what is computed of one, is in the words of a document a person of `scope` may not read:
    what `view_of` leaves out for its documents. Read of an answer made with more of them than
    its reader has."""
    if scope == EVERYTHING:
        return False
    ledger = evidence.read(artifacts, whole.project_id, whole.version)
    words, own = evidence.words_of(ledger, whole), evidence.persons(ledger)
    sources = [
        *((target_of("term", t.term), t.source) for t in whole.terms),
        *((target_of("concept", c.name), c.source) for c in whole.concepts),
        *((target_of("relation_type", r.name), r.source) for r in whole.relation_types),
        *((target_of("individual", i.name), i.source) for i in whole.individuals),
    ]
    held = list(held)
    computed = [d.calculation for d in [*held, *adopted(whole)]]
    documents = {
        *(f"document:{d.document_id}" for d in held),
        *(document for term in whole.terms for document in documents_in(term)),
        *(f"document:{at}" for read in computed if read is not None for at in read.told_by),
    }
    return (
        any(target not in own and not scope.reads_source(source) for target, source in sources)
        or any(not scope.reads_source(document) for document in documents)
        or any(
            without(kind, item, unread(words, target, scope.reads_source)) is not item
            for target, kind, item in items(whole)
            if target in words
        )
    )
