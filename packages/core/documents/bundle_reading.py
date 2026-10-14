"""A collection's own readings of its files: a table's rows (alone, or in the groups they
form) with each value's place in the original, a page that is only metadata, a site's
Markdown packed, an API specification by its parts."""

import json
from dataclasses import replace

from core.documents.bundle import csv_rows, csv_text, digest, frontmatter, yaml_object
from core.documents.bundle_tables import row_grouping
from core.documents.model import Segment, SourceLocation
from core.documents.prepare import (
    MAX_SECTION_CHARS,
    Prepared,
    UnsupportedDocument,
    _cut,
    _sections,
    prepare,
)

# What a segment of only front matter says of itself (DocumentPipeline's reading notes
# turn it into the document's note, not an issue: such a page is read as it is meant).
METADATA_ONLY = "metadata_only"


def read_bundle_document(media_type: str, data: bytes, path: str = "") -> Prepared | None:
    """A collection's own reading of a file, or None for the standalone one (prepare).
    `path` is the file's place in its collection, what a table's rows cite."""
    if media_type == "text/markdown":
        head, text = frontmatter(data)
        if not text.strip() and head:
            # A page whose front matter is all it says: read as what it is, said once.
            lines = "\n".join(
                f"{key}: {_said(value)}"
                for key, value in head.items()
                if value not in (None, "", [], {})
            )
            if not lines:
                raise UnsupportedDocument("문서에 읽을 글이 없습니다.")
            metadata = _sections(lines)
            for segment in metadata.segments:
                segment.document_context = {"source_format": METADATA_ONLY}
            return metadata
        # Read as a standalone Markdown file is (core.documents.markdown: its site's syntax
        # rendered, its pictures listed), its many small sections packed.
        return _packed(prepare("document.md", media_type, data))
    if media_type == "text/html":
        return _packed(prepare("document.html", media_type, data))
    if media_type == "application/yaml":
        value = yaml_object(data.decode("utf-8-sig"))
        # Preserve operation/schema identities and references; never follow remote refs.
        parts = ["# " + str(value.get("info", {}).get("title", "API specification"))]
        for key in value:
            for name, body in (
                value.get(key, {}).items()
                if isinstance(value.get(key), dict)
                else [(key, value.get(key))]
            ):
                if body is not None:
                    parts.append(
                        f"## {key}/{name}\n"
                        + json.dumps(body, ensure_ascii=False, indent=2, default=str)
                    )
        return _sections("\n\n".join(parts))
    if media_type == "text/csv":
        return _table(data, path)
    return None


def _said(value: object) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


def _table(data: bytes, path: str) -> Prepared:
    """A table's rows as text, each value cited by its row and column. Rows that form
    groups (core.documents.bundle_tables.RowGroups) are read a group together, in the
    order each group first appears; otherwise each row stands alone."""
    try:
        columns, records = csv_rows(data)
    except ValueError:
        # Not a table (rows of another shape, a field too long): read as its text.
        try:
            return _sections(csv_text(data))
        except ValueError as error:
            raise UnsupportedDocument("CSV 파일을 글로 읽지 못했습니다.") from error
    rows = [[r[c] for c in columns] for r in records]
    grouping = row_grouping(columns, rows)
    sha = digest(data)
    blocks: dict[str, list[int]] = {}
    for at, row in enumerate(rows):
        key = row[columns.index(grouping.column)] if grouping.column else str(at)
        blocks.setdefault(key, []).append(at)
    segments: list[Segment] = []
    text, title, locations = "", "", []

    def close() -> None:
        nonlocal text, title, locations
        if text.strip():
            for piece in _cut(text.strip()):
                segments.append(
                    Segment(
                        index=len(segments),
                        kind="section",
                        title=title,
                        text=piece,
                        source_locations=locations,
                    )
                )
        text, title, locations = "", "", []

    for key, members in blocks.items():
        heading = f"{grouping.column}: {key}" if grouping.column else f"Row {members[0] + 2}"
        body = [f"## {heading}"]
        cited = []
        for at in members:
            values = [(c, v) for c, v in zip(columns, rows[at], strict=True) if v.strip()]
            if grouping.column:
                body.append(f"### Row {at + 2}")
            body.extend(f"{c}: {v}" for c, v in values)
            cited.extend(
                SourceLocation(path=path, row=at + 2, column=c, source_sha256=sha)
                for c, _ in values
            )
        block = "\n".join(body)
        if text and len(text) + len(block) + 2 > MAX_SECTION_CHARS:
            close()
        title = title or heading
        text = f"{text}\n\n{block}" if text else block
        locations = [*locations, *cited]
    close()
    if not segments:
        raise UnsupportedDocument("문서에 읽을 글이 없습니다.")
    return Prepared(segments=segments)


def _packed(prepared: Prepared) -> Prepared:
    """Adjacent sections joined up to a section's size: a page of many short headings is
    read in a few calls, not one a heading. Each picture's place moves with its text."""
    packed: list[Segment] = []
    for segment in prepared.segments:
        last = packed[-1] if packed else None
        if (
            last is not None
            and segment.kind == last.kind == "section"
            and not (segment.generated or segment.cells or segment.image_key)
            and not (last.generated or last.cells or last.image_key)
            and len(last.text) + len(segment.text) + 2 <= MAX_SECTION_CHARS
        ):
            shift = len(last.text) + 2
            last.text += "\n\n" + segment.text
            last.issues = list(dict.fromkeys([*last.issues, *segment.issues]))
            last.referenced_images = [
                *last.referenced_images,
                *(
                    picture.model_copy(
                        update={"start": picture.start + shift, "end": picture.end + shift}
                    )
                    for picture in segment.referenced_images
                ),
            ]
        else:
            packed.append(segment.model_copy(update={"index": len(packed)}, deep=True))
    return replace(prepared, segments=packed)
