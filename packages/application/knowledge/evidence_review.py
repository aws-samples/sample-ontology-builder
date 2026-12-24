"""Resolve immutable provenance and today's availability of its document sources."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from application.artifacts import ArtifactStore
from application.documents.collection_store import CollectionRepository
from application.documents.document_store import (
    DocumentFiles,
    DocumentRepository,
    analysis_key,
    original_key,
)
from application.knowledge import evidence
from application.knowledge.change_store import ChangeRepository, ChangeSet
from application.knowledge.knowledge_store import (
    KnowledgeRepository,
    KnowledgeVersion,
    load_snapshot,
)
from core.knowledge import wording
from core.knowledge.edit import EditError, ProposalAccept, apply_changes
from core.knowledge.model import STORED, KnowledgeSnapshot

REFERENCE = re.compile(r"document:([^#]+)(?:#(?:analysis-(\d+)/)?segment-(\d+))?")


def _texts(told: tuple[str, wording.Said]) -> tuple[str, frozenset[str]]:
    """What a change wrote, to be found again by: its item, and the marks of its texts."""
    target, given = told
    return target, frozenset(mark for texts in given.values() for mark in texts)


class SourceState(BaseModel):
    reference: str
    document_id: str = ""
    name: str = ""
    analysis_version: int | None = None
    state: Literal["available", "withdrawn", "excluded", "missing", "unverified"]
    missing_part: Literal["original", "analysis"] | None = None


class DefinitionEvidence(BaseModel):
    target: str
    label: str
    definition: str
    ownership: Literal["document", "person", "unknown"]
    status: Literal["supported", "personal", "needs_review", "unverified"]
    available: int
    total: int
    # Stable while this definition and the missing sources stay the same.
    review_id: str
    question: str
    sources: list[SourceState]


class EvidenceReport(BaseModel):
    version: int
    source_revision: int
    complete: bool
    definitions: list[DefinitionEvidence]
    total: int
    next: int | None = None
    needs_review: int


class EvidenceUnavailable(ValueError):
    def __init__(
        self, change: str, index: int, sources: list[SourceState], *, incomplete: bool = False
    ) -> None:
        super().__init__(
            "전체 근거 기록을 확인할 수 없습니다. 제안을 다시 생성한 뒤 검토하세요."
            if incomplete
            else "이 변경을 뒷받침하는 원문을 확인할 수 없습니다. 근거를 다시 검토하세요."
        )
        self.change, self.index, self.sources = change, index, sources
        self.incomplete = incomplete


@dataclass
class EvidenceReview:
    knowledge: KnowledgeRepository
    artifacts: ArtifactStore
    changes: ChangeRepository
    documents: DocumentRepository
    collections: CollectionRepository
    files: DocumentFiles

    def definition_snapshot(self, version: KnowledgeVersion) -> KnowledgeSnapshot:
        """Read the definitions without constructing every warehouse column and sample."""
        raw = json.loads(self.artifacts.get_json(version.snapshot_key))
        if (raw["project_id"], raw["version"]) != (version.project_id, version.version):
            raise ValueError("근거를 확인할 지식의 프로젝트 또는 버전이 맞지 않습니다.")
        return KnowledgeSnapshot.model_validate(
            {
                **{k: raw[k] for k in ("project_id", "version", "created_at")},
                "analysis_runs": [],
                "tables": [],
                "joins": [],
                "code_domains": [],
                **{k: raw.get(k, []) for k in ("concepts", "relation_types", "terms", "metrics")},
            },
            context=STORED,
        )

    def ledger(
        self, version: KnowledgeVersion, snapshot: KnowledgeSnapshot | None = None
    ) -> evidence.EvidenceLedger:
        """Follow the actual parent chain and the last writes of each definition.

        A legacy source string alone cannot establish authorship. Check a defining
        ChangeSet against what its version actually stored, then compare that meaning
        with today's. Warehouse analyses and translations need no extra snapshot read.
        Equal earlier definitions can corroborate it; a different intervening definition
        closes that lineage. A missing record never becomes a permanent empty cache.
        """
        snapshot = snapshot or self.definition_snapshot(version)
        kept = evidence.read(self.artifacts, version.project_id, version.version)
        if kept is not None and kept.complete:
            return evidence.carry(kept, snapshot)
        result = evidence.carry(kept, snapshot)
        meanings = evidence.meanings(snapshot)
        versions = {v.version: v for v in self.knowledge.list(version.project_id)}
        trail: list[tuple[KnowledgeVersion, list[ChangeSet | None]]] = []
        current = version
        visited: set[int] = set()
        complete = True
        targets = set(result.definitions)
        if kept is not None:
            targets.update(target for target in kept.definitions if target in meanings)
        while current.version not in visited:
            visited.add(current.version)
            ids = [part[7:] for part in current.origin.split(",") if part.startswith("change:")]
            sets = [self.changes.get(current.project_id, id) for id in ids]
            for change_set in sets:
                if change_set:
                    targets.update(
                        target
                        for edit in change_set.changes
                        if evidence.defines(edit)
                        and (target := evidence.target_of(edit)) in meanings
                    )
            trail.append((current, sets))
            if current.base_version is None:
                if current.version > 1 and "base_version" not in current.model_fields_set:
                    complete = False
                break
            parent = versions.get(current.base_version)
            if parent is None or parent.project_id != version.project_id:
                complete = False
                break
            current = parent
        else:
            complete = False
        for target in targets:
            result.definitions.setdefault(target, evidence.Support(meaning=meanings[target]))
        found: set[str] = set()
        closed: set[str] = set()
        gap = False

        def remember(target: str, value: evidence.Support) -> None:
            if target not in found:
                if value.ownership == "unknown":
                    value = value.model_copy(
                        update={
                            "references": list(
                                dict.fromkeys(
                                    [
                                        *result.definitions[target].references,
                                        *value.references,
                                    ]
                                )
                            ),
                        }
                    )
                result.definitions[target] = value.model_copy(deep=True)
                found.add(target)
                return
            newer = result.definitions[target]
            # A document corroborating a personally authored definition does not
            # replace that person's authorship. All registered references survive.
            owner = value if newer.ownership != "person" and value.ownership == "person" else newer
            result.definitions[target] = owner.model_copy(
                update={
                    "references": list(dict.fromkeys([*newer.references, *value.references])),
                }
            )

        for item, sets in trail:
            gap = gap or any(s is None for s in sets)
            complete = complete and not gap
            manifest = (
                kept
                if item.version == version.version
                else evidence.read(self.artifacts, item.project_id, item.version)
                if item.evidence_key
                else None
            )
            if manifest is not None:
                for target in targets - closed:
                    value = manifest.definitions.get(target)
                    if value is None or value.ownership == "unknown":
                        continue
                    if value.meaning == meanings[target]:
                        remember(target, value)
                    closed.add(target)
            relevant = [
                (change_set, index, edit, target)
                for change_set in reversed(sets)
                if change_set is not None
                for index, edit in reversed(list(enumerate(change_set.changes)))
                if evidence.defines(edit)
                and (target := evidence.target_of(edit)) in targets - closed
            ]
            if not relevant:
                continue
            try:
                historical = (
                    snapshot if item.version == version.version else self.definition_snapshot(item)
                )
            except KeyError:
                complete, gap = False, True
                continue
            historical_meanings = evidence.meanings(historical)
            # Old web forms also repeated the whole definition. Replay in order:
            # a manual no-op after a document's edit in the same batch is not authorship.
            personal_changes: set[tuple[str, int]] | None = set()
            if any(
                not s.origin.startswith(("document:", "collection:")) for s, _, _, _ in relevant
            ):
                parent = versions.get(item.base_version)
                if parent is None or parent.project_id != version.project_id:
                    personal_changes = None
                else:
                    try:
                        shadow = load_snapshot(self.artifacts, parent)
                        for change_set in sets:
                            if change_set is None:
                                raise EditError("Missing decision")
                            for index, edit in enumerate(change_set.changes):
                                after = apply_changes(shadow, [edit])
                                target = evidence.target_of(edit)
                                if target and evidence.meanings(shadow).get(
                                    target
                                ) != evidence.meanings(after).get(target):
                                    personal_changes.add((change_set.id, index))
                                shadow = after
                    except KeyError, EditError:
                        personal_changes = None
                if personal_changes is None:
                    complete = False
            expanded: dict[str, ChangeSet] = {}
            for change_set, index, edit, target in relevant:
                if target in closed or not evidence.declares(edit, historical):
                    continue
                if historical_meanings.get(target) != meanings[target]:
                    closed.add(target)
                    continue
                if change_set.id not in expanded:
                    expanded[change_set.id] = self.expanded(change_set)
                change_set = expanded[change_set.id]
                document = change_set.origin.startswith(("document:", "collection:"))
                if (
                    not document
                    and personal_changes is not None
                    and (change_set.id, index) not in personal_changes
                ):
                    continue
                ownership = (
                    "unknown"
                    if gap
                    or (document and not change_set.evidence_complete)
                    or (not document and personal_changes is None)
                    else "document"
                    if document
                    else "person"
                )
                remember(
                    target,
                    evidence.Support(
                        meaning=meanings[target],
                        ownership=ownership,
                        references=evidence.references(change_set, index) if document else [],
                        decided_by=change_set.decided_by or change_set.author,
                        decision=change_set.id,
                    ),
                )
        return result.model_copy(
            update={
                "complete": complete
                and all(value.ownership != "unknown" for value in result.definitions.values())
            }
        )

    def kept(
        self, version: KnowledgeVersion, snapshot: KnowledgeSnapshot
    ) -> evidence.EvidenceLedger:
        """A version's evidence with whose each text of its items is, to publish the next
        version from (`snapshot`: its knowledge, whole): as it keeps it; of one that does not,
        found again in the changes the knowledge was made by."""
        ledger = self.ledger(version, snapshot)
        if ledger.words is not None:
            return ledger
        words = evidence.words_of(ledger, snapshot, self._recounted(snapshot))
        return ledger.model_copy(update={"words": words})

    def keep(self, version: KnowledgeVersion) -> evidence.EvidenceLedger | None:
        """Write what `kept` finds beside a version that does not say it, before the first
        person kept to part of the data reads it: until it does, each text a change ever wrote
        is kept from them, a person's too. What was written; None where it says it already."""
        if evidence.says_whose(self.artifacts, version.project_id, version.version):
            return None
        ledger = self.kept(version, load_snapshot(self.artifacts, version))
        self.artifacts.put_json(
            evidence.key(version.project_id, version.version), ledger.model_dump_json()
        )
        return ledger

    def _recounted(self, snapshot: KnowledgeSnapshot) -> wording.Words:
        """Whose each text of the knowledge is, as the change sets its recorded changes were
        applied in say (wording.recounted). A change no set of the project is known to have
        made is a document's nobody can name."""
        if not snapshot.edits:
            return {}
        project = snapshot.project_id
        ids = [
            part.removeprefix("change:")
            for version in self.knowledge.list(project)
            for part in version.origin.split(",")
            if part.startswith("change:")
        ]
        sets = list(self.changes.get_many(project, ids).values())
        if (
            not any(s.origin.startswith(("document:", "collection:")) for s in sets)
            and not self.documents.list(project)
            and not self.documents.withdrawn_list(project)
        ):
            return {}  # It never had a document: no model that wrote of it had read one.
        with ThreadPoolExecutor(8) as pool:
            sets = list(pool.map(lambda s: self.expanded(s) if s.evidence_key else s, sets))
        whose: dict[object, wording.Ways] = {}
        accepted: set[str] = set()
        for change_set in sets:
            for index, change in enumerate(change_set.changes):
                if isinstance(change, ProposalAccept):
                    accepted.add(change.metric)
                if (told := wording.written(change)) is None:
                    continue
                ways = evidence.written_in(change_set, index)
                # The same words are the same change's, whatever id its item has had since.
                for named in (_texts(told), _texts(told)[1]):
                    whose[named] = wording.either(whose.get(named, []), ways)

        def of(edit: object) -> wording.Ways:
            told = wording.written(edit)
            if told is None:
                return []
            target, texts = _texts(told)
            if (target, texts) in whose:
                return whose[target, texts]
            if target.removeprefix("metric:") in accepted:
                return []  # An analysis's proposal a person accepted, recorded as it was.
            return whose.get(texts, wording.UNKNOWN)

        return wording.recounted(snapshot, of, lambda: self.waiting(project))

    def waiting(self, project: str) -> list[tuple[str, wording.Ways]]:
        """Every sentence that the changes waiting for review say in a document's words, each
        with whose it is: who would rather word a definition themselves than approve it as the
        document does writes it by hand."""
        return [
            (text, ways)
            for change_set in self.changes.pending(project)
            for index, change in enumerate(change_set.changes)
            if (ways := evidence.written_in(change_set, index))
            for text in wording.sentences_of(change)
        ]

    def expanded(self, change: ChangeSet) -> ChangeSet:
        """Full source lists live outside DynamoDB's bounded preview record."""
        from application.knowledge.change_evidence import expanded

        full = expanded(self.artifacts, change)
        if full is not change or not change.origin.startswith("collection:"):
            return full
        # Before full sidecars, an import retained every alternative in proposals.json.
        # Recover only the exact selected value, never every alternative of its name.
        _, collection, import_id = change.origin.split(":", 2)
        root = f"projects/{change.project_id}/document-collections/{collection}/imports/{import_id}"
        try:
            groups = json.loads(self.files.get_json(root + "/proposals.json"))
        except KeyError:
            groups = []
        refs = dict(change.evidence_by_change)
        complete = True
        for index, edit in enumerate(change.changes):
            matches = []
            for group in groups:
                for option in group["alternatives"]:
                    value = option["value"]
                    same = False
                    if edit.kind in ("term.add", "term.update") and group["kind"] == "term":
                        name = edit.term.term if edit.kind == "term.add" else edit.term
                        meaning = edit.term.meaning if edit.kind == "term.add" else edit.meaning
                        same = (
                            value["term"].casefold() == name.casefold()
                            and value["meaning"] == meaning
                        )
                    elif edit.kind == "concept.add" and group["kind"] == "concept":
                        same = all(
                            value.get(k, "") == getattr(edit, k)
                            for k in ("name", "label", "description")
                        )
                    elif edit.kind == "relation_type.add" and group["kind"] == "relation":
                        same = all(
                            value.get(k) == getattr(edit.relation, k)
                            for k in ("name", "label", "domain", "range")
                        )
                    if same:
                        matches.append(option["evidence"])
            if matches:
                refs[index] = list(dict.fromkeys(r for found in matches for r in found))
            else:
                complete = False
        return change.model_copy(update={"evidence_by_change": refs, "evidence_complete": complete})

    def sources(self, project: str, references: list[str]) -> list[SourceState]:
        references = list(dict.fromkeys(references))
        matches = {reference: REFERENCE.fullmatch(reference) for reference in references}
        ids = sorted({match[1] for match in matches.values() if match})
        # Thousands of citations must not turn one review into thousands of serial
        # DynamoDB reads. Small decisions read their keys; large reports read pages.
        documents = (
            {document.id: document for document in self.documents.list(project)}
            if len(ids) > 32
            else {id: self.documents.get(project, id) for id in ids}
        )
        missing = [id for id in ids if documents.get(id) is None]
        removed = (
            {document.id: document for document in self.documents.withdrawn_list(project)}
            if len(missing) > 32
            else {id: self.documents.withdrawn(project, id) for id in missing}
        )
        collection_ids = sorted(
            {
                document.source.collection_id
                for document in documents.values()
                if document is not None and document.source is not None
            }
        )
        heads = {id: self.collections.get(project, id) for id in collection_ids}
        keys = set()
        for match in matches.values():
            if match and (document := documents.get(match[1])) is not None:
                number = int(match[2]) if match[2] else document.analysis_version
                if (
                    number is not None
                    and document.analysis_version is not None
                    and number <= document.analysis_version
                ):
                    keys.add(analysis_key(project, document.id, number))
        ordered_keys = sorted(keys)
        # Only the object-store client is shared by these parallel reads. The table
        # repositories above hold resource objects and are read on this thread alone.
        with ThreadPoolExecutor(max_workers=16) as pool:
            present = dict(
                zip(
                    ordered_keys,
                    pool.map(lambda key: self.files.stat(key) is not None, ordered_keys),
                    strict=True,
                )
            )
            originals = {
                id: (original_key(document), document.file_version)
                for id in ids
                if (document := documents.get(id)) is not None
            }
            original_present = dict(
                zip(
                    originals,
                    pool.map(lambda value: self.files.stat(*value) is not None, originals.values()),
                    strict=True,
                )
            )
        found = []
        for reference in references:
            match = matches[reference]
            if not match:
                found.append(SourceState(reference=reference, state="unverified"))
                continue
            id, version, _ = match.groups()
            number = int(version) if version else None
            document = documents.get(id)
            if document is None:
                tombstone = removed.get(id)
                found.append(
                    SourceState(
                        reference=reference,
                        document_id=id,
                        analysis_version=number,
                        name=tombstone.name if tombstone else id,
                        state="withdrawn" if tombstone else "missing",
                    )
                )
                continue
            source = SourceState(
                reference=reference,
                document_id=id,
                name=document.name,
                analysis_version=number,
                state="available",
            )
            if document.source:
                collection = document.source.collection_id
                head = heads.get(collection)
                if head is None or id not in head.document_ids:
                    source.state = "excluded"
            wanted = number or document.analysis_version
            if source.state == "available":
                if not original_present.get(id):
                    source.state, source.missing_part = "missing", "original"
                elif (
                    wanted is None
                    or document.analysis_version is None
                    or wanted > document.analysis_version
                ):
                    source.state = "unverified"
                else:
                    key = analysis_key(project, id, wanted)
                    if not present.get(key):
                        source.state, source.missing_part = "missing", "analysis"
            found.append(source)
        return found

    def validate(self, sets: list[ChangeSet]) -> list[ChangeSet]:
        expanded = [self.expanded(s) for s in sets]
        for change in expanded:
            if not change.origin.startswith(("document:", "collection:")):
                continue
            for index in range(len(change.changes)):
                sources = self.sources(change.project_id, evidence.references(change, index))
                if not change.evidence_complete or not any(
                    source.state == "available" for source in sources
                ):
                    raise EvidenceUnavailable(
                        change.id, index, sources, incomplete=not change.evidence_complete
                    )
        return expanded

    def report(self, version: KnowledgeVersion) -> EvidenceReport:
        revision = self.knowledge.source_revision(version.project_id)
        snapshot = self.definition_snapshot(version)
        ledger = self.ledger(version, snapshot)
        labels = {
            **{f"term:{t.term.strip().casefold()}": t.term for t in snapshot.terms},
            **{f"concept:{c.name}": c.label for c in snapshot.concepts},
            **{f"relation_type:{r.name}": r.label for r in snapshot.relation_types},
            **{f"metric:{m.id}": m.label for m in snapshot.metrics},
        }
        descriptions = {
            **{f"term:{t.term.strip().casefold()}": t.meaning for t in snapshot.terms},
            **{f"concept:{c.name}": c.description or c.label for c in snapshot.concepts},
            **{
                f"relation_type:{r.name}": f"{r.domain} → {r.range}: {r.description or r.label}"
                for r in snapshot.relation_types
            },
            **{f"metric:{m.id}": m.description or m.label for m in snapshot.metrics},
        }
        all_refs = [r for value in ledger.definitions.values() for r in value.references]
        states = {s.reference: s for s in self.sources(version.project_id, all_refs)}
        definitions = []
        for target, value in sorted(ledger.definitions.items()):
            sources = [states[r] for r in value.references]
            available = sum(s.state == "available" for s in sources)
            status = (
                "personal"
                if value.ownership == "person"
                else "unverified"
                if value.ownership == "unknown"
                else "supported"
                if available
                else "needs_review"
            )
            review = status in ("needs_review", "unverified")
            definitions.append(
                DefinitionEvidence(
                    target=target,
                    label=labels.get(target, target),
                    definition=descriptions.get(target, target),
                    ownership=value.ownership,
                    status=status,
                    available=available,
                    total=len(sources),
                    sources=sources,
                    review_id=evidence.digest(
                        [
                            version.project_id,
                            target,
                            value.meaning,
                            value.ownership,
                            sorted((s.reference, s.state) for s in sources),
                        ]
                    )
                    if review
                    else "",
                    question="원문 근거를 확인할 수 없습니다. 이 정의를 직접 확정해 유지할까요?"
                    if review
                    else "",
                )
            )
        if self.knowledge.source_revision(version.project_id) != revision:
            # A page must describe one source state, never half of an exclusion.
            from application.knowledge.knowledge_store import VersionConflict

            raise VersionConflict(version.project_id)
        return EvidenceReport(
            version=version.version,
            source_revision=revision,
            complete=ledger.complete,
            definitions=definitions,
            total=len(definitions),
            needs_review=sum(bool(d.review_id) for d in definitions),
        )
