"""Physical column declarations written as separate table.column: description lines."""

import re

from core.analysis.field_dictionary import field_dictionary
from core.documents.markdown import code_lines
from core.documents.prepare import MAX_SECTION_CHARS, Prepared
from core.source_context.model import (
    PARSER_VERSION,
    Citation,
    Claim,
    Collection,
    Material,
    stable_id,
)

_NAME = r"[^\W\d]\w{0,127}"
_FIELD = re.compile(rf"^[ \t]*({_NAME})\.({_NAME})[ \t]*[:\uff1a][ \t]*(\S.*?)[ \t]*$")
# A quoted field label in the source itself is a synonym a writer may use.
_LABEL = re.compile(
    r"""^(?:full name|display name|label)[ \t]*:[ \t]*(['"])(.{1,120}?)\1(?:[.\s]|$)""", re.I
)
TEXT_DICTIONARIES = frozenset({"text/plain", "text/markdown"})


def qualified_collection_id(table: str) -> str:
    return stable_id("physical-table", table.casefold())


def material_parser(media_type: str) -> str:
    """Version only the prepared materials whose reader has changed."""
    return (
        PARSER_VERSION + "-qualified-fields-4"
        if media_type in TEXT_DICTIONARIES
        else PARSER_VERSION
    )


def with_qualified_fields(material: Material, prepared: Prepared) -> Material:
    """A declaration is a complete non-code line before the document was split."""
    whole = prepared.section_text
    lines = whole.splitlines(keepends=True)
    fenced = code_lines([line.rstrip("\r\n") for line in lines])
    headings = {}
    offset = 0
    for number, line in enumerate(lines):
        body = line.rstrip("\r\n")
        if (
            number not in fenced
            and len(body) <= MAX_SECTION_CHARS
            and (match := _FIELD.fullmatch(body))
            and (len(match[3]) <= 1000 or field_dictionary(match[3]) is not None)
        ):
            headings[offset] = match
        offset += len(line)
    if not headings:
        return material
    collections = {c.id: c for c in material.collections}
    claims = {c.id: c for c in material.claims}
    cursor = 0
    for segment in prepared.segments:
        if segment.origin != "native":
            continue
        native = segment.source_text if segment.source_text is not None else segment.text
        if not native or not segment.text.startswith(native):
            continue
        position = whole.find(native, cursor)
        if position < 0:
            continue
        cursor = position + len(native)
        offset = 0
        for line in native.splitlines(keepends=True):
            start = offset
            offset += len(line)
            quote = line.rstrip("\r\n")
            match = headings.get(position + start)
            if (
                not match
                or match.string != quote
                or any(s.start < start + len(quote) and start < s.end for s in segment.generated)
            ):
                continue
            table, column, meaning = match.groups()
            collection = qualified_collection_id(table)
            collections.setdefault(collection, Collection(id=collection, name=table))
            ref = material.ref
            id = stable_id(
                ref.document_id,
                str(ref.analysis_version),
                "field",
                table.casefold(),
                column.casefold(),
                meaning,
            )
            label = _LABEL.match(meaning)
            if id not in claims:
                claims[id] = Claim(
                    id=id,
                    collection=collection,
                    path=["k:" + column],
                    physical_name=column,
                    description=meaning,
                    synonyms=[label[2]] if label else [],
                    citation=Citation(
                        document_id=ref.document_id,
                        analysis_version=ref.analysis_version,
                        segment=segment.index,
                        start=start,
                        end=start + len(quote),
                        quote=quote,
                    ),
                )
    return material.model_copy(
        update={"collections": list(collections.values()), "claims": list(claims.values())}
    )
