"""Literal object-field declarations in active native project documents."""

import hashlib
import json
import logging
import math
from collections import Counter
from collections.abc import Callable
from typing import Any

from application.artifacts import ArtifactStore
from application.documents.collection_store import VisibleDocuments
from application.documents.document_store import load_segment, original_key
from application.documents.source_knowledge import unit
from application.knowledge.expansion_store import ExpansionConflict, ExpansionRepository, Row
from application.knowledge.knowledge_store import KnowledgeVersion, load_snapshot
from application.projects.document_access import DocumentAccess
from core.analysis.field_dictionary import field_dictionary
from core.documents.markdown import code_lines
from core.documents.model import Document, Segment
from core.documents.prepare import Prepared, prepare
from core.knowledge.model import KnowledgeSnapshot
from core.query.firewall import EVERYTHING, DataScope
from core.source_context.display_names import declaration as name_declaration
from core.source_context.field_descriptions import SourceWords
from core.source_context.model import Material, MaterialRef
from core.source_context.qualified_fields import TEXT_DICTIONARIES, with_qualified_fields

log = logging.getLogger(__name__)
PREFIX = "DOCUMENT_FIELD_DICTIONARY#"
_GLOSSARY = "DOCUMENT_FIELD_GLOSSARY#"
_NAME_HINT = "DOCUMENT_FIELD_NAME_HINT#"
_NAME_INDEX = 2
_BY_DOCUMENT = "DOCUMENT_FIELD_LOCATOR#"
_COMPLETE = "DOCUMENT_FIELD_READING#"


def needs_document_fields(snapshot: KnowledgeSnapshot) -> bool:
    """A published analysis can use ordinary documents for JSON fields or repeated names."""
    return any(t.repeated_names or any(c.json_fields for c in t.columns) for t in snapshot.tables)


def backfill_after_promotion(
    artifacts: ArtifactStore, version: KnowledgeVersion, start: Callable[[str], None]
) -> None:
    if version.origin.startswith("analysis-") and needs_document_fields(
        load_snapshot(artifacts, version)
    ):
        start(version.project_id)


def backfill(
    store: Any,
    project: str,
    remaining: Callable[[], float] = lambda: math.inf,
    *,
    after: str = "",
    document_id: str = "",
) -> dict[str, Any]:
    """Index missing current editions during table reanalysis, without model calls.

    Check each publication receipt first. A retry or concurrent task visits only
    missing editions. The cursor resumes after the last processed document.
    """
    docs = VisibleDocuments(store.documents, store.collections)
    inventory = docs.list(project)
    pending = sorted(
        (
            d
            for d in inventory
            if d.id > after
            and (not document_id or d.id == document_id)
            and d.status == "analyzed"
            and d.analysis_version
            and d.media_type in TEXT_DICTIONARIES
            and (d.file_version or d.sha256)
            and not d.failed_batches
        ),
        key=lambda d: d.id,
    )
    receipts = {
        r.key.removeprefix(_COMPLETE): r.data["editions"]
        for r in _pages(store.records, project, _COMPLETE)
    }
    last = after
    indexed = skipped = 0
    for doc in pending:
        if remaining() < 60:
            return {"indexed": indexed, "skipped": skipped, "more": True, "after": last}
        version = doc.analysis_version
        assert version is not None
        if receipts.get(doc.id, {}).get(str(version), {}).get("display_names") == _NAME_INDEX:
            skipped += 1
        else:
            store.prepare_claims(doc)
            if store.blocked(doc) or doc.claims_withheld:
                skipped += 1
            else:
                segments = [
                    load_segment(store.files, project, doc.id, i, doc.content_version)
                    for i in range(doc.segments)
                ]
                publish(store.records, store.files, doc, version, segments)
                indexed += 1
        last = doc.id
    return {"indexed": indexed, "skipped": skipped, "more": False, "after": last}


def _prefix(table: str, column: str, base: str = PREFIX) -> str:
    name = json.dumps([table.casefold(), column.casefold()], ensure_ascii=False).encode()
    return base + hashlib.sha256(name).hexdigest() + "#"


def _pages(records: ExpansionRepository, project: str, prefix: str) -> list[Row]:
    rows: list[Row] = []
    after = ""
    while True:
        page, next_key = records.page(project, prefix, 100, after)
        rows.extend(page)
        if next_key is None:
            return rows
        after = next_key


def _declarations(
    document: Document, version: int, original: bytes, segments: list[Segment]
) -> list[dict[str, Any]]:
    # Both the complete physical line in the original and its native publication
    # segment must agree. A sentence fabricated by normalization/OCR establishes none.
    text = original.decode("utf-8-sig")
    lines = text.splitlines()
    excluded = code_lines(lines)
    occurrences = Counter(line for line in lines if line.strip())
    raw = {line for at, line in enumerate(lines) if at not in excluded and occurrences[line] == 1}
    ref = MaterialRef(document_id=document.id, analysis_version=version, purpose="guide")
    prepared = prepare(document.name, document.media_type, original)
    claims = with_qualified_fields(
        Material(ref=ref), Prepared(segments=segments, section_text=prepared.section_text)
    )
    names = {c.id: c.name for c in claims.collections}
    return [
        {
            "table": names[c.collection],
            "column": c.physical_name,
            "words": c.description,
            "segment": c.citation.segment,
            "start": c.citation.start,
            "end": c.citation.end,
        }
        for c in claims.claims
        if c.citation.quote in raw
    ]


def publish(
    records: ExpansionRepository,
    files: Any,
    document: Document,
    version: int,
    segments: list[Segment],
) -> None:
    if document.media_type not in TEXT_DICTIONARIES:
        return
    project = document.project_id
    head = _COMPLETE + document.id
    previous = records.get(project, head)
    if (
        previous
        and previous.data["editions"].get(str(version), {}).get("display_names") == _NAME_INDEX
    ):
        return
    # One row per physical parent per edition. Contradictory or duplicate
    # declarations have an explicit negative entry; they are never resolved by
    # insertion order or by truncating a potentially long document.
    declarations: dict[str, dict[str, Any] | None] = {}
    if any(s.origin == "native" and (":" in s.text or "\uff1a" in s.text) for s in segments):
        if not (document.file_version or document.sha256):
            return
        original = files.read(original_key(document), document.file_version)
        digest = hashlib.sha256(original).hexdigest()
        if document.sha256 and not digest.startswith(document.sha256):
            return
        try:
            entries = _declarations(document, version, original, segments)
        except UnicodeDecodeError:
            return
        for entry in entries:
            bases = [_GLOSSARY]
            role = name_declaration(entry["words"])
            if role is not None and role[0] == "name":
                bases.append(_NAME_HINT)
            if field_dictionary(entry["words"]) is not None:
                bases.append(PREFIX)
            for base in bases:
                prefix = _prefix(entry["table"], entry["column"], base)
                declarations[prefix] = entry if prefix not in declarations else None
    identity = {
        "document": document.id,
        "version": version,
        "file_version": document.file_version,
        "sha256": document.sha256,
    }
    for prefix, declaration in declarations.items():
        key = f"{prefix}{document.id}#{version}"
        locator = f"{_BY_DOCUMENT}{document.id}#{version}#{prefix}"
        body = {**identity, "entry": declaration}
        try:
            records.transact(
                project, {key: None, locator: None}, {key: body, locator: {"key": key}}
            )
        except ExpansionConflict:
            current = records.get(project, key)
            if current is None or current.data != body or records.get(project, locator) is None:
                raise
    # Publish completeness before the document pointer moves. Preserve the previous
    # complete edition while a retry or re-analysis stages the next one.
    for _ in range(4):
        previous = records.get(project, head)
        editions = dict(previous.data["editions"]) if previous else {}
        if editions.get(str(version), {}).get("display_names") == _NAME_INDEX or (
            len(editions) >= 2 and version < min(map(int, editions))
        ):
            return
        editions[str(version)] = {**identity, "display_names": _NAME_INDEX}
        kept = sorted(editions, key=int, reverse=True)[:2]
        try:
            records.transact(
                project,
                {head: previous.revision if previous else None},
                {head: {"editions": {k: editions[k] for k in kept}}},
            )
            return
        except ExpansionConflict:
            continue
    raise ExpansionConflict("Field dictionary publication changed concurrently")


def forget(records: ExpansionRepository, document: Document) -> None:
    project = document.project_id
    prefix = _BY_DOCUMENT + document.id + "#"
    while True:
        rows, _ = records.page(project, prefix, 12)
        if not rows:
            break
        for _ in range(4):
            expected: dict[str, int | None] = {}
            for locator in rows:
                key = locator.data["key"]
                if not key.startswith((PREFIX, _GLOSSARY, _NAME_HINT)) or not key.endswith(
                    "#" + document.id + "#" + locator.key.removeprefix(prefix).split("#", 1)[0]
                ):
                    raise ExpansionConflict("Field dictionary locator is invalid")
                row = records.get(project, key)
                expected[locator.key] = locator.revision
                if row:
                    expected[key] = row.revision
            try:
                records.transact(project, expected, {}, set(expected))
                break
            except ExpansionConflict:
                rows, _ = records.page(project, prefix, 12)
                if not rows:
                    break
        else:
            raise ExpansionConflict("Field dictionary withdrawal changed concurrently")
    head = _COMPLETE + document.id
    row = records.get(project, head)
    if row:
        records.transact(project, {head: row.revision}, {}, {head})


class FieldDictionaries:
    def __init__(self, records: ExpansionRepository, documents: Any, access: DocumentAccess):
        self.records, self.documents, self.access = records, documents, access

    def __call__(
        self,
        whole: KnowledgeSnapshot,
        visible: KnowledgeSnapshot,
        user: str | None,
        scope: DataScope,
    ) -> dict[tuple[str, str], set[SourceWords]]:
        # Ordinary SQL questions and their historical model-written reasons are
        # served under DataScope. A separate, revocable document grant requires a
        # source-guarded answer, which this path cannot persist for scoped members.
        if scope != EVERYTHING or whole.project_id != visible.project_id:
            return {}
        # Unique names in the whole physical inventory: hiding a namesake must never
        # make its dictionary look attributable to the one table the member can see.
        names = Counter(t.name.casefold() for t in whole.tables)
        ambiguous = {
            (t.id, name)
            for t in whole.tables
            for name, n in Counter(c.name.casefold() for c in t.columns).items()
            if n > 1
        }
        name_fields = {
            (t.id, c)
            for t in visible.tables
            if t.source_id not in whole.source_context
            for c in t.repeated_names.keys() | t.repeated_names.values()
        }
        # A scoped source dictionary may declare the foreign key beside the requested
        # entity's name. Load only measured incoming keys to candidate named entities.
        targets = {(t.id, key) for t in visible.tables for key in t.repeated_names}
        name_fields.update(
            (j.child_table, child)
            for j in visible.joins
            if j.verification
            and j.parent_unique is True
            and not j.parent_conditions
            and len(j.pairs) == 1
            for child, key in j.pairs
            if (j.parent_table, key) in targets
        )
        fields = {
            (t.name.casefold(), c.name.casefold()): (t.id, c.name)
            for t in visible.tables
            for c in t.columns
            if names[t.name.casefold()] == 1
            and c.json_fields
            and (t.id, c.name.casefold()) not in ambiguous
        }
        names_needed = {
            (t.name.casefold(), c.name.casefold()): (t.id, c.name)
            for t in visible.tables
            for c in t.columns
            if names[t.name.casefold()] == 1
            and (t.id, c.name) in name_fields
            and (t.id, c.name.casefold()) not in ambiguous
        }
        if not fields and not names_needed:
            return {}
        try:
            # Index scalar declarations separately; thousands of unrelated plaintext
            # definitions must not make an ordinary JSON dictionary lookup slower.
            result = self._read(visible.project_id, user, scope, fields, PREFIX) if fields else {}
            if names_needed:
                hinted = {
                    _prefix(t.name, c, _NAME_HINT)
                    for t in visible.tables
                    for c in t.repeated_names.values()
                    if names_needed.get((t.name.casefold(), c.casefold())) == (t.id, c)
                }
                # This read can only suppress a candidate. Authorizing a name still
                # requires active complete editions, current access and no conflict.
                page, more = self.records.page(visible.project_id, _NAME_HINT, 100)
                if not more and not any(r.key.rsplit("#", 2)[0] + "#" in hinted for r in page):
                    return result
                result.update(self._read(visible.project_id, user, scope, names_needed, _GLOSSARY))
            return result
        except Exception as error:
            # An unavailable or incomplete reading cannot exclude a competing source.
            log.warning("question.field_dictionaries_unavailable type=%s", type(error).__name__)
            return {}

    def _read(
        self,
        project: str,
        user: str | None,
        scope: DataScope,
        parents: dict[tuple[str, str], tuple[str, str]],
        base: str,
    ) -> dict[tuple[str, str], set[SourceWords]]:
        # No user is supplied only by the existing stored-answer guard, after it
        # checked full DataScope. That caller receives digests, never the words.
        policy = self.access.policy(project, user, scope=scope) if user is not None else None
        if policy is not None and not policy.whole:
            return {}
        # An empty or small project needs one strongly consistent read regardless
        # of how many JSON parents the source profiles. Never infer the absence
        # of a later conflict from a truncated project page.
        first, more = self.records.page(project, base, 100)
        if not first and more is None:
            return {}
        prefixes = {_prefix(*place, base): place for place in parents}
        indexed: dict[tuple[str, str], list[Row]] = {}
        if more is None:
            for item in first:
                digest, _, _ = item.key.removeprefix(base).partition("#")
                prefix = base + digest + "#"
                if place := prefixes.get(prefix):
                    indexed.setdefault(place, []).append(item)
        else:
            indexed = {
                place: _pages(self.records, project, prefix) for prefix, place in prefixes.items()
            }
        ids = {r.data["document"] for rows in indexed.values() for r in rows}
        if not ids:
            return {}
        # Current edition, path selection and revocation are always read from the
        # live stores. No question reads original documents or historical manifests.
        # Obtain current collection membership including replacements that removed
        # the dictionary. Unrelated original documents are never loaded.
        candidates = self.documents.get_many(project, sorted(ids))
        alternatives = {d.id for d in candidates}
        for collection in {d.source.collection_id for d in candidates if d.source}:
            head = self.documents.collections.get(project, collection)
            if head:
                alternatives.update(head.document_ids)
                alternatives.update(head.retained_document_ids)
                alternatives.update(head.pending_ids())
        if others := alternatives - {d.id for d in candidates}:
            candidates.extend(self.documents.get_many(project, sorted(others)))
        active = {
            d.id: d for d in self.documents.list(project, candidates=candidates) if d.id in ids
        }
        eligible = {
            d.id: d
            for d in active.values()
            if d.project_id == project
            and d.status == "analyzed"
            and not d.failed_batches
            and not d.claims_withheld
            and d.media_type in TEXT_DICTIONARIES
            and (policy is None or policy.allows(d))
            and self.records.get(project, "SOURCE_BLOCK#" + d.id) is None
            and self.records.get(project, "SOURCE_UNIT_BLOCK#" + unit(d)) is None
        }
        completed = {id: self.records.get(project, _COMPLETE + id) for id in eligible}
        if base == _GLOSSARY:
            # An older edition's old index omitted plaintext declarations. It could
            # contradict another document, even when its prefix currently has no rows.
            complete = {
                r.key.removeprefix(_COMPLETE): r.data["editions"]
                for r in _pages(self.records, project, _COMPLETE)
            }
            documents = self.documents.list(project)
            if any(
                d.status == "analyzed"
                and d.media_type in TEXT_DICTIONARIES
                and not d.claims_withheld
                and not d.failed_batches
                and complete.get(d.id, {}).get(str(d.analysis_version), {}).get("display_names")
                != _NAME_INDEX
                for d in documents
            ):
                return {}
        found: dict[tuple[str, str], set[SourceWords]] = {}
        for place, rows in indexed.items():
            sources: set[SourceWords] = set()
            for row in rows:
                data = row.data
                doc = eligible.get(data["document"])
                if doc is None:
                    continue
                receipt = completed[doc.id]
                if not receipt or str(doc.analysis_version) not in receipt.data["editions"]:
                    break
                if (data["version"], data["file_version"], data["sha256"]) != (
                    doc.analysis_version,
                    doc.file_version,
                    doc.sha256,
                ):
                    continue
                entry = data["entry"]
                if entry is None:
                    break
                if (entry["table"].casefold(), entry["column"].casefold()) != place:
                    break
                cite = (
                    f"document:{doc.id}#analysis-{doc.analysis_version}/"
                    f"segment-{entry['segment']}@{entry['start']}-{entry['end']}"
                )
                sources.add((entry["words"], cite))
            else:
                if sources:
                    found[parents[place]] = sources
        return found
