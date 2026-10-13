"""Native readings of bundle documents, with original row references for case exports."""

import json
import re
from dataclasses import replace

from core.documents.bundle import CASE_MEDIA, csv_rows, csv_text, frontmatter, yaml_object
from core.documents.model import Segment, SourceLocation
from core.documents.prepare import (
    MAX_SECTION_CHARS,
    Prepared,
    UnsupportedDocument,
    _html,
    _sections,
    prepare,
)


def read_bundle_document(media_type: str, data: bytes) -> Prepared | None:
    """A collection's own reading of a file, or None for the standalone one (prepare)."""
    if media_type == "text/markdown":
        head, text = frontmatter(data)
        if not text.strip() and head:
            # A navigation or API page: its front matter is all it says.
            fields = {
                k: head[k] for k in ("title", "description", "apiReference", "menu") if head.get(k)
            }
            metadata = _sections(json.dumps(fields, ensure_ascii=False, indent=2, default=str))
            for segment in metadata.segments:
                segment.document_context = {"source_format": "metadata_only"}
                segment.issues.append("This page contains metadata/navigation only; no body text.")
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
        try:
            fields, rows = csv_rows(data)
        except ValueError:
            # Not a table (rows of another shape, a field too long): read as its text.
            try:
                return _sections(csv_text(data))
            except ValueError as error:
                raise UnsupportedDocument("CSV 파일을 글로 읽지 못했습니다.") from error
        return _sections(
            "\n\n".join(
                f"## Row {i}\n" + "\n".join(f"{k}: {r[k]}" for k in fields)
                for i, r in enumerate(rows, 2)
            )
        )
    if media_type != CASE_MEDIA:
        return None
    body = json.loads(data)
    segments = []

    def add(title: str, row: dict, path: str, fields: list[str] | None = None) -> None:
        values = row["values"]
        selected = fields or list(values)
        text = "\n".join(f"{k}: {_html(values[k])}" for k in selected if values.get(k))
        locations = [
            SourceLocation(path=path, row=row["row"], column=k, source_sha256=body["sources"][path])
            for k in selected
            if values.get(k)
        ]
        for segment in _sections(f"# {title}\n{text}").segments:
            segments.append(
                segment.model_copy(update={"index": len(segments), "source_locations": locations})
            )

    add(f"Case {body['case_number']}", body["case"], body["case_file"])
    if body.get("summary"):
        add("Structured case summary", body["summary"], body["summary_file"])
    for item in body["comments"]:
        row = item["values"]
        # The original description already has a source. Preserve its second occurrence's
        # location without interpreting it as a new support event.
        description = " ".join(
            _html(body["case"]["values"].get("Case__r.Description__c", "")).split()
        )
        repeated = " ".join(
            re.sub(
                r"^\s*\[Description\]\s*", "", _html(row.get("CommentBody__c", "")), flags=re.I
            ).split()
        )
        if row.get("IsCaseDescription__c", "").lower() == "true" and description == repeated:
            segments[0].source_locations.append(
                SourceLocation(
                    path=body["comments_file"],
                    row=item["row"],
                    column="CommentBody__c",
                    source_sha256=body["sources"][body["comments_file"]],
                )
            )
            continue
        add(f"Comment {row['Id']} · {row['CreatedDate']}", item, body["comments_file"])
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
