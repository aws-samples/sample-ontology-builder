"""Read segments into typed assertions of the ontology, each resting on a quote.

The model gets the ontology as it is (concepts, the relation types people approved,
the project's terms, the names of known instances) and writes what the text says in
those terms: entities of a concept, relations of a type, definitions and rules. What
it cannot say in them it proposes (a new concept, a new relation type).

Every assertion carries a quote. `validate` finds the quote in the segment's text,
deterministically; an assertion whose words are not in the document is dropped and
named in `rejected`.
"""

import json
import logging
import re
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from core.bedrock import LONG_OUTPUT_TOKENS
from core.documents.layout import box_of
from core.documents.model import (
    Attribute,
    ClassProposal,
    DocumentEntity,
    DocumentRelation,
    DocumentStatement,
    Evidence,
    RelationProposal,
    Segment,
    StatementKind,
    StatementShape,
)
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.written_formula import another_says, titled_formula, written_formula
from core.languages import LANGUAGE_NAMES
from core.prompts import text
from core.untrusted import BLOCK

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "bedrock_invoke": ("api", "worker"),
}


PROMPT_VERSION = "documents-extract-7"
MAX_KNOWN_NAMES = 40
# The least text a cut extraction is split down to (extract_split): one segment's text in
# a piece shorter than this, still cut, fails the batch.
MIN_PIECE_CHARS = 1_000

log = logging.getLogger(__name__)


class Quote(BaseModel):
    segment: int = Field(description="조각 번호(index)")
    quote: str = Field(
        description="그 조각 원문 그대로의 짧은 구절(5~200자). 바꾸거나 요약하지 않는다"
    )


# A quote given as bare words is found in the batch's segments, the same way.
Cited = Quote | str


class NewConcept(BaseModel):
    name: str = Field(description="영문 snake_case, 예: team, policy, event")
    label: str = Field(description="한국어 이름")
    description: str = Field(description="이 개념이 무엇인지 한 문장")
    parent: str | None = Field(default=None, description="더 넓은 기존 개념 이름, 없으면 null")


class ExtractedAttribute(BaseModel):
    name: str = Field(description="속성 이름(한국어), 예: 출시일, 담당자, 가격")
    value: str
    quote: Cited
    identifies: bool = Field(
        default=False,
        description="이 값이 같은 종류의 다른 것과 이것 하나를 가려내는 값일 때만 true(식별 "
        "번호, 코드, 아이디, 이메일 주소처럼 하나에 하나). 직급·부서·지역처럼 여럿이 함께 "
        "가질 수 있는 값은 false",
    )


class ExtractedEntity(BaseModel):
    ref: str = Field(description="이 답 안에서의 id, 예: e1")
    name: str = Field(description="문서에 쓰인 대표 이름")
    aliases: list[str] = Field(default=[], description="문서에 쓰인 다른 이름·약칭·코드")
    concept: str = Field(
        description="온톨로지 개념 이름(concepts의 name), 새 개념이면 new_concept.name"
    )
    new_concept: NewConcept | None = Field(
        default=None, description="기존 개념 어디에도 맞지 않을 때만"
    )
    attributes: list[ExtractedAttribute] = []
    mentions: list[Cited] = Field(min_length=1)


class NewRelation(BaseModel):
    name: str = Field(description="영문 snake_case 동사구, 예: operates, released_in")
    label: str = Field(description="한국어, 예: 운영한다")
    description: str = ""
    domain: str = Field(description="주어 개념 이름")
    range: str = Field(description="목적어 개념 이름")


class ExtractedRelation(BaseModel):
    subject: str = Field(description="주어 개체의 ref")
    predicate: str = Field(description="relation_types의 name, 새 관계면 new_relation.name")
    new_relation: NewRelation | None = None
    object: str = Field(description="목적어 개체의 ref")
    quote: Cited


class ExtractedStatement(BaseModel):
    kind: StatementKind = Field(
        description="definition=용어의 뜻, rule=업무 규칙·기준, metric=지표 계산법, "
        "fact=그 밖의 중요한 사실"
    )
    term: str = Field(
        default="", description="정의·지표가 뜻을 정하는, 문서에 쓰인 그 말. 그 밖에는 빈 값"
    )
    text: str = Field(description="문서가 말하는 것을 한국어 한 문장으로")
    entities: list[str] = Field(default=[], description="관련 개체 ref")
    quote: Cited
    negated: bool = Field(
        default=False,
        description="진술이 나열한 것을 그 말에서 빼거나(제외, 외의, 나머지) 그 일을 하지 않는다·"
        "금지한다고 말하면 true",
    )
    complement_of: str = Field(
        default="",
        description="이 말이 문서가 정의한 다른 말을 뺀 나머지로 정의되면 그 다른 말(문서에 "
        "쓰인 그대로). 그 밖에는 빈 값",
    )
    items: list[str] = Field(
        default=[],
        description="정의가 그 말을 둘 이상의 항목(지표·값·구성원)으로 정하면 각 항목, 문서에 "
        "쓰인 그대로. 그 밖에는 빈 목록",
    )
    synonyms: list[str] = Field(
        default=[],
        description="문서가 그 말의 다른 이름이라고 하는 말(X/Y, 'X라고도 한다', 'X 서비스'의 "
        "X), 문서에 쓰인 그대로",
    )
    requester_relative: bool = Field(
        default=False,
        description="그 말이 읽는 사람의 소속(우리 회사, 당사, our company)을 가리켜 누가 "
        "읽느냐에 따라 뜻이 달라지면 true",
    )


class Extraction(BaseModel):
    summary: str = Field(description="이 조각들이 말하는 것, 한국어 2~4문장")
    entities: list[ExtractedEntity] = []
    relations: list[ExtractedRelation] = []
    statements: list[ExtractedStatement] = []


def system() -> str:
    return text("documents/extract/system")


def system_for(language: str) -> str:
    """The rules for a project whose knowledge is written in `language`: Korean's are the
    prompt's own, as they are."""
    if language == "ko":
        return system()
    return system().replace("texts in Korean.", f"texts in {LANGUAGE_NAMES[language][0]}.")


def tool_spec(language: str = "ko") -> dict[str, Any]:
    schema = Extraction.model_json_schema()
    schema.pop("title", None)
    if language != "ko":
        # Each field's language, said in the schema's own words (한국어 -> 영어, 일본어).
        said = json.dumps(schema, ensure_ascii=False).replace("한국어", LANGUAGE_NAMES[language][1])
        schema = json.loads(said)
    return {
        "toolSpec": {
            "name": "record_extraction",
            "description": "Record what the segments say, as ontology assertions with quotes.",
            "inputSchema": {"json": schema},
        }
    }


def ontology_context(snapshot: KnowledgeSnapshot | None) -> dict[str, Any]:
    """What the model may say things in: concepts, relation types, terms, known names."""
    if snapshot is None:
        return {"concepts": [], "relation_types": [], "terms": [], "known_names": {}}
    labels = {c.name: c.label for c in snapshot.concepts}
    return {
        "concepts": [
            {
                "name": c.name,
                "label": c.label,
                **({"synonyms": c.synonyms} if c.synonyms else {}),
                **({"description": c.description} if c.description else {}),
            }
            for c in snapshot.concepts
        ],
        "relation_types": [
            {"name": r.name, "label": r.label, "domain": r.domain, "range": r.range}
            for r in snapshot.relation_types
        ],
        "database_relations": sorted(
            {
                f"{labels.get(r.subject, r.subject)} → {labels.get(r.object, r.object)} ({r.label})"
                for r in snapshot.concept_relations
            }
        ),
        "terms": [{"term": t.term, "meaning": t.meaning} for t in snapshot.terms],
        "known_names": {
            concept: names[:MAX_KNOWN_NAMES]
            for concept, names in known_names(snapshot).items()
            if names
        },
    }


def known_names(snapshot: KnowledgeSnapshot) -> dict[str, list[str]]:
    """Names and codes of a concept's instances the knowledge holds: the code lists of
    the columns that name it, and the values seen in them."""
    domains = {d.id: d for d in snapshot.code_domains}
    tables = {t.id: t for t in snapshot.tables}
    found: dict[str, list[str]] = {}
    for concept in snapshot.concepts:
        names: list[str] = []
        for binding in concept.bindings:
            if len(binding.columns) != 1 or binding.table not in tables:
                continue
            column = next(
                (c for c in tables[binding.table].columns if c.name == binding.columns[0]), None
            )
            if column is None:
                continue
            domain = domains.get(column.code_domain or "")
            if domain:
                names += [f"{name} ({code})" for code, name in domain.values.items()]
            names += column.values
        found[concept.name] = list(dict.fromkeys(names))
    return found


def payload(segments: list[Segment], context: dict[str, Any]) -> dict[str, Any]:
    return {
        "ontology": context,
        "segments": [
            {
                "index": s.index,
                **({"page": s.page} if s.page is not None else {}),
                **({"title": s.title} if s.title else {}),
                **({"document_context": s.document_context} if s.document_context else {}),
                **(
                    {
                        "page": {
                            "document_type": s.analysis.document_type,
                            "summary": s.analysis.summary,
                            "key_information": s.analysis.key_information,
                        }
                    }
                    if s.analysis and s.analysis.kind == "content"
                    else {}
                ),
                "text": s.text,
            }
            for s in segments
        ],
    }


Invoke = Callable[[dict[str, Any]], dict[str, Any]]


def bedrock_invoke(client: Any, model_id: str, language: str = "ko") -> Invoke:
    """The model asked to read segments, its words written in `language` (the project's
    base language)."""

    def invoke(body: dict[str, Any]) -> dict[str, Any]:
        return client.converse(
            modelId=model_id,
            system=[{"text": system_for(language)}, BLOCK],
            messages=[
                {"role": "user", "content": [{"text": json.dumps(body, ensure_ascii=False)}]}
            ],
            toolConfig={
                "tools": [tool_spec(language)],
                "toolChoice": {"tool": {"name": "record_extraction"}},
            },
            inferenceConfig={"maxTokens": LONG_OUTPUT_TOKENS},
        )

    return invoke


class ExtractionFailed(RuntimeError):
    pass


class Overflow(ExtractionFailed):
    """The answer was cut at the output ceiling: what the segments say is more than one
    answer holds, and asking the same again would be cut the same."""


def extract(segments: list[Segment], context: dict[str, Any], invoke: Invoke) -> Extraction:
    """One model call; a malformed answer is asked for once more, one cut at the output
    ceiling is not (Overflow)."""
    body = payload(segments, context)
    error = ""
    for _ in range(2):
        response = invoke(body)
        for block in response["output"]["message"]["content"]:
            if "toolUse" in block:
                try:
                    return Extraction.model_validate(block["toolUse"]["input"])
                except ValidationError as invalid:
                    error = str(invalid)[:500]
        if response.get("stopReason") == "max_tokens":
            raise Overflow(f"추출 결과가 출력 한도({LONG_OUTPUT_TOKENS} 토큰)를 넘었습니다")
        error = error or "도구 호출 없이 답함"
    raise ExtractionFailed(f"추출 결과를 읽지 못했습니다: {error}")


# What one extraction read (its segments, a segment's text maybe in part) and what it said.
Piece = tuple[list[Segment], Extraction]


def extract_split(segments: list[Segment], context: dict[str, Any], invoke: Invoke) -> list[Piece]:
    """The segments extracted in one call, or, cut at the output ceiling, in two halves
    (halve), each the same way, the two asked at once. The pieces are in the segments'
    order, however the calls end. A piece that cannot be halved (one segment's text under
    MIN_PIECE_CHARS) and is still cut fails the batch, saying which."""
    try:
        return [(segments, extract(segments, context, invoke))]
    except Overflow:
        halves = halve(segments)
    if halves is None:
        [segment] = segments
        raise ExtractionFailed(
            f"조각 {segment.index}의 {len(segment.text)}자도 추출 결과가 출력 한도"
            f"({LONG_OUTPUT_TOKENS} 토큰)를 넘어 더 나누지 못했습니다"
        )
    said = {
        "segments": [s.index for s in segments],
        "chars": sum(len(s.text) for s in segments),
        "halves": [sum(len(s.text) for s in h) for h in halves],
    }
    log.info("document.extract_split %s", json.dumps(said))
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(lambda h: extract_split(h, context, invoke), halves)
    return [*first, *second]


def halve(segments: list[Segment]) -> tuple[list[Segment], list[Segment]] | None:
    """Two halves of about the same text: whole segments when there are two or more, else
    the one segment's text cut at the paragraph, line or sentence end nearest its middle
    (each half the same segment, its index kept, so its quotes are found in the whole
    one). None: one segment under MIN_PIECE_CHARS."""
    if len(segments) > 1:
        total = sum(len(s.text) for s in segments)
        sizes = [len(s.text) for s in segments]
        before = [sum(sizes[: n + 1]) for n in range(len(segments) - 1)]
        at = min(range(len(before)), key=lambda n: abs(2 * before[n] - total)) + 1
        return segments[:at], segments[at:]
    [segment] = segments
    text = segment.text
    if len(text) < MIN_PIECE_CHARS:
        return None
    middle = len(text) // 2
    at = middle
    for end in ("\n\n", "\n", ". ", " "):
        ends = [m.end() for m in re.finditer(re.escape(end), text)]
        inner = [e for e in ends if len(text) // 4 <= e <= len(text) * 3 // 4]
        if inner:
            at = min(inner, key=lambda e: abs(e - middle))
            break
    return (
        [segment.model_copy(update={"text": text[:at], "blocks": []})],
        [segment.model_copy(update={"text": text[at:], "blocks": []})],
    )


def locate(segment: Segment, quote: str) -> Evidence | None:
    """The quote's place in the segment's text (exactly, or with its spacing loosened, or
    a table row's cell rules let pass), and on its page when the segment knows where its
    lines are."""
    text = segment.text
    at = text.find(quote)
    if at >= 0:
        start, end = at, at + len(quote)
    else:
        words = quote.split()
        found = re.search(r"\s+".join(re.escape(w) for w in words), text) if words else None
        if found is None and words:
            # A table's row quoted as its cells' words in a line ("1등급 (전체 중단) 4시간")
            # stands in the text between its cells' rules ("| 1등급(전체 중단) | 4시간 |"):
            # the same words in the same order, any spacing or cell rule between them.
            found = re.search(r"[\s|]*".join(re.escape(w) for w in words), text)
        if found is None:
            return None
        start, end = found.start(), found.end()
    generated = next(
        (span for span in segment.generated if span.start < end and start < span.end), None
    )
    return Evidence(
        segment=segment.index,
        quote=text[start:end],
        start=start,
        end=end,
        box=generated.box if generated else box_of(segment, start, end),
        origin=generated.origin if generated else segment.origin,
    )


class Validated(BaseModel):
    """What a reading kept: its claims found in their source, and what it refused. Empty
    by default (a batch with nothing to read, or one that failed)."""

    summary: str = ""
    entities: list[DocumentEntity] = []
    relations: list[DocumentRelation] = []
    statements: list[DocumentStatement] = []
    class_proposals: list[ClassProposal] = []
    relation_proposals: list[RelationProposal] = []
    rejected: list[str] = []


def joined(parts: list[Validated]) -> Validated:
    """The parts of one batch (its pieces, extract_split) as one part, each list the
    parts' in order: what the document's publish makes of it (resolve.merge_within) is
    what it makes of the parts as batches of their own."""
    return Validated(
        summary="\n\n".join(p.summary for p in parts if p.summary),
        entities=[e for p in parts for e in p.entities],
        relations=[r for p in parts for r in p.relations],
        statements=[s for p in parts for s in p.statements],
        class_proposals=[c for p in parts for c in p.class_proposals],
        relation_proposals=[r for p in parts for r in p.relation_proposals],
        rejected=[r for p in parts for r in p.rejected],
    )


def batch_part(
    pieces: list[Piece],
    segments: list[Segment],
    known_concepts: set[str],
    approved_relations: set[str],
    number: int,
) -> Validated:
    """A batch's pieces (extract_split, or a text segment's reading) validated against
    their segments and joined into the batch's part. A piece's quotes are found in its
    segments' whole text; a batch read in pieces numbers each piece's ids apart, as
    separate batches would be. The worker's extraction and the eval harness both read a
    batch so."""
    whole = {s.index: s for s in segments}
    return joined(
        [
            validate(
                extraction,
                [whole[i] for i in dict.fromkeys(s.index for s in read)],
                known_concepts,
                approved_relations,
                f"b{number}-" if len(pieces) == 1 else f"b{number}p{n}-",
            )
            for n, (read, extraction) in enumerate(pieces, start=1)
        ]
    )


def validate(
    extraction: Extraction,
    segments: list[Segment],
    known: set[str],
    relations: set[str],
    prefix: str,
) -> Validated:
    """Keep what rests on the document's own words; ids get `prefix` to be unique.

    `known`: concept names of the ontology; `relations`: approved relation type names.
    """
    by_index = {s.index: s for s in segments}
    rejected: list[str] = []

    def evidence(quote: Cited, what: str) -> Evidence | None:
        if isinstance(quote, str):
            found = next((e for s in segments if (e := locate(s, quote))), None)
            where, words = "이 조각들", quote
        else:
            segment = by_index.get(quote.segment)
            found = locate(segment, quote.quote) if segment else None
            where, words = f"조각 {quote.segment}", quote.quote
        if found is None:
            rejected.append(f"{what}: {where}에 없는 인용 {words[:80]!r}")
        return found

    classes: dict[str, ClassProposal] = {}
    entities: dict[str, DocumentEntity] = {}
    for item in extraction.entities:
        mentions = [e for q in item.mentions if (e := evidence(q, f"개체 {item.name}"))]
        if not mentions:
            continue
        concept = item.new_concept.name if item.new_concept else item.concept
        proposed = concept not in known
        if proposed:
            if item.new_concept is None and concept not in classes:
                rejected.append(f"개체 {item.name}: 없는 개념 {concept}을(를) 제안 없이 씀")
                continue
            if item.new_concept is not None and concept not in classes:
                try:
                    classes[concept] = ClassProposal(
                        **item.new_concept.model_dump(), evidence=mentions[:3]
                    )
                except ValidationError:
                    rejected.append(f"개체 {item.name}: 개념 이름 {concept!r}을(를) 쓸 수 없음")
                    continue
        attributes = [
            Attribute(name=a.name, value=a.value, evidence=e, identifies=a.identifies)
            for a in item.attributes
            if (e := evidence(a.quote, f"{item.name}의 {a.name}"))
        ]
        entities[item.ref] = DocumentEntity(
            id=f"{prefix}{item.ref}",
            name=item.name,
            aliases=[a for a in item.aliases if a != item.name],
            concept=concept,
            proposed_concept=proposed,
            attributes=attributes,
            mentions=mentions,
        )

    proposals: dict[str, RelationProposal] = {}
    kept_relations = []
    for number, item in enumerate(extraction.relations, start=1):
        subject, target = entities.get(item.subject), entities.get(item.object)
        if subject is None or target is None:
            rejected.append(f"관계 {item.predicate}: 없는 개체 {item.subject} 또는 {item.object}")
            continue
        found = evidence(item.quote, f"관계 {item.predicate}")
        if found is None:
            continue
        predicate = item.new_relation.name if item.new_relation else item.predicate
        proposed = predicate not in relations
        if proposed and predicate not in proposals:
            if item.new_relation is None:
                rejected.append(f"관계 {predicate}: 없는 관계를 제안 없이 씀")
                continue
            try:
                proposals[predicate] = RelationProposal(
                    **item.new_relation.model_dump(exclude={"description"}), evidence=[found]
                )
            except ValidationError:
                rejected.append(f"관계 이름 {predicate!r}을(를) 쓸 수 없음")
                continue
        kept_relations.append(
            DocumentRelation(
                id=f"{prefix}r{number}",
                subject=subject.id,
                predicate=predicate,
                proposed_predicate=proposed,
                label=item.new_relation.label if item.new_relation else "",
                object=target.id,
                evidence=found,
            )
        )

    statements = []
    for number, item in enumerate(extraction.statements, start=1):
        found = evidence(item.quote, f"진술 {item.text[:40]}")
        if found is None:
            continue
        statements.append(
            DocumentStatement(
                id=f"{prefix}s{number}",
                kind=item.kind,
                term=item.term,
                text=item.text,
                entities=[entities[r].id for r in item.entities if r in entities],
                evidence=found,
                shape=shape_of(item, found),
                formula=_formula(item, found, by_index),
            )
        )
    statements += heading_definitions(segments, statements, prefix)
    return Validated(
        summary=extraction.summary,
        entities=list(entities.values()),
        relations=kept_relations,
        statements=statements,
        class_proposals=list(classes.values()),
        relation_proposals=list(proposals.values()),
        rejected=rejected,
    )


def _formula(item: ExtractedStatement, found: Evidence, by_index: dict[int, Segment]) -> str:
    """The formula the statement's own segment writes for its word (written_formula), as
    written: of a definition or a metric of a word, by its word or a synonym it says."""
    return formula_in(item.kind, item.term, item.synonyms, by_index.get(found.segment), found)


def formula_in(
    kind: str,
    term: str,
    synonyms: list[str],
    segment: Segment | None,
    evidence: Evidence | None = None,
) -> str:
    """The formula `segment` writes for a definition's or a metric's word `term` (or a
    synonym), as written; "" for any other statement, or where no line writes one. Where its
    names write several, or one a page gives another word too (Content Authenticity Score and
    Coordinated Activity Score, both CAS: the second was kept with the first's formula,
    2026-12-20), only the statement's own place in the page says which is its own (`evidence`:
    _own_formula), and none is where that does not single one out."""
    if segment is None or kind not in {"definition", "metric"} or not term.strip():
        return ""
    forms = [term, *synonyms]
    found = written_formula(forms, segment.text)
    placed = (
        evidence is not None
        and evidence.segment == segment.index
        and 0 <= evidence.start < evidence.end
        and segment.text[evidence.start : evidence.end] == evidence.quote
    )
    if evidence is None or not placed or (found and not another_says(found, term, segment.text)):
        return found or ""
    return _own_formula(term, forms, segment.text, evidence, found) or ""


_BLANK_LINE = re.compile(r"\r?\n[^\S\r\n]*\r?\n")


def _own_formula(
    term: str, forms: list[str], page: str, evidence: Evidence, only: str | None
) -> str | None:
    """The one formula a statement's own place in its page writes for its word: the line it
    quotes, whole (a quote may end before its line does); else its paragraph's, where the
    paragraph is headed by the word or holds the page's `only` one of its names; else the
    one whose whole left side is the word."""
    start, end, quote = evidence.start, evidence.end, evidence.quote
    quoted = [name for name in forms if titled_formula(name, quote)]
    if quoted and "\n" not in quote and "\r" not in quote:
        till = page.find("\n", end)
        line = page[page.rfind("\n", 0, start) + 1 : till if till >= 0 else len(page)]
        if any(titled_formula(name, line) for name in quoted) and (
            whole := written_formula(forms, line)
        ):
            return whole
    titled = titled_formula(term, page)
    if page.find(quote) != page.rfind(quote):
        # Written in several places, it is found at the first: which is its own is not known.
        return titled
    before, after = 0, len(page)
    for blank in _BLANK_LINE.finditer(page):
        if blank.end() <= start:
            before = blank.end()
        elif blank.start() >= end:
            after = blank.start()
            break
        else:  # a quote of two paragraphs
            return None
    paragraph = page[before:after]
    heading = next((" ".join(s.split()) for s in paragraph.splitlines() if s.strip()), "")
    said = {" ".join(form.split()).casefold() for form in forms if form.strip()}
    headed = {heading.casefold(), heading.partition("(")[0].strip().casefold()} & said
    written = written_formula(forms, paragraph)
    return written if written and (headed or written == only) else titled


def with_written_formulas(
    statements: list[DocumentStatement], segment: Callable[[int], Segment | None]
) -> list[DocumentStatement]:
    """Statements of an analysis made before their formulas were kept (2026-12-08), each
    given the formula its own segment writes (formula_in), read from the segment's text by
    code: no model reads anything. `segment`: the analysed segment of an index, or None.
    One holding a formula already is left as it is."""
    texts: dict[int, Segment | None] = {}
    found = []
    for s in statements:
        if not s.formula and s.kind in {"definition", "metric"} and s.term.strip():
            index = s.evidence.segment
            if index not in texts:
                texts[index] = segment(index)
            synonyms = s.shape.synonyms if s.shape else []
            if written := formula_in(s.kind, s.term, synonyms, texts[index], s.evidence):
                s = s.model_copy(update={"formula": written})
        found.append(s)
    return found


def _letters(text: str) -> str:
    """Text as shape_of compares it: NFKC, case-folded, spaces and quote marks aside."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    return "".join(c for c in folded if c.isalnum())


def shape_of(item: ExtractedStatement, evidence: Evidence) -> StatementShape:
    """The statement's shape as the model said it, each word it names kept only where the
    statement holds it (its word, its sentence or its quote, letters compared): a word
    the model made up is no item, synonym or other word of the document."""
    held = _letters(" ".join((item.term, item.text, evidence.quote)))

    def said(words: list[str]) -> list[str]:
        kept = (" ".join(w.split()) for w in words)
        return list(dict.fromkeys(w for w in kept if _letters(w) and _letters(w) in held))

    rest = said([item.complement_of])
    return StatementShape(
        negated=item.negated,
        complement_of=rest[0] if rest and _letters(rest[0]) != _letters(item.term) else "",
        items=said(item.items),
        synonyms=[w for w in said(item.synonyms) if _letters(w) != _letters(item.term)],
        requester_relative=item.requester_relative,
    )


# A heading's number ("3.", "3.1", "III.", "가.") before its words.
_HEADING_NUMBER = re.compile(r"^\s*(?:#+\s*)?(?:[0-9]+(?:\.[0-9]+)*\.?|[IVXivx]+\.|[가-힣]\.)\s*")
# An item's own word before its definition: "[A]: …" at a line's start (a bullet's mark aside).
_ITEM = re.compile(r"^\s*(?:[-*•\uf0b7]\s*)?([^:\uff1a\n]{1,40}?)\s*[:\uff1a]\s*\S")


def heading_definitions(
    segments: list[Segment], statements: list[DocumentStatement], prefix: str
) -> list[DocumentStatement]:
    """What a document's layout defines, the reading aside: a section whose heading is over
    two or more items each written "[A]: …", each a word the reading defined (a definition
    or a metric of that word, anywhere in the document: its pages and its sections say the
    same words), defines the heading's word as those items ("3. 핵심 지표" over 매출, 대여
    건수, 미반납 건수). Its quote is the heading. Not made when the reading already defines
    the heading's word; a heading over items no statement defines (a topic's, "1. 목적")
    defines nothing."""
    terms = {s.term.strip() for s in statements if s.kind in ("definition", "metric") and s.term}
    made: list[DocumentStatement] = []
    for segment in segments:
        title = (segment.title or "").strip()
        if segment.kind != "section" or not title:
            continue
        word = _HEADING_NUMBER.sub("", title).strip()
        if not word or word in terms:
            continue
        items = []
        for line in segment.text.splitlines():
            found = _ITEM.match(line)
            if found and found.group(1).strip() in terms:
                items.append(found.group(1).strip())
        items = list(dict.fromkeys(items))
        quote = locate(segment, title)
        if len(items) < 2 or quote is None:
            continue
        made.append(
            DocumentStatement(
                id=f"{prefix}h{segment.index}",
                kind="definition",
                term=word,
                text=f"{word}{_topic(word)} {', '.join(items)}이다.",
                evidence=quote,
                shape=StatementShape(items=items),
            )
        )
        terms.add(word)
    return made


def _topic(word: str) -> str:
    """The topic particle a Korean word takes: 은 after a final consonant, else 는."""
    last = word.strip()[-1:] or "a"
    if "가" <= last <= "힣":
        return "은" if (ord(last) - 0xAC00) % 28 else "는"
    return "은(는)"
