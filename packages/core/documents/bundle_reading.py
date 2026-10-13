"""Native readings of bundle documents, with original row references for case exports."""

import json
import re

from core.documents.bundle import CASE_MEDIA, csv_rows, frontmatter, yaml_object
from core.documents.model import Segment, SourceLocation
from core.documents.prepare import MAX_SECTION_CHARS, Prepared, _html, _sections


def read_bundle_document(media_type: str, data: bytes) -> Prepared | None:
    prepared = _read_bundle_document(media_type, data)
    if prepared is None or media_type == CASE_MEDIA:
        return prepared
    packed: list[Segment] = []
    for segment in prepared.segments:
        if packed and len(packed[-1].text) + len(segment.text) + 2 <= MAX_SECTION_CHARS:
            packed[-1].text += "\n\n" + segment.text
            packed[-1].issues = list(dict.fromkeys([*packed[-1].issues, *segment.issues]))
        else:
            packed.append(segment.model_copy(update={"index": len(packed)}))
    return Prepared(segments=packed)


def _read_bundle_document(media_type: str, data: bytes) -> Prepared | None:
    if media_type == "text/markdown":
        head, text = frontmatter(data)
        # Template wrappers are presentation; their nested prose is evidence.
        text = re.sub(r'\{\{[<%]\s*(?:relref|ref)\s+"([^"]+)"\s*[%>]\}\}', r"\1", text)
        text = re.sub(
            r"\{\{[<%]\s*(note|warning|caution|important)\b[^}]*[%>]\}\}", r"\n[\1]\n", text
        )
        text = re.sub(
            r'\{\{[<%]\s*(?:tab|accordion)\s+[^}]*?(?:tab-name|title|heading)="([^"]+)"[^}]*[%>]\}\}',
            r"\n### \1\n",
            text,
        )
        text = re.sub(r"\{\{[<%].*?[%>]\}\}", "", text, flags=re.S)
        text = _html(text) if re.search(r"<(?:div|table|p|ul|h[1-6])\b", text) else text
        if not text.strip() and head:
            fields = {
                k: head[k] for k in ("title", "description", "apiReference", "menu") if head.get(k)
            }
            metadata = _sections(json.dumps(fields, ensure_ascii=False, indent=2, default=str))
            for segment in metadata.segments:
                segment.document_context = {"source_format": "metadata_only"}
                segment.issues.append("This page contains metadata/navigation only; no body text.")
            return metadata
        return _sections(text)
    if media_type == "text/html":
        return _sections(_html(data.decode("utf-8-sig")))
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
        fields, rows = csv_rows(data)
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
