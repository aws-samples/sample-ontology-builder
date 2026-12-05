import io
from datetime import UTC, datetime
from typing import ClassVar

import pytest
from rdflib import RDF, URIRef

from core.documents.extract import (
    ExtractedEntity,
    ExtractedRelation,
    ExtractedStatement,
    Extraction,
    NewConcept,
    NewRelation,
    Quote,
    locate,
    ontology_context,
    validate,
)
from core.documents.model import Document, DocumentAnalysis, Segment
from core.documents.prepare import UnsupportedDocument, prepare
from core.documents.rdf import document_graph
from core.documents.resolve import resolve
from core.knowledge.model import (
    CodeDomain,
    ColumnKnowledge,
    Concept,
    ConceptBinding,
    KnowledgeSnapshot,
    TableKnowledge,
)

MEMO = """# 아스트라리 나이트메어 운영 정책

라이브운영팀은 아스트라리 나이트메어(ASR)를 운영한다.

## 용어

NPU는 첫 결제일이 기준일인 유저를 말한다.
"""


def test_text_is_cut_into_sections_at_headings():
    prepared = prepare("memo.md", "text/markdown", MEMO.encode())
    assert [s.title for s in prepared.segments] == ["아스트라리 나이트메어 운영 정책", "용어"]
    assert "라이브운영팀" in prepared.segments[0].text
    assert prepared.unread == []


def test_html_reads_as_markdown_without_scripts():
    page = (
        b"<html><head><script>x()</script></head><body><h1>Title</h1>"
        b"<p>One &amp; two</p><ul><li>a</li></ul></body></html>"
    )
    [segment] = prepare("p.html", "text/html", page).segments
    assert segment.text.startswith("# Title")
    assert "One & two" in segment.text and "- a" in segment.text and "x()" not in segment.text


def test_office_documents_become_sections_slides_and_sheets():
    import docx
    from openpyxl import Workbook
    from pptx import Presentation

    word = docx.Document()
    word.add_heading("정책", level=1)
    word.add_paragraph("환불은 7일 안에 한다.")
    table = word.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "항목", "값"
    table.cell(1, 0).text, table.cell(1, 1).text = "기한", "7일"
    out = io.BytesIO()
    word.save(out)
    [section] = prepare("a.docx", MEDIA["docx"], out.getvalue()).segments
    assert section.text.startswith("# 정책") and "| 기한 | 7일 |" in section.text

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "로드맵"
    slide.placeholders[1].text = "3분기 출시"
    out = io.BytesIO()
    deck.save(out)
    [page] = prepare("a.pptx", MEDIA["pptx"], out.getvalue()).segments
    assert (page.kind, page.page, page.title) == ("slide", 1, "로드맵")
    assert "3분기 출시" in page.text

    book = Workbook()
    book.active.title = "일정"
    book.active.append(["게임", "출시"])
    book.active.append(["ASR", "2026-10"])
    out = io.BytesIO()
    book.save(out)
    [sheet] = prepare("a.xlsx", MEDIA["xlsx"], out.getvalue()).segments
    assert sheet.title == "일정" and "| ASR | 2026-10 |" in sheet.text


def test_a_scanned_pdf_page_is_left_to_be_read_from_its_image():
    import pypdfium2

    pdf = pypdfium2.PdfDocument.new()
    pdf.new_page(200, 200)
    out = io.BytesIO()
    pdf.save(out)
    prepared = prepare("scan.pdf", "application/pdf", out.getvalue())
    assert prepared.unread == [0]
    assert prepared.images[0].startswith(b"\x89PNG")


def test_an_unknown_format_is_refused():
    with pytest.raises(UnsupportedDocument):
        prepare("a.bin", "application/octet-stream", b"")


MEDIA = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

SEGMENTS = prepare("memo.md", "text/markdown", MEMO.encode()).segments


def extraction() -> Extraction:
    return Extraction(
        summary="운영 정책",
        entities=[
            ExtractedEntity(
                ref="e1",
                name="아스트라리 나이트메어",
                aliases=["ASR"],
                concept="game",
                mentions=[Quote(segment=0, quote="아스트라리 나이트메어(ASR)")],
            ),
            ExtractedEntity(
                ref="e2",
                name="라이브운영팀",
                concept="team",
                new_concept=NewConcept(name="team", label="팀", description="회사의 조직 단위"),
                mentions=[Quote(segment=0, quote="라이브운영팀은")],
            ),
            ExtractedEntity(
                ref="e3",
                name="유령",
                concept="game",
                mentions=[Quote(segment=0, quote="문서에 없는 말")],
            ),
        ],
        relations=[
            ExtractedRelation(
                subject="e2",
                predicate="operates",
                new_relation=NewRelation(
                    name="operates", label="운영한다", domain="team", range="game"
                ),
                object="e1",
                quote=Quote(segment=0, quote="운영한다"),
            )
        ],
        statements=[
            ExtractedStatement(
                kind="definition",
                term="NPU",
                text="NPU는 첫 결제일이 기준일인 유저다.",
                quote=Quote(segment=1, quote="NPU는  첫 결제일이"),
            )
        ],
    )


def test_what_the_document_does_not_say_is_dropped_and_new_kinds_are_proposed():
    part = validate(extraction(), SEGMENTS, {"game", "user"}, set(), "b1-")
    assert [e.name for e in part.entities] == ["아스트라리 나이트메어", "라이브운영팀"]
    assert part.rejected and "문서에 없는 말" in part.rejected[0]
    game, team = part.entities
    assert not game.proposed_concept and team.proposed_concept
    quote = game.mentions[0]
    assert SEGMENTS[0].text[quote.start : quote.end] == quote.quote
    assert [p.name for p in part.class_proposals] == ["team"]
    [relation] = part.relations
    assert (relation.subject, relation.object, relation.proposed_predicate) == (
        "b1-e2",
        "b1-e1",
        True,
    )
    # Spacing loosened, the words exactly the document's.
    assert part.statements[0].evidence.quote == "NPU는 첫 결제일이"


def test_a_statements_shape_keeps_only_the_words_the_statement_holds():
    """The reading model says a statement's shape (items, the word it is the rest of,
    other names, whether it turns around); a word it made up is none of them."""
    said = Extraction(
        summary="",
        statements=[
            ExtractedStatement(
                kind="definition",
                term="NPU",
                text="NPU는 첫 결제일이 기준일인 유저다.",
                quote=Quote(segment=1, quote="NPU는  첫 결제일이"),
                negated=True,
                items=["첫 결제일", "기준일", "가입일"],
                complement_of="결제 유저",
                synonyms=["npu", "신규 결제 유저", "NPU"],
                requester_relative=True,
            )
        ],
    )
    [statement] = validate(said, SEGMENTS, set(), set(), "b1-").statements
    shape = statement.shape
    assert shape is not None and shape.negated and shape.requester_relative
    assert shape.items == ["첫 결제일", "기준일"]  # 가입일: not in the statement
    assert shape.complement_of == ""  # 결제 유저: not in the statement
    assert shape.synonyms == []  # its own word, or one it does not say


def snapshot() -> KnowledgeSnapshot:
    games = TableKnowledge(
        id="dw.sales",
        source_id="s",
        database="dw",
        name="sales",
        columns=[ColumnKnowledge(name="game_id", type="string", code_domain="dw.codes:g")],
    )
    return KnowledgeSnapshot(
        project_id="p",
        version=3,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[games],
        joins=[],
        code_domains=[
            CodeDomain(
                id="dw.codes:g",
                table="dw.codes",
                code_column="cd",
                label_column="nm",
                values={"PC_ASTRARI": "아스트라리 나이트메어", "PC_IRONWING": "아이언윙"},
            )
        ],
        concepts=[
            Concept(
                name="game",
                label="게임",
                bindings=[ConceptBinding(table="dw.sales", columns=["game_id"])],
            )
        ],
        metrics=[],
    )


def test_an_entity_named_like_a_code_is_the_databases_instance():
    context = ontology_context(snapshot())
    assert "아스트라리 나이트메어 (PC_ASTRARI)" in context["known_names"]["game"]
    first = validate(extraction(), SEGMENTS, {"game"}, set(), "b1-")
    second = validate(extraction(), SEGMENTS, {"game"}, set(), "b2-")
    resolved = resolve([first, second], snapshot(), "p")
    # The two batches name the same game and the same team: one each.
    assert len(resolved.entities) == 2
    game, team = resolved.entities
    assert (game.link.iri, game.link.by) == ("urn:knoria:p:entity/game/PC_ASTRARI", "code")
    assert team.link.by == "document" and team.link.iri.startswith("urn:knoria:p:named/team/")
    assert len(game.mentions) == 2
    assert {(r.subject, r.object) for r in resolved.relations} == {("b1-e2", "b1-e1")}


def test_the_documents_graph_tags_its_words_in_the_base_language():
    part = resolve([validate(extraction(), SEGMENTS, {"game"}, set(), "b1-")], snapshot(), "p")
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="d1",
        version=1,
        created_at=datetime.now(UTC),
        model="m",
        prompt_version="v",
        **part.model_dump(),
    )
    document = Document(
        id="d1",
        project_id="p",
        name="memo.md",
        media_type="text/markdown",
        uploaded_by="u",
        uploaded_at=datetime.now(UTC),
    )
    tags = lambda g: {o.language for _, _, o in g if getattr(o, "language", None)}  # noqa: E731
    assert tags(document_graph(document, analysis, approved=set())) == {"ko"}
    assert tags(document_graph(document, analysis, approved=set(), language="en")) == {"en"}


def test_the_documents_graph_types_instances_and_keeps_the_words():
    part = resolve([validate(extraction(), SEGMENTS, {"game"}, set(), "b1-")], snapshot(), "p")
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="d1",
        version=1,
        created_at=datetime.now(UTC),
        model="m",
        prompt_version="v",
        **part.model_dump(),
    )
    document = Document(
        id="d1",
        project_id="p",
        name="memo.md",
        media_type="text/markdown",
        uploaded_by="u",
        uploaded_at=datetime.now(UTC),
    )
    g = document_graph(document, analysis, approved=set())
    game = URIRef("urn:knoria:p:entity/game/PC_ASTRARI")
    assert (game, RDF.type, URIRef("urn:knoria:p:concept/game")) in g
    operates = URIRef("urn:knoria:p:document/d1/relation/operates")
    assert any(g.triples((None, operates, game)))
    assert not any(g.triples((None, URIRef("urn:knoria:p:relation-type/operates"), game)))
    quotes = {str(o) for o in g.objects(None, URIRef("urn:knoria:vocab#quote"))}
    assert "아스트라리 나이트메어(ASR)" in quotes


def test_segments_keep_their_text_for_the_viewer():
    segment = Segment(index=0, kind="page", page=1, text="x")
    assert Segment.model_validate_json(segment.model_dump_json()) == segment


def test_a_name_found_in_the_concepts_table_is_that_row():
    from core.analysis.athena import QueryResult
    from core.documents.lookup import lookups

    countries = TableKnowledge(
        id="meta.country",
        source_id="s",
        database="meta",
        name="country",
        label="국가기준",
        key_columns=["cd"],
        key_verified=True,
        columns=[
            ColumnKnowledge(name="cd", type="string", role="code"),
            ColumnKnowledge(name="kr_nm", type="string", role="attribute", label="국가 한글명"),
            ColumnKnowledge(name="pop", type="bigint", role="measure"),
        ],
    )
    known = snapshot().model_copy(
        update={
            "tables": [countries],
            "concepts": [
                Concept(
                    name="country",
                    label="국가",
                    bindings=[ConceptBinding(table="meta.country", columns=["cd"], identity=True)],
                )
            ],
        }
    )
    part = validate(
        Extraction(
            summary="",
            entities=[
                ExtractedEntity(
                    ref="e1",
                    name="한국",
                    aliases=["한국(KR)"],
                    concept="country",
                    mentions=[Quote(segment=0, quote="한국(KR)")],
                )
            ],
        ),
        [Segment(index=0, kind="section", text="대상 국가는 한국(KR)이다.")],
        {"country"},
        set(),
        "b1-",
    )
    [asked] = lookups(known, part.entities)
    assert 'lower(trim(cast("kr_nm" as varchar))) in (' in asked.sql.lower() and "'kr'" in asked.sql
    assert "pop" not in asked.sql
    resolved = resolve(
        [part], known, "p", lambda _: QueryResult(["cd", "kr_nm"], [["KR", "한국"]], 0)
    )
    [country] = resolved.entities
    assert (country.link.iri, country.link.by) == ("urn:knoria:p:entity/country/KR", "key")
    assert country.link.reason in {"country.kr_nm = 한국", "country.cd = KR"}


def test_a_quote_given_as_bare_words_is_found_in_the_batch():
    item = extraction().model_copy(
        update={
            "statements": [
                ExtractedStatement(kind="rule", text="x", quote="NPU는 첫 결제일이 기준일인 유저")
            ]
        }
    )
    part = validate(item, SEGMENTS, {"game"}, set(), "b1-")
    assert part.statements[0].evidence.segment == 1


def test_two_documents_proposing_the_same_kind_both_apply():
    from core.knowledge.edit import ConceptAdd, apply_changes

    first = ConceptAdd(name="team", label="팀", source="document:d1")
    second = ConceptAdd(name="team", label="조직", source="document:d2")
    applied = apply_changes(apply_changes(snapshot(), [first]), [second])
    assert [c.label for c in applied.concepts if c.name == "team"] == ["팀"]


def test_read_text_takes_the_boxes_ocr_found_even_where_ocr_misread():
    from core.documents.layout import align, box_of
    from core.documents.model import Box

    def row(top):
        return Box(left=0.03, top=top, width=0.5, height=0.1)

    text = "# 운영 공지\n\n환불 요청은 결제 후 7일 이내에만 처리한다.\n문의: 라이브운영팀 김서연"
    # What OCR reads of Korean can be noise; where it found the lines is not.
    detected = [
        (row(0.1), "운영 공지"),
        (row(0.4), "그리라매애기이 롬"),
        (row(0.7), "아 융공어:능"),
    ]
    blocks = align(text, detected)
    assert [round(b.box.top, 1) for b in blocks] == [0.1, 0.4, 0.7]
    segment = Segment(index=0, kind="page", text=text, blocks=blocks)
    at = text.index("라이브운영팀")
    box = box_of(segment, at, at + len("라이브운영팀"))
    # Within its line, and to the right of "문의: ".
    assert box.top == 0.7 and box.left > 0.03 and box.width < 0.5


def test_a_pdf_page_knows_where_each_line_is():
    from core.documents.layout import pdf_blocks

    class Page:
        lines: ClassVar = {
            (60.0, 700.0, 300.0, 712.0): "환불 기한은 7일이다.",
            (60.0, 670.0, 200.0, 682.0): " ",
        }

        def count_rects(self):
            return len(self.lines)

        def get_rect(self, i):
            return list(self.lines)[i]

        def get_text_bounded(self, *rect):
            return self.lines[tuple(rect)]

    [block] = pdf_blocks(Page(), 600, 800)
    assert block.text == "환불 기한은 7일이다."
    assert (round(block.box.left, 2), round(block.box.top, 3)) == (0.1, 0.11)


def test_what_only_a_figure_shows_can_be_quoted():
    from core.documents.model import Figure, PageAnalysis
    from core.documents.pages import with_analysis

    page = with_analysis(
        Segment(index=0, kind="page", text="3분기 매출 추이"),
        PageAnalysis(
            summary="분기 매출",
            figures=[
                Figure(
                    kind="chart",
                    title="월별 매출",
                    description="7~9월 막대",
                    facts=["8월 매출은 12억"],
                )
            ],
        ),
    )
    assert page.text.startswith("3분기 매출 추이\n\n[이미지 판독: 월별 매출] 7~9월 막대")
    assert page.source_text == "3분기 매출 추이"
    evidence = locate(page, "8월 매출은 12억")
    assert evidence is not None and evidence.box is None
    assert evidence.origin == "vision"
    assert locate(page, "3분기 매출 추이").origin == "native"
    assert with_analysis(page, page.analysis).text == page.text


def test_what_documents_say_about_an_answer_is_read_from_their_graphs():
    from rdflib import Dataset

    from core.documents.evidence import (
        asked_about,
        document_graph_name,
        evidence_sparql,
        read_evidence,
    )
    from core.documents.model import DocumentStatement, Evidence
    from core.query.spec import Condition, Measure, QuerySpec

    part = resolve([validate(extraction(), SEGMENTS, {"game"}, set(), "b1-")], snapshot(), "p")
    game = next(e for e in part.entities if e.concept == "game")
    rule = DocumentStatement(
        id="s2",
        kind="rule",
        text="아스트라리 나이트메어 매출은 테스트 계정을 뺀다.",
        entities=[game.id],
        evidence=Evidence(segment=0, quote="아스트라리 나이트메어(ASR)", start=0, end=16),
    )
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="d1",
        version=2,
        created_at=datetime.now(UTC),
        model="m",
        prompt_version="v",
        **(part.model_dump() | {"statements": [*part.model_dump()["statements"], rule]}),
    )
    document = Document(
        id="d1",
        project_id="p",
        name="memo.md",
        media_type="text/markdown",
        uploaded_by="u",
        uploaded_at=datetime.now(UTC),
    )
    graphs = Dataset()
    name = document_graph_name("p", "d1", 2)
    for triple in document_graph(document, analysis, approved=set()):
        graphs.graph(URIRef(name)).add(triple)

    # A question about the game's NPU: its condition picks the game by the key the
    # document's entity resolved to, and one of its words is the term the document defines.
    known = snapshot()
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(aggregation="count_distinct", table="dw.user", column="guid", label="NPU")
        ],
        filters=[Condition(table="dw.sales", column="game_id", op="=", value="PC_ASTRARI")],
    )
    entities, words, concepts, _ = asked_about(known, spec)
    assert entities == ["urn:knoria:p:entity/game/PC_ASTRARI"] and "NPU" in words
    assert concepts == ["game"]
    # A metric's names in the other languages are words of it too (a document in English).
    from core.knowledge.model import MetricKnowledge, TextForm

    revenue = MetricKnowledge(
        id="m.revenue",
        name="revenue",
        label="매출",
        table="dw.sales",
        aggregation="sum",
        target_column="amount",
        time_column=None,
        i18n={"en": TextForm(label="Revenue", synonyms=["Sales"], origin="generated", basis="b")},
    )
    priced = known.model_copy(update={"metrics": [*known.metrics, revenue]})
    _, said, _, _ = asked_about(
        priced,
        QuerySpec(answerable=True, measures=[Measure(metric="m.revenue", label="매출")]),
    )
    assert said == ["매출", "Revenue", "Sales"]
    query = evidence_sparql([name], entities, words)
    found = read_evidence(
        [{k: {"value": str(v)} for k, v in row.asdict().items()} for row in graphs.query(query)]
    )
    assert [(e.kind, e.document_id, e.document) for e in found] == [
        ("definition", "d1", "memo.md"),
        ("rule", "d1", "memo.md"),
    ]
    assert found[0].about == "NPU" and found[1].about == "아스트라리 나이트메어"
    assert found[1].quote == "아스트라리 나이트메어(ASR)"
    # The same passage quoted by another document (the memo uploaded twice) is said once.
    rows = [{k: {"value": str(v)} for k, v in row.asdict().items()} for row in graphs.query(query)]
    again = [r | {"doc": {"value": "urn:knoria:p:document/d2"}} for r in rows]
    assert len(read_evidence(rows + again)) == 2
    # Another version's graph is not read, and nothing but our IRIs is written in.
    assert not list(
        graphs.query(evidence_sparql([document_graph_name("p", "d1", 1)], entities, words))
    )
    with pytest.raises(ValueError):
        evidence_sparql([name], ["urn:knoria:p:x> } DROP ALL {"], [])


def test_a_statement_about_an_entity_linked_to_a_column_the_answer_reads_is_its_evidence():
    """Two hops in the graph: the answer's column, the document entity linked to it (a
    link taken, or a sure `related`), the statements about that entity."""
    from rdflib import Dataset

    from core.documents.evidence import document_graph_name, graph_evidence_rows, read_evidence
    from core.documents.evidence_index import graph_membership, membership_key
    from core.documents.links import DocumentLinks
    from core.documents.model import DocumentEntity, DocumentStatement, Evidence
    from core.knowledge.rdf import column_property

    known = snapshot()
    mention = Evidence(segment=0, quote="아스트라리 나이트메어(ASR)", start=0, end=16)
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="d1",
        version=2,
        created_at=datetime.now(UTC),
        model="m",
        prompt_version="v",
        entities=[
            DocumentEntity(id="e1", name="game_id", concept="field", mentions=[mention]),
            DocumentEntity(id="e2", name="ASR", concept="code", mentions=[mention]),
        ],
        statements=[
            DocumentStatement(
                id="s1",
                kind="rule",
                text="game_id는 게임 코드다.",
                entities=["e1"],
                evidence=mention,
            ),
            DocumentStatement(
                id="s2", kind="fact", text="ASR은 출시 예정이다.", entities=["e2"], evidence=mention
            ),
        ],
    )
    column = column_property(known, "dw.sales", "game_id")
    links = DocumentLinks(
        project_id="p",
        document_id="d1",
        analysis_version=2,
        knowledge_version=known.version,
        model="m",
        created_at=datetime.now(UTC),
        links=[
            {
                "entity": "e1",
                "kind": "column",
                "item": "dw.sales.game_id",
                "relation": "same",
                "confidence": 0.95,
                "status": "accepted",
            },
            {
                "entity": "e2",
                "kind": "column",
                "item": "dw.sales.game_id",
                "relation": "related",
                "confidence": 0.5,
                "status": "proposed",
            },
        ],
    )
    document = Document(
        id="d1",
        project_id="p",
        name="memo.md",
        media_type="text/markdown",
        uploaded_by="u",
        uploaded_at=datetime.now(UTC),
    )
    graph = document_graph(document, analysis, set(), links=links, snapshot=known)
    graphs = Dataset()
    name = document_graph_name("p", "d1", 2)
    for triple in graph:
        graphs.graph(URIRef(name)).add(triple)

    def select(query):
        return [
            {k: {"value": str(v)} for k, v in row.asdict().items()} for row in graphs.query(query)
        ]

    found = read_evidence(graph_evidence_rows(select, [name], [], [], [str(column)]))
    # A graph the reader is not given is not read, linked or not.
    other = document_graph_name("p", "d2", 1)
    assert graph_evidence_rows(select, [other], [], [], [str(column)]) == []
    # The taken link's statement, said as about the document's own name for it; the
    # unsure `related` one's is not said.
    assert [(e.text, e.about) for e in found] == [("game_id는 게임 코드다.", "game_id")]
    membership = graph_membership(graph, "p", "d1", 2)
    assert membership.may_contain("p", "d1", 2, {membership_key("item", str(column))})


def _analysed(id: str, concepts: dict[str, int], version: int | None = 1) -> Document:
    return Document(
        id=id,
        project_id="p",
        name=f"{id}.md",
        media_type="text/markdown",
        uploaded_by="u",
        uploaded_at=datetime.now(UTC),
        analysis_version=version,
        concepts=concepts,
    )


def test_the_graphs_read_for_an_answer_are_preselected_by_concept_and_chunked_for_words():
    from core.documents.evidence import (
        CANDIDATES,
        CHUNK,
        Asked,
        document_graph_name,
        evidence_requests,
    )

    # Many documents: a few name instances of the asked concept, most do not.
    documents = [_analysed(f"d{i:03}", {"other": 3}) for i in range(772)]
    documents += [_analysed(f"g{i:02}", {"game": i + 1, "other": 9}) for i in range(30)]
    documents.append(_analysed("pending", {"game": 99}, version=None))
    game = "urn:knoria:p:entity/game/G"

    [about] = evidence_requests("p", documents, Asked([game], [], ["game"]))
    # At most CANDIDATES graphs, those naming the most instances of the concept, never one
    # naming none, nor a document not analysed.
    assert len(about.graphs) == CANDIDATES
    assert about.graphs[0] == document_graph_name("p", "g29", 1)
    assert set(about.graphs) == {document_graph_name("p", f"g{i:02}", 1) for i in range(6, 30)}
    assert (about.entities, about.words) == ([game], [])
    # No document names an instance of the concept: nothing is read for the instances.
    assert evidence_requests("p", documents, Asked([game], [], ["absent"])) == []

    # Words: no index says which document defines one, so every analysed graph is read,
    # in chunks, the instances asked of the candidates only.
    requests = evidence_requests("p", documents, Asked([game], ["NPU"], ["game"]))
    by_words = [r for r in requests if r.words]
    assert all(len(r.graphs) <= CHUNK and not r.entities for r in by_words)
    assert sum(len(r.graphs) for r in by_words) == 802
    assert len(by_words) == -(-802 // CHUNK)
    assert [r for r in requests if r.entities] == [about]


def test_evidence_in_the_answers_words_comes_before_other_things_said_about_its_instances():
    from core.documents.evidence import read_evidence

    game = "urn:knoria:p:entity/game/G"

    def row(kind, text, of):
        return {
            "doc": {"value": "urn:knoria:p:document/d1"},
            "name": {"value": "memo.md"},
            "kind": {"value": kind},
            "text": {"value": text},
            "quote": {"value": text},
            "segment": {"value": "0"},
            "of": {"value": of},
        }

    rows = [row("fact", f"게임 소식 {i}", game) for i in range(5)] + [
        row("fact", "8월 매출이 가장 높았다", game),
        row("metric", "ARPPU는 매출을 결제 유저 수로 나눈 값", "ARPPU"),
    ]
    found = read_evidence(rows, ["ARPPU", "매출"])
    assert [e.text for e in found[:2]] == [
        "ARPPU는 매출을 결제 유저 수로 나눈 값",
        "8월 매출이 가장 높았다",
    ]
    # Of what is said about the game in other words, a few.
    assert len(found) == 2 + 3


def test_an_answer_asks_of_the_columns_it_reads_where_a_document_may_link_them():
    from core.documents.evidence import Asked, asked_about, evidence_requests
    from core.knowledge.rdf import column_property, table_class
    from core.query.spec import Condition, Dimension, Measure, QuerySpec

    known = snapshot()
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(aggregation="count", table="dw.sales", label="건수")],
        dimensions=[Dimension(table="dw.sales", column="game_id", label="게임")],
        filters=[Condition(table="dw.unknown", column="x", op="=", value="1")],
    )
    items = asked_about(known, spec).items
    assert items == (
        str(table_class(known, "dw.sales")),
        str(column_property(known, "dw.sales", "game_id")),
    )
    documents = [_analysed(f"d{n}", {}) for n in range(60)]
    requests = evidence_requests("p", documents, Asked([], [], [], items))
    # One read: its links are found from the items, the graphs only keep what may be read.
    assert [len(r.graphs) for r in requests] == [60] and all(r.items == items for r in requests)


def test_a_tree_s_columns_are_read_and_its_alternatives_are_not_what_it_is_about():
    from core.documents.evidence import asked_about
    from core.knowledge.rdf import column_property, table_class
    from core.query.spec import Condition, ConditionTree, Measure, QuerySpec

    known = snapshot()
    picked = Condition(table="dw.sales", column="game_id", op="=", value="PC_ASTRARI")
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(aggregation="count", table="dw.sales", label="건수")],
        filters=[
            ConditionTree(
                any_of=[picked, Condition(table="dw.unknown", column="x", op="=", value="1")]
            )
        ],
    )
    asked = asked_about(known, spec)
    # Read inside the tree; but an alternative's game is not the game every row is of.
    assert asked.items == (
        str(table_class(known, "dw.sales")),
        str(column_property(known, "dw.sales", "game_id")),
    )
    assert asked.entities == []
    held = spec.model_copy(update={"filters": [ConditionTree(all_of=[picked])]})
    assert asked_about(known, held).entities == ["urn:knoria:p:entity/game/PC_ASTRARI"]


def test_the_documents_linked_to_an_item_are_read_in_one_request_however_many():
    from core.documents.evidence import CHUNK, Asked, evidence_requests

    documents = [_analysed(f"d{i:03}", {"other": 1}) for i in range(CHUNK * 3 + 7)]
    requests = evidence_requests("p", documents, Asked([], [], [], ("urn:knoria:p:table/t",)))
    assert len(requests) == 1 and len(requests[0].graphs) == CHUNK * 3 + 7


def test_a_current_link_is_read_when_earlier_analyses_fill_the_first_read():
    """2026-11-30 review: the links were read across every graph to LIMIT 64, and those of
    graphs the reader may not read (a document's earlier analyses) dropped after, so the
    current one could go unsaid. The read is made again within the graphs given then; a
    read the LIMIT did not fill is the one read it was."""
    from rdflib import Dataset, Namespace

    from core.documents.evidence import MOST_LINKED, document_graph_name, graph_evidence_rows

    kn = Namespace("urn:knoria:vocab#")
    item = URIRef("urn:knoria:p:item/table/dw.sales")

    def held(earlier: int) -> Dataset:
        graphs = Dataset()
        for n in range(earlier + 1):
            # d0's current analysis is v0002; earlier analyses of d1..dn are kept.
            name = document_graph_name("p", f"d{n}", 2 if n == 0 else 1)
            entity = URIRef(f"urn:knoria:p:document/d{n}/entity/e")
            graphs.graph(URIRef(name)).add((entity, kn.linkedTo, item))
            graphs.graph(URIRef(name)).add((URIRef(f"{entity}/s"), kn.about, entity))
        return graphs

    current = document_graph_name("p", "d0", 2)
    for earlier, reads in ((MOST_LINKED + 6, 3), (3, 2)):
        graphs, asked = held(earlier), []

        def select(query, graphs=graphs, asked=asked):
            asked.append(query)
            return [
                {k: {"value": str(v)} for k, v in row.asdict().items()}
                for row in graphs.query(query)
            ]

        graph_evidence_rows(select, [current], [], [], [str(item)])
        assert len(asked) == reads
        # The statement the current analysis links is what is read at the end.
        assert "urn:knoria:p:document/d0/entity/e/s" in asked[-1]


def test_a_statement_naming_an_instance_is_no_definition_of_it_and_a_cut_quote_is_one():
    from core.documents.evidence import ASIDE, read_evidence

    store = "urn:knoria:p:entity/store/1"

    def row(kind, quote, term="", segment="0"):
        return {
            "doc": {"value": "urn:knoria:p:document/d1"},
            "name": {"value": "ops.docx"},
            "kind": {"value": kind},
            "text": {"value": quote},
            "quote": {"value": quote},
            "segment": {"value": segment},
            "of": {"value": store},
            "label": {"value": "강남점"},
            **({"term": {"value": term}} if term else {}),
        }

    rows = [
        row("definition", "우리 회사는 두 개 지점을 운영합니다", term="지점"),
        row("rule", "지점 비교는 강남점, 판교점 순서로 씁니다", segment="8"),
        row("rule", "지점 비교는 강남점", segment="8"),
        row("definition", "강남점 = 1호점 (store_id 1)", term="강남점", segment="5"),
    ] + [row("fact", f"강남점 소식 {i}", segment=str(10 + i)) for i in range(5)]
    found = read_evidence(rows, ["강남점", "매출"])
    # Its own definition first, under its name; the others under their own word, aside.
    assert (found[0].quote, found[0].about) == ("강남점 = 1호점 (store_id 1)", "강남점")
    assert next(e for e in found if "두 개 지점" in e.quote).about == "지점"
    # The cut quote is the whole one's.
    assert [e.quote for e in found if e.segment == 8] == [
        "지점 비교는 강남점, 판교점 순서로 씁니다"
    ]
    assert len(found) == 1 + ASIDE
