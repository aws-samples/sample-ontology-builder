"""The evidence of a definition, kept beside immutable knowledge versions.

Source availability is deliberately not cached in this manifest: removing a document
or excluding it from a collection changes today's support, including for old versions.
An editor approving a document proposal is not its author.
"""

import hashlib
import json
from collections.abc import Callable, Iterable
from typing import Literal

from pydantic import BaseModel, Field

from application.artifacts import ArtifactNotFound, ArtifactStore
from application.knowledge.change_store import ChangeSet
from core.knowledge import wording
from core.knowledge.document_definitions import documents_in
from core.knowledge.edit import Change, apply_changes
from core.knowledge.model import KnowledgeSnapshot
from core.query.firewall import DOCUMENT_LINKS


class Support(BaseModel):
    meaning: str
    ownership: Literal["document", "person", "unknown"] = "unknown"
    references: list[str] = Field(default_factory=list)
    decided_by: str = ""
    decision: str = ""
    reason: str = ""


class EvidenceLedger(BaseModel):
    format: Literal[1] = 1
    project_id: str
    version: int
    definitions: dict[str, Support] = Field(default_factory=dict)
    # Missing old records must not turn into an assertion of personal authorship.
    complete: bool = True
    # Whose each text of the version's items is that a document put there, whoever defined
    # the item (core.knowledge.wording). None: not kept, by a release before it was (or one
    # that wrote the ledger again since): which texts are a document's is then not known,
    # and is not the same as none being (words_of, evidence_review.EvidenceReview.kept).
    words: wording.Words | None = None


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def meanings(snapshot: KnowledgeSnapshot) -> dict[str, str]:
    """Identity of the definition, excluding spelling, translations and derived checks."""
    found = {}
    for term in snapshot.terms:
        found[f"term:{term.term.strip().casefold()}"] = digest(
            [
                term.meaning.strip(),
                sorted(r.model_dump_json() for r in term.refers),
                term.default_scope,
                # A default filter only where set: the digest of every other term is the
                # one stored before default filters existed.
                *(["default_filter"] if term.default_filter else []),
            ]
        )
    for concept in snapshot.concepts:
        found[f"concept:{concept.name}"] = digest(concept.description.strip())
    for relation in snapshot.relation_types:
        found[f"relation_type:{relation.name}"] = digest(
            [relation.description.strip(), relation.domain, relation.range]
        )
    for metric in snapshot.metrics:
        found[f"metric:{metric.id}"] = digest(
            metric.model_dump(
                include={
                    "table",
                    "aggregation",
                    "target_column",
                    "filters",
                    "time_column",
                    "divide_by",
                },
                mode="json",
            )
        )
    return found


def key(project: str, version: int) -> str:
    return f"projects/{project}/knowledge/v{version:04d}/evidence.json"


def read(artifacts: ArtifactStore, project: str, version: int) -> EvidenceLedger | None:
    try:
        ledger = EvidenceLedger.model_validate_json(artifacts.get_json(key(project, version)))
    except ArtifactNotFound:
        return None
    if (ledger.project_id, ledger.version) != (project, version):
        raise ValueError("근거 기록의 프로젝트 또는 지식 버전이 맞지 않습니다.")
    return ledger


def says_whose(artifacts: ArtifactStore, project: str, version: int) -> bool:
    """Whether a version says which documents gave each of its texts: one that a release
    before this published does not."""
    ledger = read(artifacts, project, version)
    return ledger is not None and ledger.words is not None


def counted(ledger: EvidenceLedger | None, snapshot: KnowledgeSnapshot) -> tuple[int, int]:
    """How many texts a version says are in some document's words, and how many of these are of
    documents that nothing names: whoever is kept to part of the data reads none of those,
    whatever they were granted."""
    unnamed = {*wording.UNKNOWN[0], DOCUMENT_LINKS, f"document:{DOCUMENT_LINKS}"}
    words = wording.spoken((ledger.words if ledger is not None else None) or {}, snapshot)
    texts = [ways for item in words.values() for ways in item.values() if ways]
    return len(texts), sum(not any(unnamed.isdisjoint(way) for way in ways) for ways in texts)


def persons(ledger: EvidenceLedger | None) -> frozenset[str]:
    """The items a person has defined, whatever source they were first taken from and still
    name (core.query.firewall.visible: whose the words in them are says the rest)."""
    definitions = ledger.definitions if ledger is not None else {}
    return frozenset(t for t, support in definitions.items() if support.ownership == "person")


def _taken_from(source: str) -> bool:
    """Whether where an item says it was first defined is a document, or several together."""
    return source.startswith(("document:", "collection:")) or source == DOCUMENT_LINKS


def words_of(
    ledger: EvidenceLedger | None,
    snapshot: KnowledgeSnapshot,
    recounted: wording.Words | None = None,
) -> wording.Words:
    """Whose the texts of a version's items are (EvidenceLedger.words). Of one that keeps
    none, what its changes say (`recounted`; not read: each text one wrote is a document's
    nobody can name), and what the items and the ledger say of themselves: a definition said
    to be a document's is in that document's words, and in nobody's to read where none is
    named."""
    if ledger is not None and ledger.words is not None:
        return ledger.words
    found = dict(recounted if recounted is not None else wording.unrecorded(snapshot))
    definitions = ledger.definitions if ledger is not None else {}
    stated: dict[str, wording.Ways] = {}
    for kind, items in (
        ("term", snapshot.terms),
        ("concept", snapshot.concepts),
        ("relation_type", snapshot.relation_types),
        ("individual", snapshot.individuals),
    ):
        for item in items:
            target = wording.target_of(kind, item.term if kind == "term" else item.name)
            defined = definitions.get(target)
            if _taken_from(item.source) and (defined is None or defined.ownership != "person"):
                stated[target] = [[item.source.partition("#")[0]]]
    for term in snapshot.terms:
        if documents := documents_in(term):
            stated[wording.target_of("term", term.term)] = [documents]
    for target, support in definitions.items():
        if support.ownership != "person":
            named = [
                [reference.partition("#")[0]]
                for reference in support.references
                if reference.startswith(("document:", "collection:"))
            ]
            stated[target] = wording.either(named, []) or wording.UNKNOWN
    for target, kind, item in wording.items(snapshot) if stated else ():
        if target not in stated:
            continue
        texts = dict(found.get(target, {}))
        for field, said in wording.said(kind, item).items():
            for text in said:
                # Another text of the item may be another document's, as its change says.
                if text not in texts or field in wording.DEFINING.get(kind, ()):
                    texts[text] = stated[target]
        found[target] = texts
    return found


def carry(
    previous: EvidenceLedger | None,
    snapshot: KnowledgeSnapshot,
    before: KnowledgeSnapshot | None = None,
    *,
    made: bool = False,
) -> EvidenceLedger:
    """The evidence as it is of `snapshot`. `previous` None: there is none, and nothing tells
    whose its words are. `before`: the knowledge `snapshot` was made from, where it may say a
    document's words on another item than it did, `made` by programs alone or by the changes
    of `previous` (wording.followed)."""
    values = meanings(snapshot)
    words = previous.words if previous else None
    if words and before is not None:
        words = wording.followed(words, wording.standing(before), snapshot, made=made)
    definitions = {
        target: value.model_copy(deep=True)
        for target, value in (previous.definitions.items() if previous else ())
        if values.get(target) == value.meaning
    }
    # A legacy source string is a useful association, but cannot prove that nobody
    # subsequently wrote a personal definition while retaining that string.
    for kind, items in (
        ("term", snapshot.terms),
        ("concept", snapshot.concepts),
        ("relation_type", snapshot.relation_types),
    ):
        for item in items:
            name = item.term.strip().casefold() if kind == "term" else item.name
            target = f"{kind}:{name}"
            if target not in definitions and item.source.startswith(("document:", "collection:")):
                definitions[target] = Support(
                    meaning=values[target], references=[item.source], ownership="unknown"
                )
    return EvidenceLedger(
        project_id=snapshot.project_id,
        version=snapshot.version,
        definitions=definitions,
        complete=(previous.complete if previous else True)
        and all(value.ownership != "unknown" for value in definitions.values()),
        words=words,
    )


def target_of(change: Change) -> str | None:
    kind = change.kind
    if kind == "term.add":
        return f"term:{change.term.term.strip().casefold()}"
    if kind.startswith("term."):
        return f"term:{change.term.strip().casefold()}"
    if kind == "concept.add":
        return f"concept:{change.name}"
    if kind.startswith("concept.") and hasattr(change, "concept"):
        return f"concept:{change.concept}"
    if kind == "relation_type.add":
        return f"relation_type:{change.relation.name}"
    if kind.startswith("relation_type.") and hasattr(change, "name"):
        return f"relation_type:{change.name}"
    if kind == "metric.add":
        return f"metric:{change.table}.{change.name}"
    if kind.startswith("metric.") or kind == "proposal.accept":
        return f"metric:{change.metric}"
    return None


def defines(change: Change) -> bool:
    """A label or synonym edit alone does not make a document's definition personal."""
    if change.kind in ("term.add", "concept.add", "relation_type.add", "metric.add"):
        return True
    if change.kind == "term.update":
        return change.meaning is not None
    if change.kind == "metric.update":
        return (
            any(
                getattr(change, field) is not None
                for field in ("aggregation", "target_column", "filters", "time_column", "divide_by")
            )
            or change.clear_target
            or change.clear_time
            or change.clear_divide_by
        )
    return False


def declares(change: Change, snapshot: KnowledgeSnapshot) -> bool:
    """Whether the recorded edit actually describes the version's final definition.

    Old batches could contain superseded edits and no-op concept additions. Neither
    supplies provenance for the different value that the version ultimately kept.
    """
    if change.kind in ("term.add", "term.update"):
        name = change.term.term if change.kind == "term.add" else change.term
        term = next((t for t in snapshot.terms if t.term.casefold() == name.casefold()), None)
        if term is None:
            return False
        if change.kind == "term.add":
            return (
                term.meaning.strip() == change.term.meaning.strip()
                and sorted(r.model_dump_json() for r in term.refers)
                == sorted(r.model_dump_json() for r in change.term.refers)
                and term.default_scope == change.term.default_scope
                and term.default_filter == change.term.default_filter
            )
        return (
            change.meaning is not None
            and term.meaning.strip() == change.meaning.strip()
            and (change.refers is None or term.refers == change.refers)
            and (change.default_scope is None or term.default_scope == change.default_scope)
            and (change.default_filter is None or term.default_filter == change.default_filter)
        )
    if change.kind == "concept.add":
        return any(
            c.name == change.name and c.description.strip() == change.description.strip()
            for c in snapshot.concepts
        )
    if change.kind == "relation_type.add":
        relation = change.relation
        return any(
            r.name == relation.name
            and (r.domain, r.range, r.description.strip())
            == (relation.domain, relation.range, relation.description.strip())
            for r in snapshot.relation_types
        )
    if change.kind in ("metric.add", "metric.update"):
        id = f"{change.table}.{change.name}" if change.kind == "metric.add" else change.metric
        metric = next((m for m in snapshot.metrics if m.id == id), None)
        if metric is None:
            return False
        if change.kind == "metric.add":
            values = change.definition.model_dump(exclude={"label", "description", "synonyms"})
        else:
            values = {
                k: v
                for k, v in change.model_dump().items()
                if k in ("aggregation", "target_column", "filters", "time_column", "divide_by")
                and v is not None
            }
            for flag, field in (
                (change.clear_target, "target_column"),
                (change.clear_time, "time_column"),
                (change.clear_divide_by, "divide_by"),
            ):
                if flag:
                    values[field] = None
        actual = metric.model_dump()
        return all(actual.get(k) == v for k, v in values.items())
    return False


def references(change_set: ChangeSet, index: int) -> list[str]:
    refs = change_set.evidence_by_change.get(index)
    if refs is None:
        refs = change_set.evidence if len(change_set.changes) == 1 else []
    refs = [r for r in refs if r.startswith("document:")]
    change = change_set.changes[index]
    source = (
        change.term.source
        if change.kind == "term.add"
        else change.relation.source
        if change.kind == "relation_type.add"
        else getattr(change, "source", "")
    )
    if not refs and source.startswith("document:"):
        refs = [source]
    if not refs and change_set.origin.startswith("document:"):
        refs = [change_set.origin]
    return list(dict.fromkeys(refs))


def written_in(change_set: ChangeSet, index: int) -> wording.Ways:
    """The documents a change may be written in the words of, as the ways to have read it
    (wording.Ways); none of one a person wrote. Any of those stating it is enough; of those
    its words were put together from (a word kept of a question asked back, what several
    documents name together, an assistant that had read them), all."""
    change = change_set.changes[index]
    source = (
        change.relation.source
        if change.kind == "relation_type.add"
        else change.individual.source
        if change.kind == "individual.add"
        else change.term.source
        if change.kind == "term.add"
        else getattr(change, "source", "")
    )
    taken = [text.partition("#")[0] for text in (source, change_set.origin)]
    ways = wording.either([[r.partition("#")[0]] for r in references(change_set, index)], [])
    if DOCUMENT_LINKS in taken:
        ways = [sorted({named for way in ways for named in way})] if ways else [[DOCUMENT_LINKS]]
    elif not ways:
        for text in taken:
            kind, _, named = text.partition(":")
            if kind == "source-mapping":  # a document's node bound to the data
                ways = [[f"document:{named.partition(':')[0]}"]]
            elif kind in ("document", "collection"):
                ways = [[text]]
            if ways:
                break
    if not ways and change.kind == "term.add" and (kept := documents_in(change.term)):
        ways = [kept]
    if not ways and any(
        said.startswith("document-kind:") for said in change_set.evidence_by_change.get(index, [])
    ):
        ways = wording.UNKNOWN  # of the kinds every document speaks of (core.knowledge.hierarchy)
    if not ways and (read := change_set.documents_read()):
        ways = [sorted(set(read))]
    return ways


def sources_in(change_set: ChangeSet) -> set[str]:
    """Every document (or collection) any of a change set's words may be of."""
    return {
        source
        for index in range(len(change_set.changes))
        for way in written_in(change_set, index)
        for source in way
    }


def apply(
    ledger: EvidenceLedger,
    before: KnowledgeSnapshot,
    sets: Iterable[ChangeSet],
    user: str,
    waiting: Callable[[], wording.Stated] = list,
) -> EvidenceLedger:
    """The evidence once `sets` are made to `before`. `waiting`: what the changes that wait
    for review say in a document's words (evidence_review.EvidenceReview.waiting), read where
    a person's change writes a sentence that may be one of theirs."""
    current = before
    result = carry(ledger, before)
    made: list[tuple[Change, wording.Ways]] = []
    for change_set in sets:
        document_derived = change_set.origin.startswith(("document:", "collection:"))
        for index, change in enumerate(change_set.changes):
            from core.knowledge.identifier_references import current_change

            change = current_change(current, change)
            made.append((change, written_in(change_set, index)))
            after = apply_changes(current, [change])
            old_values, values = meanings(current), meanings(after)
            result = carry(result, after)
            target = target_of(change)
            if target and target in values and defines(change):
                # A full editor form repeats unchanged fields. Only an actual
                # definition change establishes authorship; retain is explicit.
                matches = declares(change, after) and (
                    document_derived or old_values.get(target) != values[target]
                )
                if matches:
                    refs = references(change_set, index) if document_derived else []
                    prior = (
                        result.definitions.get(target)
                        if old_values.get(target) == values[target]
                        else None
                    )
                    personal = not document_derived or bool(prior and prior.ownership == "person")
                    result.definitions[target] = Support(
                        meaning=values[target],
                        ownership=(
                            "person"
                            if personal
                            else "document"
                            if change_set.evidence_complete
                            else "unknown"
                        ),
                        references=list(
                            dict.fromkeys([*(prior.references if prior else []), *refs])
                        ),
                        decided_by=(
                            prior.decided_by if personal and document_derived and prior else user
                        ),
                        decision=(
                            prior.decision
                            if personal and document_derived and prior
                            else change_set.id
                        ),
                        reason=prior.reason if personal and document_derived and prior else "",
                    )
            current = after
    words = words_of(ledger, before)
    result.words = wording.heard(
        words,
        wording.standing(before),
        made,
        lambda: wording.said_by_documents(words, before, waiting()),
    )
    return result
