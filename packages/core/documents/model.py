"""A document, the pieces it is cut into, and what its analysis asserts, with evidence.

Every assertion points back at the words it rests on: a quote that is an exact
substring of one segment's text, and where it sits. See docs/DOCUMENTS-DESIGN.md.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

DocumentStatus = Literal["uploaded", "processing", "analyzed", "failed"]
DocumentStage = Literal["prepare", "extract", "resolve", "publish", "done"]
SegmentKind = Literal["page", "slide", "sheet", "section", "audio", "video"]


class Document(BaseModel):
    id: str
    project_id: str
    name: str
    media_type: str
    size: int = 0
    # The original's version its upload completed with: what every analysis of it and
    # the link to it read, a later PUT of the same key being another file. None: a
    # bucket that keeps no versions (the newest is read).
    file_version: str | None = None
    sha256: str = ""
    uploaded_by: str
    uploaded_at: datetime
    status: DocumentStatus = "uploaded"
    stage: DocumentStage | None = None
    # When its analysis last started: past its deadline processing, it failed.
    started_at: datetime | None = None
    segments: int = 0
    extracted: int = 0
    analysis_version: int | None = None
    error: str = ""
    # Of the current analysis, to list and place documents without reading each one.
    summary: str = ""
    # Concept -> how many of its instances the document names.
    concepts: dict[str, int] = {}
    # Batches of the current analysis whose extraction failed (the state machine's Map
    # caught it: a worker timed out), each with why: the analysis is of the others.
    failed_batches: dict[int, str] = {}


class Box(BaseModel):
    """A region of a page, as fractions of its width and height."""

    left: float
    top: float
    width: float
    height: float


class Block(BaseModel):
    text: str
    box: Box | None = None


FigureKind = Literal["chart", "table", "diagram", "photo", "screenshot", "other"]


class Figure(BaseModel):
    """A picture on the page, as the model reads it: what it shows and what it says."""

    kind: FigureKind
    title: str = ""
    description: str
    # What can be read off it: "7월 매출은 12억", "로그인 → 결제 → 완료".
    facts: list[str] = []


PageKind = Literal["content", "blank", "decorative"]


class PageAnalysis(BaseModel):
    """What the page is about, read from its image and text together."""

    # A blank or decorative page (a divider, a background) is described, not read.
    kind: PageKind = "content"
    document_type: str = ""  # 운영 계획서, 매출 보고서, 계약서 …
    purpose: str = ""
    summary: str
    figures: list[Figure] = []
    # What someone would look for on it: names, dates, amounts, identifiers, terms.
    key_information: list[str] = []
    uncertainties: list[str] = []
    model: str = ""


class Segment(BaseModel):
    index: int
    kind: SegmentKind
    # A page or slide number, or a time span in seconds for audio and video.
    page: int | None = None
    start_s: float | None = None
    end_s: float | None = None
    title: str = ""
    text: str
    blocks: list[Block] = []
    image_key: str | None = None
    analysis: PageAnalysis | None = None
    # Its text is yet to be read from its image (a scanned page): read on its own
    # (document_pipeline.read_page), and kept while `read_by` (the file's digest and what
    # read it: the vision model, its prompt, the OCR image) is still the one reading.
    unread: bool = False
    read_by: str = ""


class Evidence(BaseModel):
    segment: int
    quote: str
    # Where the quote sits in the segment's text: text[start:end] == quote.
    start: int
    end: int
    box: Box | None = None


class Attribute(BaseModel):
    name: str
    value: str
    evidence: Evidence


Resolution = Literal["key", "code", "term", "document", "none"]


class EntityLink(BaseModel):
    """Which instance of the ontology this is, and why that one."""

    # entity/{concept}/{key}: the same IRI as the database's, or a document entity's.
    iri: str | None = None
    by: Resolution = "none"
    # What matched: "dim_common_code 게임 코드 PC_ASTRARI", "용어 하늘별".
    reason: str = ""
    # The words that matched were the model's (it read a name it knew), not the
    # document's; the data confirmed the value.
    model_read: bool = False
    # Other instances it might be; a merge with one of them waits for review.
    candidates: list[str] = []


class DocumentEntity(BaseModel):
    id: str  # within the analysis: e1, e2, ...
    name: str
    aliases: list[str] = []
    # A concept of the ontology, or a proposed class (see `ClassProposal`).
    concept: str
    proposed_concept: bool = False
    attributes: list[Attribute] = []
    mentions: list[Evidence] = Field(min_length=1)
    link: EntityLink = EntityLink()


class DocumentRelation(BaseModel):
    id: str
    subject: str  # entity id
    # A relation of the ontology (its id), or a proposed relation's name.
    predicate: str
    proposed_predicate: bool = False
    label: str = ""
    object: str  # entity id
    evidence: Evidence


StatementKind = Literal["definition", "rule", "metric", "fact"]


class DocumentStatement(BaseModel):
    """What the document says a word means, or a rule of the business it states."""

    id: str
    kind: StatementKind
    term: str = ""
    text: str
    entities: list[str] = []
    evidence: Evidence


class ClassProposal(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,62}$")
    label: str
    description: str = ""
    parent: str | None = None
    evidence: list[Evidence] = Field(min_length=1)


class RelationProposal(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,62}$")
    label: str
    domain: str
    range: str
    evidence: list[Evidence] = Field(min_length=1)


class DocumentAnalysis(BaseModel):
    project_id: str
    document_id: str
    version: int
    created_at: datetime
    model: str
    prompt_version: str
    # The knowledge version whose concepts and relations the extraction was given.
    knowledge_version: int | None = None
    summary: str = ""
    entities: list[DocumentEntity] = []
    relations: list[DocumentRelation] = []
    statements: list[DocumentStatement] = []
    class_proposals: list[ClassProposal] = []
    relation_proposals: list[RelationProposal] = []
    # Assertions dropped because their quote is not in the document, with why.
    rejected: list[str] = []


class OutlineItem(BaseModel):
    """One segment, light: enough to list pages, pick one, and see where evidence is."""

    index: int
    kind: SegmentKind
    page: int | None = None
    start_s: float | None = None
    end_s: float | None = None
    title: str = ""
    has_image: bool = False
    summary: str = ""
    # How many mentions, relations and statements of the analysis rest on it.
    evidence: int = 0


class Outline(BaseModel):
    document_id: str
    analysis_version: int | None = None
    items: list[OutlineItem]
