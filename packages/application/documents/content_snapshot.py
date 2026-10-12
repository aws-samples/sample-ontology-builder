"""An additive copy of the currently published legacy source, never a history rewrite."""

import hashlib
import json

from application.documents.document_store import (
    DocumentFiles,
    analysis_key,
    content_prefix,
    outline_key,
    page_key,
    segment_key,
)
from core.documents.model import Document, Outline, Segment


def snapshot_key(project: str, document: str, version: int) -> str:
    return f"{content_prefix(project, document, version)}/legacy-snapshot.json"


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _new_object(files: DocumentFiles, key: str, data: bytes, media_type: str) -> None:
    # A prior partial attempt may already have copied this object. Never replace a
    # different object under a historical content key.
    existing = files.stat(key)
    if existing is not None:
        if files.read(key, existing.version) != data:
            raise ValueError("An existing historical source differs from the snapshot")
        return
    files.write(key, data, media_type)


def snapshot_legacy_content(files: DocumentFiles, document: Document) -> None:
    publication = document.previous_publication
    if publication is None or publication.content_version is not None:
        return
    project, id, version = document.project_id, document.id, publication.analysis_version
    key = analysis_key(project, id, version)
    stored = files.stat(key)
    if stored is None:
        raise ValueError("The previous analysis is unavailable for source preservation")
    original_analysis = files.read(key, stored.version)
    identity = {
        "project_id": project,
        "document_id": id,
        "analysis_version": version,
        "analysis_sha256": _digest(original_analysis),
    }
    marker = snapshot_key(project, id, version)
    if files.stat(marker) is not None:
        found = json.loads(files.get_json(marker))
        if found == identity:
            return
        raise ValueError("The historical source snapshot belongs to another analysis")
    read_analysis = json.loads(original_analysis)
    if any(
        read_analysis.get(k) != v
        for k, v in (
            ("project_id", project),
            ("document_id", id),
            ("version", version),
        )
    ):
        raise ValueError("The previous analysis does not match the document")
    sources = {key: stored}

    def pinned(key: str) -> bytes:
        original = files.stat(key)
        if original is None:
            raise ValueError("A previous source object is missing")
        sources[key] = original
        return files.read(key, original.version)

    outline_bytes = pinned(outline_key(project, id))
    outline = Outline.model_validate_json(outline_bytes)
    if {item.index for item in outline.items} != set(range(publication.segments)):
        raise ValueError("The previous outline and document count disagree")
    for item in outline.items:
        original = pinned(segment_key(project, id, item.index))
        segment = Segment.model_validate_json(original)
        if segment.image_key:
            image = pinned(segment.image_key)
            destination = page_key(project, id, item.index, version)
            _new_object(files, destination, image, "image/png")
            # Only the NEW copy gets a pinned image location.
            segment = segment.model_copy(update={"image_key": destination})
            original = segment.model_dump_json().encode()
        _new_object(
            files, segment_key(project, id, item.index, version), original, "application/json"
        )
    _new_object(files, outline_key(project, id, version), outline_bytes, "application/json")
    if any(files.stat(key) != before for key, before in sources.items()):
        raise ValueError("The previous source changed while being preserved")
    # This marker is the last write. Readers never consume an incomplete snapshot.
    _new_object(files, marker, json.dumps(identity, sort_keys=True).encode(), "application/json")


def legacy_content_version(
    files: DocumentFiles, project: str, document: str, version: int
) -> int | None:
    key = snapshot_key(project, document, version)
    if files.stat(key) is None:
        return None
    marker = json.loads(files.get_json(key))
    expected = {
        "project_id": project,
        "document_id": document,
        "analysis_version": version,
        "analysis_sha256": _digest(files.read(analysis_key(project, document, version))),
    }
    if marker != expected:
        raise ValueError("The preserved source does not match this analysis")
    return version
