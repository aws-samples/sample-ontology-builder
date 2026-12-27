"""The rows read from a document's kept analysis and links are those its graph gives: the
graph's own queries, run on the graph written from the same files, are the check."""

from datetime import UTC, datetime

from hypothesis import given, settings
from hypothesis import strategies as st
from rdflib import Dataset, URIRef

from core.documents.bearings import Bearing, DocumentBearings
from core.documents.evidence import TEXTS, document_graph_name, graph_evidence_rows, read_evidence
from core.documents.kept_evidence import Wanted, kept_rows, sheet_of
from core.documents.links import DocumentLinks, Link
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentEntity,
    DocumentStatement,
    EntityLink,
    Evidence,
)
from core.documents.rdf import document_graph
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    KnowledgeSnapshot,
    TableKnowledge,
    TextForm,
)
from core.knowledge.rdf import item_iri

NOW = datetime(2026, 12, 23, tzinfo=UTC)
SNAPSHOT = KnowledgeSnapshot(
    project_id="p",
    version=3,
    created_at=NOW,
    analysis_runs=[],
    tables=[
        TableKnowledge(
            id=f"dw.{name}",
            source_id="dw",
            database="dw",
            name=name,
            columns=[ColumnKnowledge(name="grade", type="int", role="dimension")],
        )
        for name in ("vendor", "orders")
    ],
    joins=[],
    code_domains=[],
    metrics=[],
    concepts=[Concept(name="partner", label="Partner", identifiers=["dw.vendor.id"])],
)
ITEMS = [
    ("table", "dw.vendor"),
    ("table", "dw.orders"),
    ("column", "dw.vendor.grade"),
    ("column", "gone.table.column"),
    ("concept", "partner"),
    ("term", "협력사 등급"),
    ("metric", "revenue"),
]
SHARED = "urn:knoria:p:entity/partner/7"
WORDS = ["매출", "grade", "of 7"]


def said(at: int, quote: str = "q") -> Evidence:
    return Evidence(segment=at, start=0, end=len(quote), quote=quote)


@st.composite
def published(draw, number: int):
    refs = [f"e{i}" for i in range(draw(st.integers(1, 4)))]
    entities = [
        DocumentEntity(
            id=ref,
            name=draw(st.sampled_from(["Acme", "신용등급", "grade", "7"])),
            concept="partner",
            mentions=[said(0)],
            link=draw(
                st.sampled_from(
                    [
                        EntityLink(),
                        EntityLink(iri=SHARED, by="key"),
                        EntityLink(iri=SHARED, by="key", model_read=True),
                        EntityLink(iri="urn:knoria:other:entity/partner/7", by="key"),
                    ]
                )
            ),
        )
        for ref in refs
    ]
    statements = [
        DocumentStatement(
            id=f"s{i}",
            kind=draw(st.sampled_from(["definition", "rule", "metric", "fact"])),
            term=draw(st.sampled_from(["", *WORDS])),
            text=draw(st.sampled_from(["4등급은 재무 검토", "매출 is net of refunds"])),
            entities=draw(st.lists(st.sampled_from(refs), max_size=3)),
            evidence=said(draw(st.integers(0, 2)), draw(st.sampled_from(["q", "4등급은"]))),
            i18n=draw(
                st.dictionaries(
                    st.sampled_from(["en", "ja"]),
                    st.just(TextForm(description="said", origin="generated", basis="b")),
                    max_size=2,
                )
            ),
        )
        for i in range(draw(st.integers(0, 4)))
    ]
    document = Document(
        id=f"d{number}",
        project_id="p",
        name=f"규정 {number}.pdf",
        media_type="application/pdf",
        uploaded_by="u",
        uploaded_at=NOW,
        analysis_version=2,
    )
    analysis = DocumentAnalysis(
        project_id="p",
        document_id=document.id,
        version=2,
        created_at=NOW,
        model="synthetic",
        prompt_version="test",
        entities=entities,
        statements=statements,
    )
    links = draw(
        st.none()
        | st.builds(
            DocumentLinks,
            project_id=st.just("p"),
            document_id=st.just(document.id),
            analysis_version=st.just(2),
            knowledge_version=st.just(3),
            model=st.just("synthetic"),
            created_at=st.just(NOW),
            links=st.lists(
                st.builds(
                    lambda entity, item, relation, status: Link(
                        entity=entity,
                        kind=item[0],
                        item=item[1],
                        relation=relation,
                        confidence=0.9,
                        status=status,
                    ),
                    st.sampled_from([*refs, "unknown"]),
                    st.sampled_from(ITEMS),
                    st.sampled_from(["same", "kind_of", "related"]),
                    st.sampled_from(["accepted", "accepted", "proposed"]),
                ),
                max_size=5,
            ),
            instances=st.dictionaries(st.sampled_from(refs), st.just([SHARED, "key"]), max_size=1),
        )
    )
    return document, analysis, links


def rows(found) -> set:
    """Rows compared as the reader reads them: a binding of no value is none, and the texts
    of one statement are once each, in any order (a statement found two ways has the graph
    join them twice)."""
    return {
        frozenset(
            (k, frozenset(v["value"].split(TEXTS)) if k == "texts" else v["value"])
            for k, v in row.items()
            if v["value"]
        )
        for row in found
    }


@settings(max_examples=150, deadline=None)
@given(
    st.tuples(published(0), published(1)),
    st.lists(st.sampled_from([SHARED, "urn:knoria:p:document/d0/entity/e0"]), max_size=2),
    st.lists(st.sampled_from([*WORDS, "없는 말"]), max_size=2),
    st.lists(st.sampled_from(ITEMS), max_size=3),
)
def test_kept_rows_are_the_rows_the_graph_gives(documents, entities, words, items):
    asked = [str(iri) for item in items if (iri := item_iri(SNAPSHOT, *item)) is not None]
    dataset = Dataset()
    graphs, wanted = [], []
    for document, analysis, links in documents:
        name = document_graph_name("p", document.id, 2)
        graphs.append(name)
        for triple in document_graph(document, analysis, set(), "ko", links, SNAPSHOT):
            dataset.graph(URIRef(name)).add(triple)
        wanted.append(Wanted(sheet_of(document.name, analysis, links), entities, words, asked))

    def select(query):
        return [
            {k: {"value": str(v)} for k, v in row.asdict().items()} for row in dataset.query(query)
        ]

    from_graph = graph_evidence_rows(select, graphs, entities, words, asked)
    kept = kept_rows(SNAPSHOT, wanted)
    assert rows(kept) == rows(from_graph)
    assert len(kept) == len(rows(kept))  # each once
    # What an answer is shown of them: as many, whatever order the graph gave them in.
    assert len(read_evidence(kept, words)) == len(read_evidence(from_graph, words))


def linked(*statements: tuple[str, str], items: list[tuple[str, str]], roles=()):
    """One document stating a rule of each entity, each linked to an item, and read to be of
    those `roles` (None: not read)."""
    entities = [
        DocumentEntity(id=f"e{i}", name=name, concept="partner", mentions=[said(0)])
        for i, (name, _) in enumerate(statements)
    ]
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="d",
        version=1,
        created_at=NOW,
        model="synthetic",
        prompt_version="test",
        entities=entities,
        statements=[
            DocumentStatement(
                id=f"s{i}", kind="rule", text=text, entities=[f"e{i}"], evidence=said(i, text)
            )
            for i, (_, text) in enumerate(statements)
        ],
    )
    links = DocumentLinks(
        project_id="p",
        document_id="d",
        analysis_version=1,
        knowledge_version=3,
        model="synthetic",
        created_at=NOW,
        links=[
            Link(
                entity=f"e{i}",
                kind=kind,
                item=item,
                relation="related",
                confidence=0.9,
                status="accepted",
            )
            for i, (kind, item) in enumerate(items)
        ],
    )
    read = [Bearing(statement=f"s{i}", role=role) for i, role in enumerate(roles) if role]
    known = DocumentBearings(
        project_id="p", document_id="d", analysis_version=1, model="synthetic", created_at=NOW,
        bearings=read,
    )  # fmt: skip
    return sheet_of("d.pdf", analysis, links, known if roles else None)


def test_what_is_said_of_the_first_thing_asked_comes_first():
    """The graph gives rows in no order of its own, and an answer keeps a few: the ones it
    kept changed from one read to the next. Kept rows follow what was asked."""
    sheet = linked(
        ("주문", "주문은 취소를 뺀다"),
        ("협력사", "등급 없는 협력사는 뺀다"),
        items=[("table", "dw.orders"), ("column", "dw.vendor.grade")],
    )
    vendor, orders = (str(item_iri(SNAPSHOT, "table", t)) for t in ("dw.vendor", "dw.orders"))
    first = kept_rows(SNAPSHOT, [Wanted(sheet, items=[vendor, orders])])
    assert [r["text"]["value"] for r in first] == ["등급 없는 협력사는 뺀다", "주문은 취소를 뺀다"]
    turned = kept_rows(SNAPSHOT, [Wanted(sheet, items=[orders, vendor])])
    assert [r["text"]["value"] for r in turned] == ["주문은 취소를 뺀다", "등급 없는 협력사는 뺀다"]


def test_what_documents_say_last_is_read_however_much_they_say():
    """The statement in the question's own words is shown wherever it stands among those of
    its table: which are shown is decided after all are read (read_evidence), never by a cut
    before it."""
    much = 3_000
    sheet = linked(
        *((f"협력사 {i}", f"규칙 {i}") for i in range(much)),
        ("협력사", "매출은 취소를 뺀다"),
        items=[("table", "dw.vendor")] * (much + 1),
    )
    pieces = tuple(s._replace(segment=i // 20) for i, s in enumerate(sheet.said))
    asked = str(item_iri(SNAPSHOT, "table", "dw.vendor"))
    rows = kept_rows(SNAPSHOT, [Wanted(sheet._replace(said=pieces), items=[asked])])
    assert len(rows) == much + 1
    assert read_evidence(rows, ["매출"])[0].text == "매출은 취소를 뺀다"


def test_what_is_read_to_say_which_groups_are_shown_is_told_from_the_other_rules():
    """A table by partner lists one of no order too: read so when its document was, and no
    question could tell it from the two hundred rules it was given among (2026-12-27)."""
    rules = [
        ("a", "Orders cancelled do not count."),
        ("b", "A partner of no order is listed too, its sum left empty."),
        ("c", "Sums are shown to one place."),
        ("d", "A partner is a registered company."),
    ]
    items = [("table", "dw.vendor")] * len(rules)
    sheet = linked(*rules, items=items, roles=["counts", "empty", "shown", None])
    assert sheet.groups == {1} and sheet.read == {0, 1, 2}
    assert linked(*rules, items=items).groups == frozenset()


def test_an_item_the_knowledge_no_longer_holds_is_said_nothing_of():
    sheet = linked(("옛 표", "옛 표는 쓰지 않는다"), items=[("column", "gone.table.column")])
    asked = str(item_iri(SNAPSHOT, "table", "gone.table"))
    assert kept_rows(SNAPSHOT, [Wanted(sheet, items=[asked])]) == []
