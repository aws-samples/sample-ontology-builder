"""Plain descriptions, physical bindings and the decisions made about them.

These are artifacts of a source, not additions to its large connection record.
Unconfirmed declarations never become executable SQL or access-control rules.
"""

import hashlib
import json
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

FORMAT: Literal[1] = 1
# Part of a prepared Material's key (source_context_objects.material_key): a new reader
# prepares again what an older one prepared. 2: code tables (code_table), in every
# workbook, whatever it is attached as. 3: a code table's sheet or section as its
# collections' scope (schema_sheet). Claim, and so binding, ids do not depend on it.
PARSER_VERSION = "source-context-3"
Purpose = Literal["schema", "glossary", "guide"]
BindingStatus = Literal["exact", "structural", "ambiguous", "conflict", "unavailable"]
FieldKind = Literal["value", "array_length", "empty_object", "system"]


class ContextError(ValueError):
    """A safe explanation of why the supplied descriptions cannot be used."""


class ContextModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MaterialInput(ContextModel):
    document_id: str = Field(min_length=1, max_length=180)
    purpose: Purpose


class MaterialRef(MaterialInput):
    analysis_version: int
    file_version: str | None = None
    sha256: str = ""
    parser_version: str = PARSER_VERSION
    name: str = ""


class Citation(ContextModel):
    document_id: str = ""
    analysis_version: int = 0
    segment: int
    quote: str
    start: int
    end: int
    sheet: str = ""
    row: int | None = None
    cell: str = ""


class Collection(ContextModel):
    id: str
    group: str = ""
    service: str = ""
    name: str
    label: str = ""
    description: str = ""


class Claim(ContextModel):
    id: str
    collection: str
    kind: Literal["field", "table", "term", "rule"] = "field"
    # k: names are literal object keys; [] marks traversal through an array.
    path: list[str] = []
    physical_name: str = ""
    declared_type: str = ""
    description: str = ""
    key_note: str = ""
    term: str = ""
    synonyms: list[str] = []
    citation: Citation


class Material(ContextModel):
    format_version: Literal[1] = FORMAT
    ref: MaterialRef
    collections: list[Collection] = []
    claims: list[Claim] = []
    warnings: list[str] = []


class UploadOrigin(ContextModel):
    relative_path: str = Field(default="", max_length=1024)
    service: str = Field(default="", max_length=120)
    region: str = Field(default="", max_length=120)
    collection: str = Field(default="", max_length=180)

    @field_validator("relative_path")
    @classmethod
    def relative(cls, value: str) -> str:
        from pathlib import PurePosixPath

        value = value.replace("\\", "/")
        if (
            value.startswith("/")
            or ".." in PurePosixPath(value).parts
            or (len(value) > 1 and value[1] == ":")
            or any(ord(char) < 32 for char in value)
        ):
            raise ValueError("원본 경로는 상위 폴더를 벗어나지 않는 상대 경로여야 합니다.")
        return value


class Dataset(ContextModel):
    id: str
    source_id: str
    upload_id: str = ""
    file_name: str = ""
    origin: UploadOrigin = UploadOrigin()
    root_table: str
    tables: list[str]
    # Chosen by its person, or automatically on clear name and field evidence
    # (source_context.match); never on a similar name alone.
    collection_id: str | None = None
    suggested_collections: list[str] = []


class PhysicalField(ContextModel):
    table: str
    column: str
    type: str
    path: list[str] = []
    kind: FieldKind = "value"


class TableOrigin(ContextModel):
    table: str
    path: list[str] = []
    parent_table: str | None = None
    fields: list[PhysicalField]
    complete: bool = True
    # A warehouse's own columns, not JSON lineage: a declared path meets them flattened
    # and lower-cased (source_context.match.flattened). Read anew, never stored.
    flattened: bool = False


class Target(ContextModel):
    dataset: str
    table: str
    column: str | None = None
    path: list[str] = []
    type: str = ""


class Binding(ContextModel):
    id: str
    material: str
    claim: Claim
    collection: Collection
    status: BindingStatus
    targets: list[Target] = []
    reason: str = ""
    accepted: bool = False
    conflicts: list[str] = []
    resolved: bool = False


class CollectionChoice(ContextModel):
    dataset: str
    collection: str | None
    service: str | None = Field(default=None, max_length=120)
    region: str | None = Field(default=None, max_length=120)
    # False: only the scope (service, region) is the person's; the collection stays the
    # one chosen automatically, and follows the evidence when it changes.
    pin: bool = True


NameRelation = Literal["exact", "service", "suffix", "prefix", "none"]
MatchBasis = Literal["auto", "person", "ambiguous", "suggested", "none"]


class CollectionEvidence(ContextModel):
    """Why a collection may describe a dataset: what a reviewer is shown, and what decided."""

    collection: str
    # exact: the file is the collection's name; service: the collection's name after a
    # prefix that ends with its service or group (`kai_` for KAI); suffix/prefix: the
    # name at either end of the file's name, on a word boundary.
    name: NameRelation = "none"
    # The collection's declared fields found at the same paths in the dataset, of them.
    matched: int = 0
    declared: int = 0
    # The dataset's value fields a declaration names exactly, of them.
    covered: int = 0
    fields: int = 0
    # Matched fields whose declared type is another kind than the column's.
    incompatible: int = 0
    # The same as matched/declared, over the fields few collections declare (not `id`).
    distinct_matched: int = 0
    distinct_declared: int = 0
    # The file's name or upload names another service than the collection's.
    other_service: bool = False
    score: float = 0


class DatasetMatch(ContextModel):
    dataset: str
    basis: MatchBasis
    collection: str | None = None
    # Best first; for `ambiguous` the close ones, for `suggested` the one proposed.
    candidates: list[CollectionEvidence] = []


class ContextMatches(ContextModel):
    """How each dataset's collection was chosen, beside the bound context it describes.

    Kept in an artifact of its own: a release that reads the bound context reads it
    unchanged, and one that does not know this file ignores it."""

    format_version: Literal[1] = FORMAT
    body_digest: str
    # The person's own choices, carried into every later binding of this draft.
    choices: list[CollectionChoice] = []
    datasets: list[DatasetMatch] = []


class TermChoice(ContextModel):
    term: str = Field(min_length=1, max_length=200)
    meaning: str = Field(min_length=1, max_length=4000)
    synonyms: list[str] = Field(default=[], max_length=30)
    # These are logical collections, including ones not uploaded yet.
    collections: list[str] = Field(default=[], max_length=50)
    citation: Citation | None = None
    # All supporting locations; citation remains the representative for older clients.
    citations: list[Citation] = Field(default=[], exclude_if=lambda value: not value)
    requirement: Literal["definition", "resource", "definition_required", "lifetime"] = "definition"
    # A person's confirmation of the documented lifetime guarantee, not inferred from
    # a status label or an empty sample. Evidence names accepted physical bindings.
    proof: Literal["unknown", "first_event", "initial_state", "complete_history"] = "unknown"
    evidence_bindings: list[str] = Field(default=[], max_length=20)


class BoundContext(ContextModel):
    format_version: Literal[1] = FORMAT
    source_id: str
    catalog_key: str
    materials: list[MaterialRef]
    datasets: list[Dataset]
    collections: list[Collection]
    bindings: list[Binding]
    terms: list[TermChoice] = []
    warnings: list[str] = []

    def digest(self) -> str:
        return digest(self.model_dump(mode="json"))


class Revision(ContextModel):
    format_version: Literal[1] = FORMAT
    id: str
    project_id: str
    source_id: str
    created_at: datetime
    created_by: str
    context: BoundContext


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def stable_id(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:24]
