"""An answer's rules and evidence read from the documents' kept files: the graph reader is
asked only where they cannot be read, and never past the time a question waits."""

import threading
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from adapters.execution import evidence
from adapters.execution.evidence import KeptSheets, graph_evidence, graph_rules
from application.documents.document_store import (
    InMemoryDocumentFiles,
    analysis_key,
    save_analysis,
)
from application.documents.entity_links import links_key
from application.documents.statement_bearings import bearings_key
from application.documents.statement_repeats import repeats_key
from application.documents.statement_uncounted import uncounted_key
from application.documents.statement_units import units_key
from core.documents.bearings import Bearing, DocumentBearings
from core.documents.evidence import of_tables
from core.documents.evidence_index import graph_membership
from core.documents.links import DocumentLinks, Link
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentEntity,
    DocumentStatement,
    Evidence,
)
from core.documents.rdf import document_graph
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.rows_alike import RowsAlike
from core.query.document_repeats import DocumentRepeats, Repeats
from core.query.document_uncounted import Counted, DocumentUncounted, RowsOut, Uncounted
from core.query.document_units import DocumentUnits, KeptUnit, Unit
from core.query.execution_trace import Trace, tracing
from core.query.kept_units import GivenUnit
from core.query.repeated_rows import Upheld
from core.query.spec import Condition, Measure, OneRow, QuerySpec
from core.query.uncounted_rows import LeftOut

NOW = datetime(2026, 12, 23, tzinfo=UTC)
SNAPSHOT = KnowledgeSnapshot(
    project_id="p",
    version=1,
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
    concepts=[],
)


def refused(*_args, **_kwargs):
    raise AssertionError("the graph was asked")


def from_graph(_function, _event, **_kwargs):
    row = {"doc": "urn:knoria:p:document/d0", "name": "규정 0.pdf", "kind": "rule"}
    row |= {"text": "그래프에서", "quote": "그래프", "segment": "0", "of": "urn:knoria:p:x"}
    return {"bindings": [{k: {"value": v} for k, v in row.items()}]}


def published(files: InMemoryDocumentFiles, number: int, *said: tuple[str, ...]) -> Document:
    """A document stating rules, each of an entity linked to a table: (table, name, rule), or
    of another kind: (table, name, what it says, kind)."""
    document = Document(
        id=f"d{number}",
        project_id="p",
        name=f"규정 {number}.pdf",
        media_type="application/pdf",
        uploaded_by="u",
        uploaded_at=NOW,
        analysis_version=1,
    )
    at = [Evidence(segment=i, start=0, end=len(t), quote=t) for i, (_, _, t, *_) in enumerate(said)]
    analysis = DocumentAnalysis(
        project_id="p",
        document_id=document.id,
        version=1,
        created_at=NOW,
        model="synthetic",
        prompt_version="test",
        entities=[
            DocumentEntity(id=f"e{i}", name=name, concept="thing", mentions=[at[i]])
            for i, (_, name, *_) in enumerate(said)
        ],
        statements=[
            DocumentStatement(
                id=f"s{i}",
                kind=(kind or ["rule"])[0],
                term=name,
                text=text,
                entities=[f"e{i}"],
                evidence=at[i],
            )
            for i, (_, name, text, *kind) in enumerate(said)
        ],
    )
    links = DocumentLinks(
        project_id="p",
        document_id=document.id,
        analysis_version=1,
        knowledge_version=1,
        model="synthetic",
        created_at=NOW,
        links=[
            Link(
                entity=f"e{i}",
                kind="table",
                item=table,
                relation="related",
                confidence=0.9,
                status="accepted",
            )
            for i, (table, *_) in enumerate(said)
        ],
    )
    save_analysis(files, analysis)
    files.put_json(links_key("p", document.id, 1), links.model_dump_json())
    graph = document_graph(document, analysis, set(), "ko", links, SNAPSHOT)
    return document.model_copy(
        update={"evidence_index": graph_membership(graph, "p", document.id, 1)}
    )


VENDOR = ("dw.vendor", "신용등급", "4등급은 재무 검토")
ORDER = ("dw.orders", "주문", "취소한 주문은 뺀다")
# Linked to a table the knowledge no longer has: to none a question reads.
NOTHING = ("dw.gone", "세차", "월요일에 세차한다")


def listing(*documents: Document):
    return SimpleNamespace(list=lambda _project: list(documents))


def test_the_rules_are_read_from_the_files_and_the_graph_is_not_asked():
    files = InMemoryDocumentFiles()
    documents = listing(published(files, 0, VENDOR, ORDER))
    rules = graph_rules("reader", documents, sheets=KeptSheets(files), call=refused)
    rule = {"document": "규정 0.pdf", "kind": "rule"}
    vendor = rule | {"about": "신용등급", "says": "4등급은 재무 검토"}
    order = rule | {"about": "주문", "says": "취소한 주문은 뺀다"}
    # As its document says them, whichever table the question reads first.
    assert rules("p", SNAPSHOT, ["dw.vendor", "dw.orders"]) == [vendor, order]
    assert rules("p", SNAPSHOT, ["dw.orders", "dw.vendor"]) == [vendor, order]
    # One known to be of another table alone is none of this question's.
    assert rules("p", SNAPSHOT, ["dw.orders"]) == [order]


def test_a_word_a_document_defines_is_read_from_the_files_too():
    files = InMemoryDocumentFiles()
    documents = listing(published(files, 0, VENDOR), published(files, 1, ORDER))
    spec = QuerySpec(answerable=True, measures=[Measure(table="t", column="c", label="주문")])
    read = graph_evidence("reader", documents, sheets=KeptSheets(files), call=refused)
    found = read("p", SNAPSHOT, spec)
    assert [(e.document_id, e.about, e.segment) for e in found.found] == [("d1", "주문", 0)]
    assert not found.partial


def test_the_documents_of_the_first_statement_found_come_first():
    files = InMemoryDocumentFiles()
    documents = listing(published(files, 0, VENDOR), published(files, 1, ORDER))
    rules = graph_rules("reader", documents, sheets=KeptSheets(files), call=refused)
    for tables in (["dw.vendor", "dw.orders"], ["dw.orders", "dw.vendor"]):
        said = [r["says"] for r in rules("p", SNAPSHOT, tables)]
        assert said == [{"dw.vendor": VENDOR, "dw.orders": ORDER}[t][2] for t in tables]


def first_and_note(files: InMemoryDocumentFiles) -> list[Document]:
    """A handbook with more to say of a table than a glance finds, then a note of the same table
    that says of a word of the handbook's another thing."""
    handbook = [("dw.vendor", f"항목 {i}", f"{i}번 서식의 칸", "definition") for i in range(10)]
    counted = ("dw.vendor", "우수 협력사", "1등급과 2등급 협력사", "definition")
    note = ("dw.vendor", "우수 협력사", "거래가 이어지는 1등급 협력사", "definition")
    return [published(files, 0, *handbook, counted), published(files, 1, note)]


@pytest.mark.parametrize("each_opened", [16, 1])
def test_every_document_tied_to_the_tables_is_read_not_the_first_one_listed_alone(
    monkeypatch, each_opened
):
    """The first statements found were all the handbook's, and the note, tied to the same table,
    was read as one of other tables: the question was answered by one definition of two
    (2026-12-26). In a project of many documents too, each opened for its receipt."""
    monkeypatch.setattr(evidence, "EVERY_DOCUMENT", each_opened)
    files = InMemoryDocumentFiles()
    documents = [*first_and_note(files), published(files, 2, ORDER, NOTHING)]
    rules = graph_rules("reader", listing(*documents), sheets=KeptSheets(files), call=refused)
    given = rules("p", SNAPSHOT, ["dw.vendor"], ["우수 협력사는 몇 곳인가요?"])
    assert len(given) == 12 and {r["document"] for r in given} == {"규정 0.pdf", "규정 1.pdf"}
    both = {r["says"]: r["also_defined_in"] for r in given if r["about"] == "우수 협력사"}
    assert both == {
        "1등급과 2등급 협력사": "규정 1.pdf",
        "거래가 이어지는 1등급 협력사": "규정 0.pdf",
    }
    # Asked in other words, its document is about the question's table all the same; one of
    # other tables is not, what it says of none among it.
    said = [r["says"] for r in rules("p", SNAPSHOT, ["dw.vendor"], ["협력사 목록"])]
    assert "거래가 이어지는 1등급 협력사" in said and not {ORDER[2], NOTHING[2]} & set(said)


def test_of_many_documents_one_opened_for_its_receipt_and_tied_to_no_table_asked_is_not_given(
    monkeypatch,
):
    """A document analysed before receipts were kept may be linked to anything: read, it is
    linked to other tables, or to none."""
    monkeypatch.setattr(evidence, "EVERY_DOCUMENT", 1)
    files = InMemoryDocumentFiles()
    documents = [
        published(files, 0, VENDOR),
        published(files, 1, ORDER, NOTHING),
        published(files, 2, NOTHING),
    ]
    before = [d.model_copy(update={"evidence_index": None}) for d in documents]
    rules = graph_rules("reader", listing(*before), sheets=KeptSheets(files), call=refused)
    assert [r["says"] for r in rules("p", SNAPSHOT, ["dw.vendor"], ["협력사"])] == [VENDOR[2]]
    # Of few documents, one nothing ties to any table is given where there is room.
    monkeypatch.setattr(evidence, "EVERY_DOCUMENT", 3)
    said = [r["says"] for r in rules("p", SNAPSHOT, ["dw.vendor"], ["협력사"])]
    assert said == [VENDOR[2], NOTHING[2]]


def test_of_many_documents_only_those_that_may_say_something_are_opened(monkeypatch):
    monkeypatch.setattr(evidence, "EVERY_DOCUMENT", 1)
    files = InMemoryDocumentFiles()
    documents = [published(files, 0, VENDOR), published(files, 1, ORDER)]
    opened = []
    keep = files.get_json
    files.get_json = lambda key: opened.append(key) or keep(key)  # type: ignore[method-assign]
    rules = graph_rules("reader", listing(*documents), sheets=KeptSheets(files), call=refused)
    rules("p", SNAPSHOT, ["dw.vendor"])
    assert {key.split("/")[3] for key in opened} == {"d0"}


@pytest.mark.parametrize("lost", ["analysis", "cannot be read"])
def test_the_graph_is_asked_when_a_documents_files_cannot_be_read(lost):
    files = InMemoryDocumentFiles()
    document = published(files, 0, VENDOR)
    if lost == "analysis":
        files.put_json(analysis_key("p", "d0", 1), "{")
    else:
        files.get_json = lambda key: 1 / 0  # type: ignore[method-assign,assignment,return-value]
    rules = graph_rules("reader", listing(document), sheets=KeptSheets(files), call=from_graph)
    trace = Trace({})
    with tracing(trace):
        said = rules("p", SNAPSHOT, ["dw.vendor"])
    assert [r["says"] for r in said] == ["그래프에서"]
    [kept] = [s for s in trace.spans if s["kind"] == "evidence.kept"]
    assert kept["unread"] == 1 and "bindings" not in kept


def test_a_document_never_linked_says_what_its_words_define():
    files = InMemoryDocumentFiles()
    document = published(files, 0, VENDOR)
    kept = InMemoryDocumentFiles()
    kept.put_json(analysis_key("p", "d0", 1), files.get_json(analysis_key("p", "d0", 1)))
    spec = QuerySpec(answerable=True, measures=[Measure(table="t", column="c", label="신용등급")])
    read = graph_evidence("reader", listing(document), sheets=KeptSheets(kept), call=refused)
    assert [e.about for e in read("p", SNAPSHOT, spec).found] == ["신용등급"]


def test_too_many_documents_are_left_to_the_graph_and_those_it_finds_opened(monkeypatch):
    monkeypatch.setattr(evidence, "KEPT_DOCUMENTS", 1)
    monkeypatch.setattr(evidence, "EVERY_DOCUMENT", 1)
    files = InMemoryDocumentFiles()
    documents = listing(published(files, 0, VENDOR), published(files, 1, VENDOR))
    asked = []

    def found(function, event, **kwargs):
        asked.append(event)
        row = from_graph(function, event)["bindings"][0]
        other = {"doc": "urn:knoria:p:document/d1", "name": "규정 1.pdf"}
        other |= {"text": "그 밖의", "quote": "그 밖"}
        return {"bindings": [row, row | {k: {"value": v} for k, v in other.items()}]}

    rules = graph_rules("reader", documents, sheets=KeptSheets(files), call=found)
    said = [(r["document"], r["says"]) for r in rules("p", SNAPSHOT, ["dw.vendor"])]
    assert asked and said == [("규정 0.pdf", VENDOR[2]), ("규정 1.pdf", "그 밖의")]


def test_files_and_graph_together_take_no_longer_than_a_question_waits():
    files = InMemoryDocumentFiles()
    document = published(files, 0, VENDOR)
    release = threading.Event()
    files.get_json = lambda key: release.wait(5) and ""  # type: ignore[method-assign,assignment,return-value]

    def slow(*_args, **_kwargs):
        release.wait(5)
        return {"bindings": []}

    rules = graph_rules(
        "reader", listing(document), sheets=KeptSheets(files), call=slow, deadline=1.0
    )
    started = time.monotonic()
    try:
        assert rules("p", SNAPSHOT, ["dw.vendor"]) == []
        # Half a second for the files, then the rest of the second alone for the graph.
        assert time.monotonic() - started < 1.35
    finally:
        release.set()


def test_a_sheet_is_read_once_a_window_and_again_for_a_new_analysis_or_new_links():
    files = InMemoryDocumentFiles()
    document = published(files, 0, VENDOR)
    opened = []
    keep = files.get_json
    files.get_json = lambda key: opened.append(key) or keep(key)  # type: ignore[method-assign]
    now = [0.0]
    sheets = KeptSheets(files, clock=lambda: now[0])
    assert sheets.sheet(document) is sheets.sheet(document) and len(opened) == 6
    # Judged again: another receipt, whatever the window.
    linked_again = published(files, 0, ORDER)
    assert sheets.sheet(linked_again).said[0].text == ORDER[2]
    now[0] = KeptSheets.SECONDS
    opened.clear()
    sheets.sheet(document)
    assert len(opened) == 6


def handbook(files: InMemoryDocumentFiles) -> Document:
    """A handbook past what a question is given, of no table anyone linked: figures of
    pages of prose, a rule of one of them, a rule of all, and what each bears on."""
    page = " It is described at length." * 60
    said = [
        ("metric", "On-time percentage", f"Loans back by their due day over completed ones.{page}"),
        *(("metric", f"Figure {i}", f"Kilometres driven by van {i}.{page}") for i in range(12)),
        ("rule", "", "A second scan moves nothing."),
        ("rule", "", "Days are counted in UTC."),
        ("rule", "", "Vans are washed on Mondays."),
    ]
    document = Document(
        id="book",
        project_id="p",
        name="handbook.md",
        media_type="text/markdown",
        uploaded_by="u",
        uploaded_at=NOW,
        analysis_version=1,
    )
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="book",
        version=1,
        created_at=NOW,
        model="synthetic",
        prompt_version="test",
        statements=[
            DocumentStatement(
                id=f"s{i}",
                kind=kind,
                term=term,
                text=text,
                evidence=Evidence(segment=i, start=0, end=len(text), quote=text),
            )
            for i, (kind, term, text) in enumerate(said)
        ],
    )
    save_analysis(files, analysis)
    bears = DocumentBearings(
        project_id="p",
        document_id="book",
        analysis_version=1,
        model="synthetic",
        created_at=NOW,
        bearings=[
            Bearing(statement="s13", on=["s0"], role="once"),
            Bearing(statement="s14", every=True, role="date"),
            Bearing(statement="s15"),
        ],
    )
    files.put_json(bearings_key("p", "book", 1), bears.model_dump_json())
    graph = document_graph(document, analysis, set(), "ko", None, SNAPSHOT)
    return document.model_copy(update={"evidence_index": graph_membership(graph, "p", "book", 1)})


def test_a_question_saying_no_name_of_a_handbook_is_given_the_figure_it_means_with_its_rules():
    files = InMemoryDocumentFiles()
    rules = graph_rules("reader", listing(handbook(files)), sheets=KeptSheets(files), call=refused)
    asked = "How many loans came back by the day they were due, per branch?"
    given = {r["says"].split(".")[0]: r for r in rules("p", SNAPSHOT, ["dw.orders"], [asked])}
    assert given["Loans back by their due day over completed ones"]["about"] == "On-time percentage"
    assert given["A second scan moves nothing"]["bears_on"] == "On-time percentage"
    assert given["Days are counted in UTC"]["bears_on"] == "everything this document defines"
    # Known to bear on nothing it defines, and the document is too long to give whole.
    assert "Vans are washed on Mondays" not in given
    # Nothing asked, nothing it is known to be about: too long to be given for its own sake.
    assert rules("p", SNAPSHOT, ["dw.orders"]) == []


def test_a_document_of_other_tables_is_not_given_for_the_words_it_shares():
    files = InMemoryDocumentFiles()
    documents = listing(published(files, 0, VENDOR), published(files, 1, ORDER))
    rules = graph_rules("reader", documents, sheets=KeptSheets(files), call=refused)
    said = [r["says"] for r in rules("p", SNAPSHOT, ["dw.orders"], ["신용등급 4등급"])]
    assert said == [ORDER[2]]


def test_what_an_owner_declined_of_a_document_is_not_given():
    files = InMemoryDocumentFiles()
    documents = listing(published(files, 0, VENDOR, ORDER))

    def given(declined) -> list[str]:
        rules = graph_rules(
            "reader", documents, sheets=KeptSheets(files), declined=declined, call=refused
        )
        return [r["says"] for r in rules("p", SNAPSHOT, ["dw.vendor", "dw.orders"])]

    assert given(lambda _: {("d0", "신용등급")}) == [ORDER[2]]
    assert given(lambda project: {("d0", ORDER[2])} if project == "p" else ()) == [VENDOR[2]]
    assert given(lambda _: {("d1", "신용등급")}) == [VENDOR[2], ORDER[2]]
    # Not known which were declined, none is given: the question is written as without them.
    assert given(lambda _: 1 / 0) == []


def test_what_was_found_of_a_document_that_is_not_opened_leaves_out_what_was_declined():
    files = InMemoryDocumentFiles()
    documents = listing(published(files, 0, VENDOR))
    files.get_json = lambda key: 1 / 0  # type: ignore[method-assign,assignment,return-value]
    rules = graph_rules(
        "reader",
        documents,
        sheets=KeptSheets(files),
        declined=lambda _: {("d0", "그래프에서")},
        call=from_graph,
    )
    assert rules("p", SNAPSHOT, ["dw.vendor"]) == []


def test_the_code_carries_out_what_is_said_of_the_tables_asked_alone():
    """A travel expense policy tied to no table is given to the writer, who weighs what it is
    of; the code showed the sales in its currency, and counted their month from its day
    (2026-12-24: core money_display and relative_days carry out what is of the tables)."""
    files = InMemoryDocumentFiles()
    travel = [("rule", "", "Amounts are displayed in US dollars to two decimal places.")]
    statements = [
        DocumentStatement(
            id=f"s{i}", kind=kind, term=term, text=text,
            evidence=Evidence(segment=0, start=i * 100, end=i * 100 + len(text), quote=text),
        )
        for i, (kind, term, text) in enumerate(
            [*travel, ("rule", "", "Calculate last month from today.")]
        )
    ]  # fmt: skip
    document = Document(
        id="t", project_id="p", name="travel.md", media_type="text/markdown", uploaded_by="u",
        uploaded_at=NOW, analysis_version=1,
    )  # fmt: skip
    analysis = DocumentAnalysis(
        project_id="p", document_id="t", version=1, created_at=NOW, model="synthetic",
        prompt_version="test", statements=statements,
    )  # fmt: skip
    save_analysis(files, analysis)
    graph = document_graph(document, analysis, set(), "ko", None, SNAPSHOT)
    document = document.model_copy(update={"evidence_index": graph_membership(graph, "p", "t", 1)})
    rules = graph_rules("reader", listing(document), sheets=KeptSheets(files), call=refused)
    view = SNAPSHOT.model_copy()
    view._document_rules = rules("p", view, ["dw.orders"], ["What was last month's revenue?"])
    assert [r["says"] for r in view._document_rules] == [s.text for s in statements]
    assert not any(of_tables(r) for r in view._document_rules)


def test_the_sheets_held_are_bounded(monkeypatch):
    monkeypatch.setattr(KeptSheets, "MOST", 2)
    files = InMemoryDocumentFiles()
    documents = [published(files, n, VENDOR) for n in range(3)]
    sheets = KeptSheets(files)
    first = sheets.sheet(documents[0])
    for document in documents[1:]:
        sheets.sheet(document)
    assert sheets.sheet(documents[2]) is sheets.sheet(documents[2])
    assert sheets.sheet(documents[0]) is not first


def test_what_a_document_says_of_rows_written_twice_is_read_beside_its_rules():
    """Two orders of one number: what code reads of them goes with the rule it is said by."""
    files = InMemoryDocumentFiles()
    document = published(files, 0, VENDOR, ("dw.orders", "주문", "번호가 같은 주문은 하나다"))
    kept = Repeats(
        statements=["s1"],
        quote="번호가 같은 주문은 하나다",
        row=OneRow(table="dw.orders", each=["grade"]),
        data=RowsAlike(outcome="read", things=2, rows=5, same=2),
    )
    given = {"project_id": "p", "document_id": "d0", "analysis_version": 1, "model": "m"}
    # One that nothing measured is given as the words alone.
    unsure = kept.model_copy(update={"statements": ["s0"], "data": None})
    kept_file = DocumentRepeats(**given, created_at=NOW, kept=[kept, unsure])
    files.put_json(repeats_key("p", "d0", 1), kept_file.model_dump_json())
    rules = graph_rules("reader", listing(document), sheets=KeptSheets(files), call=refused)
    [vendor, order] = rules("p", SNAPSHOT, ["dw.vendor", "dw.orders"])
    assert vendor.repeats == []
    assert order.repeats == [Upheld(document_id="d0", document="규정 0.pdf", repeats=kept)]
    assert order == {
        "document": "규정 0.pdf",
        "kind": "rule",
        "about": "주문",
        "says": "번호가 같은 주문은 하나다",
    }


def test_what_a_document_says_of_rows_in_no_figure_is_read_beside_its_rules():
    """A cancelled order: which rows code leaves out goes with the rule it is said by, where the
    calculations and the data bear it out."""
    files = InMemoryDocumentFiles()
    says = "취소한 주문은 어느 집계에도 넣지 않는다"
    document = published(files, 0, VENDOR, ("dw.orders", "주문", says))
    held = Uncounted(
        statement="s1",
        quote=says,
        out=Condition(table="dw.orders", column="grade", op="=", value="9"),
        by=["매출", "주문 수"],
        tables=[Counted(table="dw.orders")],
        data=RowsOut(rows=5, out=1),
    )
    # One that one calculation alone carries out, and one of a statement no longer in it.
    unsure = held.model_copy(update={"statement": "s0", "by": ["매출"]})
    gone = held.model_copy(update={"statement": "s7"})
    given = {"project_id": "p", "document_id": "d0", "analysis_version": 1, "model": "m"}
    kept_file = DocumentUncounted(**given, created_at=NOW, kept=[held, unsure, gone])
    files.put_json(uncounted_key("p", "d0", 1), kept_file.model_dump_json())
    rules = graph_rules("reader", listing(document), sheets=KeptSheets(files), call=refused)
    [vendor, order] = rules("p", SNAPSHOT, ["dw.vendor", "dw.orders"])
    assert vendor.uncounted == []
    assert order.uncounted == [LeftOut(document_id="d0", document="규정 0.pdf", rule=held)]
    assert order["says"] == says


def test_what_a_document_says_of_the_unit_its_data_is_kept_in_is_read_beside_its_rules():
    """Fees of the orders' file in cents, given in dollars: what turns them goes with the rule
    that says which columns those are."""
    files = InMemoryDocumentFiles()
    cents, dollars = "주문 파일은 센트로 적는다", "보고서의 금액은 달러로 보인다"
    document = published(
        files, 0, VENDOR, ("dw.orders", "주문 파일", cents), ("dw.orders", "보고서", dollars)
    )

    def said(statement: str, quote: str, en: str) -> Unit:
        return Unit(statement=statement, quote=quote, names={"en": en, "ko": en, "ja": en})

    turned = KeptUnit(
        table="dw.orders",
        columns=["fee"],
        kept=said("s1", cents, "cents"),
        given=said("s2", dollars, "dollars"),
        by=100,
    )
    # One given in no other unit, and one of a statement no longer in it.
    alone = KeptUnit(table="dw.orders", columns=["weight"], kept=said("s0", "g", "grams"))
    gone = turned.model_copy(update={"given": said("s7", dollars, "dollars")})
    given = {"project_id": "p", "document_id": "d0", "analysis_version": 1, "model": "m"}
    kept_file = DocumentUnits(**given, created_at=NOW, kept=[turned, alone, gone])
    files.put_json(units_key("p", "d0", 1), kept_file.model_dump_json())
    rules = graph_rules("reader", listing(document), sheets=KeptSheets(files), call=refused)
    [vendor, order, report] = rules("p", SNAPSHOT, ["dw.vendor", "dw.orders"])
    assert vendor.units == report.units == []
    assert order.units == [GivenUnit(document_id="d0", document="규정 0.pdf", unit=turned)]
    assert order["says"] == cents and "fee" not in str(dict(order))
