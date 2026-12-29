"""A document, the pieces it is cut into, and what its analysis asserts, with evidence.

Every assertion points back at the words it rests on: a quote that is an exact
substring of one segment's text, and where it sits. See docs/engineering/sources-and-documents.md.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.documents.evidence_index import EvidenceMembership, read_membership
from core.knowledge.model import TextForm

DocumentStatus = Literal["uploaded", "processing", "analyzed", "failed"]
# A stored stage is one the release before reads too: one it does not know fails every
# document of the project as it lists them (the release before takes these five). Steps added
# since are said beside it (Document.step).
DocumentStage = Literal["prepare", "extract", "resolve", "publish", "done"]
# Within "resolve": the document read whole, then its search index made.
DocumentStep = Literal["summarize", "index"]
SegmentKind = Literal["page", "slide", "sheet", "section", "audio", "video"]
EvidenceOrigin = Literal["native", "ocr", "vision", "rendered"]


class DocumentQuality(BaseModel):
    """What was actually read; a completed job can still contain unread content."""

    # Keep "status" unique to Document: legacy conditional writes inspect that key.
    state: Literal["complete", "partial", "failed"] = "complete"
    segments: int = 0
    described: int = 0
    images: int = 0
    tables: int = 0
    cells: int = 0
    issues: list[str] = []
    # What the reader should know of the reading that is no failure of it, said once for
    # the document ("이미지 3개는 함께 올라오지 않아 …"): shown quietly, never partial.
    notes: list[str] = []


class DocumentPublication(BaseModel):
    """Published metadata retained while a new attempt is in progress."""

    analysis_version: int
    content_version: int | None = None
    segments: int = 0
    summary: str = ""
    quality: DocumentQuality | None = None
    file_version: str | None = Field(default=None, exclude_if=lambda value: value is None)
    sha256: str = Field(default="", exclude_if=lambda value: not value)


class DocumentSource(BaseModel):
    """Where a collection's document came from: its path in the folder (structure, no
    meaning by its name), what kind of file it is read as, and its free-form metadata
    (its front matter, a manifest's columns: strings, bounded by core.documents.bundle)."""

    collection_id: str
    fingerprint: str = ""
    import_id: str
    path: str
    title: str = ""
    document_type: str = ""
    metadata: dict[str, str] = {}
    referenced_media: bool = False
    inputs: list[str] = []
    # Server-owned source lineage, collected once when preparing an import.
    previous_document_ids: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)
    # How the document is read, when the server that wrote its file said so: a web
    # page's tier (core.web.tiers; C and D by code, A and B each by its tier's model).
    # Never taken from a file's own metadata: a folder's names mean nothing by themselves.
    reading: str = Field(default="", exclude_if=lambda value: not value)


class SourceLocation(BaseModel):
    path: str
    row: int | None = None
    column: str = ""
    source_sha256: str = ""


class DocumentKnowledgeBasis(BaseModel):
    """None version means explicitly no knowledge; no basis object means a legacy job."""

    model_config = ConfigDict(frozen=True)

    version: int | None = Field(default=None, ge=1)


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
    step: DocumentStep | None = None
    # When its analysis last started: past its deadline processing, it failed. A queued
    # document's is when it was queued; its turn starts it again (document_queue).
    started_at: datetime | None = None
    # Its place in the analysis queue while it waits its turn (processing, not begun):
    # the queue serves tickets in order, one document at a time. None once begun.
    queue_ticket: int | None = None
    # What the person who asked for the current analysis wants it to look for (an editor's
    # words, given when analyzing again): read with every segment as its
    # document_context's `reader_instructions`. Additive: a release before ignores it.
    instructions: str = ""
    segments: int = 0
    extracted: int = 0
    analysis_version: int | None = None
    error: str = ""
    # Of the current analysis, to list and place documents without reading each one.
    summary: str = ""
    # Concept -> how many of its instances the document names.
    concepts: dict[str, int] = {}
    # Of the current analysis, each of the project's other languages its words are
    # `ready` or still `preparing` in (DocumentAnalysis.texts): counted for the project
    # without reading each analysis. Empty: not said (published before it was, or a
    # project of one language). Additive: a release before ignores it.
    texts: dict[str, Literal["ready", "preparing"]] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    # Server-owned negative membership proof for exactly analysis_version. None
    # (including an invalid/unknown stored receipt) keeps the full graph search.
    evidence_index: EvidenceMembership | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # Batches of the current analysis whose extraction failed (the state machine's Map
    # caught it: a worker timed out), each with why: the analysis is of the others.
    failed_batches: dict[int, str] = {}
    quality: DocumentQuality | None = None
    # New analyses pin their pages and segments; old records use their original keys.
    content_version: int | None = None
    processing_version: int = 0
    processing_started_at: datetime | None = None
    # The collection import whose turn is reading it (set as its turn begins): what its
    # model calls cost is that import's, held to its budget. A page a later import reads
    # again keeps the import it came by (`source`); its reading is the later one's.
    spend_import: str = Field(default="", exclude_if=lambda value: not value)
    # Frozen at admission and retained across queue claims/retries. Successful
    # publication leaves its record beside the analysis and clears this active input.
    knowledge_basis: DocumentKnowledgeBasis | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    previous_publication: DocumentPublication | None = None
    search_indexed: bool = False
    # The index the current version's vectors are in (document_search.VECTORS); "" for one
    # indexed only in the shard files an earlier release searched, until they are loaded.
    search_index: str = ""
    source: DocumentSource | None = None
    claims_withheld: bool = Field(default=False, exclude_if=lambda value: not value)

    @field_validator("evidence_index", mode="before")
    @classmethod
    def optional_evidence_index(cls, value: object) -> EvidenceMembership | None:
        return read_membership(value)

    def publication(self) -> DocumentPublication | None:
        if self.analysis_version is None:
            return None
        return DocumentPublication(
            analysis_version=self.analysis_version,
            content_version=self.content_version,
            segments=self.segments,
            summary=self.summary,
            quality=self.quality.model_copy(deep=True) if self.quality else None,
            file_version=self.file_version,
            sha256=self.sha256,
        )


class Box(BaseModel):
    """A region of a page, as fractions of its width and height."""

    left: float
    top: float
    width: float
    height: float


class Block(BaseModel):
    """A line of a segment: where it is on its page, or when it is said in a recording."""

    text: str
    box: Box | None = None
    # A recording's line (core.documents.transcript): when it starts and ends, in seconds.
    # Additive: a release before reads the line without them.
    start_s: float | None = Field(default=None, exclude_if=lambda value: value is None)
    end_s: float | None = Field(default=None, exclude_if=lambda value: value is None)


FigureKind = Literal["chart", "table", "diagram", "photo", "screenshot", "other"]


class Figure(BaseModel):
    """A picture on the page, as the model reads it: what it shows and what it says."""

    kind: FigureKind
    title: str = ""
    description: str
    # What can be read off it: "7월 매출은 12억", "로그인 → 결제 → 완료".
    facts: list[str] = []
    box: Box | None = None


PageKind = Literal["content", "blank", "decorative"]


class PageCheck(BaseModel):
    """A bounded additional reading, including why and which image area it examined."""

    question: str
    answer: str = ""
    box: Box | None = None
    rotation: int = 0
    status: Literal["read", "failed", "refused"] = "read"


class RegionTranscription(BaseModel):
    text: str
    box: Box | None = None
    uncertain: bool = False


class PageAnalysis(BaseModel):
    """What the page is about, read from its image and text together."""

    # A blank or decorative page (a divider, a background) is described, not read.
    kind: PageKind = "content"
    document_type: str = ""  # e.g. 운영 계획서, 매출 보고서, 계약서
    purpose: str = ""
    summary: str
    figures: list[Figure] = []
    # What someone would look for on it: names, dates, amounts, identifiers, terms.
    key_information: list[str] = []
    uncertainties: list[str] = []
    model: str = ""
    status: Literal["complete", "partial", "failed"] = "complete"
    checks: list[PageCheck] = []
    transcriptions: list[RegionTranscription] = []


class DocumentCell(BaseModel):
    """Spreadsheet values remain separate from formulas and their last cached result."""

    address: str
    value: str = ""
    formula: str = ""
    cached_value: str | None = None
    number_format: str = ""
    comment: str = ""
    start: int = 0
    end: int = 0


class GeneratedSpan(BaseModel):
    """The searchable text includes visual readings, explicitly marked as such."""

    start: int
    end: int
    origin: EvidenceOrigin = "vision"
    box: Box | None = None


class ReferencedImage(BaseModel):
    """A picture a text refers to that the upload does not include (a Markdown file's
    `![alt](src)`): only its alt text is there to read. start:end is the reference in the
    segment's text."""

    src: str
    alt: str = ""
    start: int = 0
    end: int = 0


class Segment(BaseModel):
    document_context: dict[str, str | bool] = {}
    source_locations: list[SourceLocation] = []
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
    # `text` is a backwards-compatible searchable view; this is the unaugmented reading.
    source_text: str | None = None
    origin: EvidenceOrigin = "native"
    generated: list[GeneratedSpan] = []
    cells: list[DocumentCell] = []
    merged_ranges: list[str] = []
    issues: list[str] = []
    # Of its issues, those a rendering of its page resolves (a chart's or a shape's visual
    # layout): dropped when the page is rendered beside it (rendering.combine_rendering),
    # by this mark, never by their words. Additive: a release before reads it without.
    render_resolves: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)
    # The pictures its text refers to that were not uploaded with it.
    referenced_images: list[ReferencedImage] = []
    # What made its text from the file, when that is more than reading it (a Markdown
    # file's site syntax rendered away: core.documents.markdown.VERSION); "" before.
    prepared_by: str = ""


class PageSpot(BaseModel):
    """Where an Office document's own words are drawn on its rendered page: the page's
    segment and the quote's region on it."""

    segment: int
    box: Box


class Evidence(BaseModel):
    segment: int
    quote: str
    # Where the quote sits in the segment's text: text[start:end] == quote.
    start: int
    end: int
    box: Box | None = None
    origin: EvidenceOrigin = "native"
    # A quote of an Office file's own text (no box of its own), found on the page its
    # rendering drew it (core.documents.rendering.on_rendered_pages). Additive: a release
    # before reads the evidence without it.
    page: PageSpot | None = Field(default=None, exclude_if=lambda value: value is None)


class Attribute(BaseModel):
    name: str
    value: str
    evidence: Evidence
    # Whether the reading model said the value tells this one thing from others of its
    # kind (an id, a code, an e-mail): what joins two documents' namesakes
    # (core.project_graph.namesakes). Additive: an attribute read before says none.
    identifies: bool = Field(default=False, exclude_if=lambda value: not value)


Resolution = Literal["key", "code", "term", "document", "none"]


class EntityLink(BaseModel):
    """Which instance of the ontology this is, and why that one."""

    # entity/{concept}/{key}: the same IRI as the database's, or a document entity's.
    iri: str | None = None
    by: Resolution = "none"
    # What matched: "dim_common_code 게임 코드 G001", "용어 하늘별".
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


class StatementShape(BaseModel):
    """What the reading model said of a statement's shape, beside its words (extract:
    ExtractedStatement), each word kept only where the statement holds it (extract.
    shape_of). Code reads a definition by these, never by the words of its text."""

    # It says what it lists is not what it means, or is not done (제외, 외의, except;
    # "포함하지 않는다"): a saying turned around.
    negated: bool = False
    # The other word of the document this one is the rest of (기타 장르: 주요 장르를 제외한
    # 나머지 장르 -> 주요 장르), as written; "" when it is none's rest.
    complement_of: str = ""
    # The items it defines its word as (핵심 지표는 매출, 대여 건수, 미반납 건수이다), each
    # as written; none when it lists none.
    items: list[str] = []
    # Other names it says its word has (X/Y, "X라고도 한다", "X 서비스": X), as written.
    synonyms: list[str] = []
    # Its word names the reader's own organization ("우리 회사", "당사", "our company"):
    # what it means depends on who reads it.
    requester_relative: bool = False


class ExampleApart(BaseModel):
    """What the case a document works out in numbers comes to by the document's own rule, where
    that is another number than the one it writes (core.documents.example_checks)."""

    by_rule: str
    written: str


class DocumentStatement(BaseModel):
    """What the document says a word means, or a rule of the business it states."""

    id: str
    kind: StatementKind
    term: str = ""
    text: str
    entities: list[str] = []
    evidence: Evidence
    # Its shape as the reading model said it (StatementShape). None: an analysis before
    # 2026-12-03, or a statement no model read (an overview's finding): its definition is
    # read as its words only, never by instances, items or another word's rest. Additive.
    shape: StatementShape | None = Field(default=None, exclude_if=lambda value: value is None)
    # Its word and text in the project's other languages, prepared when the analysis is
    # (core.documents.texts): language -> form (label: the term, description: the text).
    # Additive: a release before reads the statement without them.
    i18n: dict[str, TextForm] = Field(default_factory=dict, exclude_if=lambda value: not value)
    # The formula its segment writes for its word, as written ("Volatility-Adjusted Spread =
    # \\frac{Spread Percentage}{volmeter \\times 0.1}, ..."), found by code in the segment's
    # text (core.knowledge.written_formula), never the reading model's words for it. Its
    # own segment's line: none where no line writes one. Additive: absent, none.
    formula: str = Field(default="", exclude_if=lambda value: not value)
    # Whether its text was put for the reading model's own, by which the case the page works out
    # in numbers comes to another number than the page writes (core.documents.example_checks).
    # Additive: absent, it is what was read.
    reworded: bool = Field(default=False, exclude_if=lambda value: not value)
    # Of a word the document works out in numbers and rules of otherwise: which of the two it
    # is, only its owner can say. Additive: absent, it says one thing of it.
    example_apart: ExampleApart | None = Field(default=None, exclude_if=lambda v: v is None)


class ClassProposal(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,62}$")
    label: str
    description: str = ""
    parent: str | None = None
    evidence: list[Evidence] = Field(min_length=1)
    i18n: dict[str, TextForm] = Field(default_factory=dict, exclude_if=lambda value: not value)


class RelationProposal(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,62}$")
    label: str
    domain: str
    range: str
    evidence: list[Evidence] = Field(min_length=1)
    i18n: dict[str, TextForm] = Field(default_factory=dict, exclude_if=lambda value: not value)


class DocumentFinding(BaseModel):
    text: str
    evidence: list[Evidence] = Field(min_length=1)


class DocumentOverview(BaseModel):
    document_type: str = ""
    purpose: str = ""
    topics: list[str] = []
    findings: list[DocumentFinding] = []
    # Declarations are not document instances; show what a schema actually contains.
    schema_tables: int = 0
    schema_fields: int = 0
    schema_names: list[str] = []
    method: Literal["grounded", "structural", "fallback"] = "fallback"
    issues: list[str] = []
    model: str = ""
    prompt_version: str = ""


class PreparedTexts(BaseModel):
    """Which of the project's languages an analysis's words are prepared in (core.documents.
    texts): `base`, the language it was written in; each other one `ready` (every item has
    its words there) or `preparing` (some still missing: a screen says so, never showing the
    base words as if they were that language's)."""

    base: str
    languages: dict[str, Literal["ready", "preparing"]] = {}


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
    overview: DocumentOverview | None = None
    quality: DocumentQuality | None = None
    content_version: int | None = None
    search_indexed: bool = False
    # The summary in the project's other languages (description: the summary), and which
    # languages its words are prepared in. Additive: None and empty before.
    summary_i18n: dict[str, TextForm] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    texts: PreparedTexts | None = Field(default=None, exclude_if=lambda value: value is None)
    # The words of its pages' readings, as the segments hold them when it is published
    # (core.documents.texts.page_words): by text id ("page/3/summary"), what its words in
    # other languages are prepared for. Additive: absent, none.
    page_words: dict[str, str] = Field(default_factory=dict, exclude_if=lambda value: not value)
    # The forms of its other words (core.documents.texts: its overview, its relations'
    # labels, its attributes' names, its pages' readings), by text id and language.
    document_texts: dict[str, dict[str, TextForm]] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )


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
