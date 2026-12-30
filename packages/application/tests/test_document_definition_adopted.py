"""A document's definition a person adopts is read by a question as it was read while a
candidate (application/knowledge/document_definitions.adopted_term, core/knowledge/
document_definitions.adopted): a definition of rows counted keeps its conditions as the
term's refers and catalog reading, a code list keeps labelling the column, a route rule
keeps reading the attribute through its relation. Before, an adopted definition kept its
words alone: its conditions, labels and route went with the candidate.

Three synthetic definitions over a rental world: 주요 장르 (a list of genres), 강남점
(a store's code), and the store of a rental read through the staff who handled it."""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.document_definitions import Comparer, pending
from application.knowledge.expansion_decisions import ExpansionDecisions
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_models import ReviewCase, ReviewedCandidate
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import (
    InMemoryKnowledgeRepository,
    load_snapshot,
    publish_version,
)
from application.questions.conversation_state import with_documents
from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Evidence
from core.knowledge.definition_structure import (
    CodeLabel,
    DefinedCondition,
    ReadThrough,
    StructuredDefinition,
)
from core.knowledge.document_definitions import for_questions
from core.knowledge.edit import apply_changes
from core.knowledge.model import Concept, KnowledgeSnapshot, MetricKnowledge
from core.query.definition_choice import definition_choice, document_terms
from core.query.plan import compile_plan
from core.query.route_rules import routed
from core.query.spec import Condition, Dimension, Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table
from test_statement_units import of_no_unit

NOW = datetime(2026, 12, 2, tzinfo=UTC)
FILM, RENTAL, INVENTORY, STAFF, STORE = (
    "dw.film", "dw.rental", "dw.inventory", "dw.staff", "dw.store",
)  # fmt: skip
TO_STAFF = join(RENTAL, STAFF, ("staff_id", "staff_id"))
RENTALS = MetricKnowledge(
    id="rentals", name="rentals", label="대여 건수", table=RENTAL, aggregation="count",
    target_column=None, time_column=None,
)  # fmt: skip
GENRES = "영화 장르 중 Action, Drama, Comedy를 주요 장르로 본다"
STORES = "매장 지점 코드 1은 강남점이다"
ROUTE = "대여의 지점은 대여를 처리한 직원의 소속 매장으로 본다"
STRUCTURES = {
    GENRES: StructuredDefinition(
        mapped=True,
        table=FILM,
        aggregation="count",
        conditions=[
            DefinedCondition(
                table=FILM, column="genre", op="in", value=["Action", "Drama", "Comedy"]
            )
        ],
    ),
    STORES: StructuredDefinition(
        mapped=True,
        code_labels=[CodeLabel(table=STORE, column="store_id", value="1", label="강남점")],
    ),
    ROUTE: StructuredDefinition(
        mapped=True,
        reads=[ReadThrough(rows=RENTAL, table=STAFF, column="store_id", name="대여의 지점")],
    ),
}
COMPARER = Comparer(structure=lambda _snapshot, _tables, _word, meaning: STRUCTURES.get(meaning))


def knowledge() -> KnowledgeSnapshot:
    ids = column("store_id", "bigint", "identifier")
    tables = [
        table(
            FILM,
            [column("film_id", "bigint", "identifier"), column("genre", "string", "attribute")],
            role="dimension", label="영화", description="영화와 장르",
        ),
        table(
            RENTAL,
            [
                column("rental_id", "bigint", "identifier"),
                column("inventory_id", "bigint", "identifier"),
                column("staff_id", "bigint", "identifier"),
            ],
            label="대여", description="대여 기록",
        ),
        table(
            INVENTORY,
            [column("inventory_id", "bigint", "identifier"), ids,
             column("film_id", "bigint", "identifier")],
            role="dimension", label="재고",
        ),
        table(
            STAFF, [column("staff_id", "bigint", "identifier"), ids], role="dimension",
            label="직원", description="대여를 처리한 직원과 소속 매장",
        ),
        table(
            STORE, [ids], role="dimension", label="매장", description="매장 지점",
            unique_sets=[["store_id"]],
        ),
    ]  # fmt: skip
    joins = [
        join(RENTAL, INVENTORY, ("inventory_id", "inventory_id")),
        TO_STAFF,
        join(INVENTORY, STORE, ("store_id", "store_id")),
        join(STAFF, STORE, ("store_id", "store_id")),
        join(INVENTORY, FILM, ("film_id", "film_id")),
    ]
    # The store's key: where it appears (each store_id joined to it) follows on publishing.
    store = Concept(name="store", label="매장", identifiers=[f"{STORE}.store_id"])
    return snapshot(tables, joins=joins, metrics=[RENTALS]).model_copy(update={"concepts": [store]})


def registered() -> tuple[ExpansionRegistry, KnowledgeSnapshot]:
    data = knowledge()
    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(artifacts, versions, data, origin="t", applied="automatic", replaces=None)
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    document = Document(
        id="guide", project_id="p", name="운영 지표 정의서.pdf", media_type="application/pdf",
        uploaded_by="alice", uploaded_at=NOW, status="analyzed", analysis_version=1,
        sha256="g" * 64,
    )  # fmt: skip
    said = [
        ("definition", "주요 장르", GENRES),
        ("definition", "강남점", STORES),
        ("rule", "", ROUTE),
    ]
    analysis = DocumentAnalysis(
        project_id="p", document_id="guide", version=1, created_at=NOW, model="synthetic",
        prompt_version="1", knowledge_version=1,
        statements=[
            DocumentStatement(
                id=f"s{i}", kind=kind, term=term, text=text,
                evidence=Evidence(segment=i, quote=text, start=0, end=len(text)),
            )
            for i, (kind, term, text) in enumerate(said)
        ],
    )  # fmt: skip
    ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), versions).document(
        document, analysis, comparer=COMPARER
    )
    # The knowledge as published (where each concept appears follows from its key).
    return registry, load_snapshot(artifacts, versions.active("p"))


def before_and_after() -> tuple[KnowledgeSnapshot, KnowledgeSnapshot]:
    """The knowledge a question is read with while the definitions are candidates, and
    after a person adopts each (as question_runner assembles it: for_questions)."""
    registry, data = registered()
    held = pending(registry.records, "p")
    assert {d.word for d in held} == {"주요 장르", "강남점", "대여의 지점"}
    before = data.model_copy(deep=True)
    before._document_definitions = for_questions(before, held)
    decisions = ExpansionDecisions(registry)
    after = data
    for d in held:
        row = registry.records.get("p", "CASE#" + d.case_id)
        assert row is not None
        case = ReviewCase.model_validate(row.data)
        decision = decisions.prepare(
            "p", d.case_id, case.revision,
            [ReviewedCandidate(id=d.candidate_id, semantic_revision=1, support_revision=1)],
            "adopt", "문서 정의를 채택", "bob", f"adopt-{d.candidate_id}", after, 0,
        )  # fmt: skip
        [prepared] = decisions.changes("p", decision.id)
        after = apply_changes(after, prepared.changes)
    # Adopted, no candidate is open: nothing is pending any more.
    after._document_definitions = for_questions(after, [])
    return before, after


@pytest.fixture(scope="module")
def read() -> tuple[KnowledgeSnapshot, KnowledgeSnapshot]:
    return before_and_after()


def test_a_list_of_values_is_the_same_reading_after_it_is_adopted(read):
    before, after = read
    question = "주요 장르의 대여 건수"
    [candidate] = [t for t in with_documents(before, question).terms if t.term == "주요 장르"]
    [term] = [t for t in with_documents(after, question).terms if t.term == "주요 장르"]
    assert term.refers == candidate.refers and [(r.table, r.column) for r in term.refers] == [
        (FILM, "genre")
    ]
    reading = candidate.meaning.split(", ", 1)[1]
    assert term.meaning == "채택, " + reading and "genre in Action, Drama, Comedy" in reading
    assert candidate.meaning.startswith("자료 기준(미승인)")
    # A person's term now: not read in a second time, nor asked about.
    assert all(t.term != "주요 장르" for t in document_terms(after, question))
    spec = QuerySpec(answerable=True, measures=[Measure(metric="rentals", label="대여 건수")])
    assert definition_choice(after, spec, question) is None


def labels(snapshot: KnowledgeSnapshot) -> dict[str, dict[str, str]]:
    return {
        f"{t.id}.{c.name}": {
            v: label.display or label.meaning for v, label in c.value_labels.items()
        }
        for t in snapshot.tables
        for c in t.columns
        if c.value_labels
    }


def test_a_code_list_labels_the_column_the_same_after_it_is_adopted(read):
    before, after = read
    question = "강남점 대여 건수"
    shown = labels(with_documents(before, question))
    assert shown[f"{STORE}.store_id"] == {"1": "강남점"}
    assert labels(with_documents(after, question)) == shown


def test_a_route_rule_reads_the_attribute_the_same_after_it_is_adopted(read):
    before, after = read
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="rentals", label="대여 건수")],
        dimensions=[Dimension(table=INVENTORY, column="store_id", label="지점")],
        filters=[Condition(table=INVENTORY, column="store_id", op="=", value="1")],
    )
    question = "지점별 대여 건수"
    then, said = routed(with_documents(before, question), spec)
    now, told = routed(with_documents(after, question), spec)
    assert (then.dimensions[0].table, then.dimensions[0].via) == (STAFF, [TO_STAFF.id])
    assert now == then and [n.code for n in told] == [n.code for n in said]
    assert compile_plan(after, now).sql == compile_plan(before, then).sql


def test_adopted_formula_is_available_by_id_only_while_its_terms_still_match():
    from application.knowledge.document_definitions import adopted_term
    from core.knowledge.document_definitions import DocumentDefinition, formulas
    from core.knowledge.model import TermKnowledge
    from core.query.document_held import document_id
    from core.query.held import held_in

    source = snapshot(
        [
            table(
                "dw.moves",
                [column("distance", "double", "measure"), column("elapsed", "double", "measure")],
            )
        ]
    )
    d = formulas(
        source,
        DocumentDefinition(
            document_id="guide",
            word="Travel speed",
            kind="metric",
            meaning="Speed of a trip",
            formula="Travel speed = distance / elapsed",
        ),
    )
    original = TermKnowledge(
        term=d.word, meaning=d.meaning, source="document:guide", added_by="owner", added_at=NOW
    )
    term = adopted_term(source, d, original)
    assert term.document_definition
    key = document_id(d.document_id, d.word)

    def read(t, question="Average travel speed", prior=None, replies=()):
        view = source.model_copy(update={"terms": [t]})
        view._document_definitions = for_questions(view, [])
        return held_in(with_documents(view, question, prior=prior, replies=replies))

    assert read(term)[key].table == "dw.moves"
    assert not read(term, "Count trips")
    # One a reply to what it asked back says is given its calculation too.
    assert not read(term, "Which trips stand out?", replies=["the longest"])
    assert key in read(term, "Which trips stand out?", replies=["the longest", "Travel speed"])
    prior = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [
                {
                    "label": "speed",
                    "table": "dw.moves",
                    "expression": {"definition": key},
                    "aggregation": "avg",
                }
            ],
        }
    )
    assert key in read(term, "Split by month", prior)
    for edit in [{"meaning": "A new meaning"}, {"term": "Different"}, {"source": "document:other"}]:
        changed = term.model_copy(update=edit)
        assert not read(changed)
        assert not read(changed, "Split by month", prior)
    assert term.held is None


def test_pending_unread_calculation_keeps_diagnostics_out_of_the_definition():
    from application.knowledge.document_definitions import _keep_pending, _pending_key
    from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation

    records = InMemoryExpansionRepository()
    reading = ReadCalculation(why="open", detail=["missing input"])
    d = DocumentDefinition(
        document_id="guide",
        word="Travel speed",
        meaning="Speed of a trip",
        calculation=reading,
    )
    _keep_pending(records, "p", d)
    stored = records.get("p", _pending_key(d.document_id, d.candidate_id)).data
    assert "calculation" not in stored["definition"]
    assert stored["calculation_diagnostic"] == reading.model_dump(mode="json")
    assert DocumentDefinition.model_validate(stored["definition"]).meaning == d.meaning


def test_review_keeps_each_failed_reading_separate_and_never_executes_diagnostics():
    from application.knowledge.document_definitions import _context, _held
    from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation

    view = snapshot([table("dw.moves", [column("distance", "double", "measure")])])
    items = [
        DocumentDefinition(
            document_id=name,
            metrics=["speed"],
            word="Travel speed",
            meaning="Speed of a trip",
            calculation=ReadCalculation(why="open", detail=[name]),
        )
        for name in ("guide", "manual")
    ]
    context = _context(view, "choice", items)
    assert all("calculation" not in d for d in context["definition"]["alternatives"])
    context["definition"]["alternatives"].reverse()
    assert _held(context) == items[::-1]
    for diagnostic in context["calculation_diagnostics"].values():
        diagnostic["held"] = {"id": "untrusted"}
    assert all(d.calculation is None for d in _held(context))


@pytest.mark.parametrize("tables_first", [False, True])
@pytest.mark.parametrize("missing", [False, True])
def test_document_calculation_publish_and_retry(monkeypatch, tables_first, missing):
    from application.documents.document_pipeline import DocumentPipeline
    from application.documents.document_store import (
        InMemoryDocumentFiles,
        InMemoryDocumentRepository,
        save_analysis,
    )
    from core.query import document_calculation as dc
    from core.query.held import held_in

    requests = []

    def converse(**request):
        if (none := of_no_unit(request)) is not None:
            return none
        requests.append(request)

        result = {"kind": "figure", "figure": "moves.distance / moves.elapsed"}
        if missing:
            lack = {"name": "base", "why": "which_rows", "asks": "Which trips count?"}
            result = {"kind": "none", "missing": [lack, lack]}
        said = json.loads(request["messages"][0]["content"][0]["text"])["definition"]
        call = {"toolUseId": "t", "name": dc.TOOL, "input": {"says_how": said, **result}}
        return {
            "output": {"message": {"role": "assistant", "content": [{"toolUse": call}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
            "stopReason": "tool_use",
        }

    from types import SimpleNamespace

    monkeypatch.setattr("core.knowledge.definition_structure.read_definition", lambda *a: None)
    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    source = snapshot(
        [
            table(
                "dw.moves",
                [column("distance", "double", "measure"), column("elapsed", "double", "measure")],
            )
        ]
    )

    def publish():
        publish_version(artifacts, versions, source, origin="t", applied="automatic", replaces=None)

    if tables_first:
        publish()
    doc = Document(
        id="guide",
        project_id="p",
        name="Rules.pdf",
        media_type="application/pdf",
        uploaded_by="alice",
        uploaded_at=NOW,
        status="analyzed",
        analysis_version=1,
        sha256="a" * 64,
    )
    words = "Travel speed is the distance divided by elapsed time."
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="guide",
        version=1,
        created_at=NOW,
        model="synthetic",
        prompt_version="1",
        knowledge_version=1 if tables_first else None,
        statements=[
            DocumentStatement(
                id="s",
                kind="metric",
                term="Travel speed",
                text=words,
                evidence=Evidence(segment=0, quote=words, start=0, end=len(words)),
            )
        ],
    )
    pipeline = DocumentPipeline(
        documents=InMemoryDocumentRepository(),
        files=InMemoryDocumentFiles(),
        artifacts=artifacts,
        knowledge=versions,
        model_id="synthetic",
        query_factory=lambda *args: pytest.fail("unexpected warehouse call"),
        model_client=lambda: SimpleNamespace(converse=converse),
        expansion=ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), versions),
    )
    pipeline.documents.put_new(doc)
    save_analysis(pipeline.files, analysis)
    assert pipeline._comparer(doc).calculations is not None
    pipeline.document_calculations = False
    assert pipeline._comparer(doc).calculations is None
    pipeline._after_publish(doc, analysis)
    assert not requests
    pipeline.document_calculations = True
    pipeline._after_publish(doc, analysis)
    if not tables_first:
        assert not requests
        publish()
        assert pipeline.register_again("p", "guide")
    if missing:
        from application.knowledge.document_definitions import compared_in

        view = load_snapshot(artifacts, versions.active("p"))
        [item] = compared_in(registry, doc, review=view)
        assert item["questions"] == [{"kind": "missing", "ask": "Which trips count?"}]
        assert "questions" not in compared_in(registry, doc)[0]
        # Knowledge published since answers none of it: still missing, still asked.
        later = view.model_copy(update={"version": 2})
        assert compared_in(registry, doc, review=later)[0]["questions"] == item["questions"]
        assert len(requests) == 1
        assert pending(registry.records, "p")[0].calculation is None
        return
    assert len(requests) == 2
    assert pipeline.register_again("p", "guide")
    assert len(requests) == 2
    [d] = pending(registry.records, "p")
    assert d.calculation and d.calculation.held
    view = load_snapshot(artifacts, versions.active("p"))
    view._document_definitions = for_questions(view, [d])
    [held] = held_in(with_documents(view, "Show average travel speed")).values()
    assert dc.unbound(view, held) is None
    from test_query_semantics import run

    from core.query.plan.held import placed

    request = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [
                {
                    "label": "speed",
                    "table": "dw.moves",
                    "aggregation": "avg",
                    "expression": {"definition": held.id},
                }
            ],
        }
    )
    spec = placed(request, {held.id: held}).spec
    assert run(view, spec, {"dw.moves": [(12, 2), (40, 4), (20, 0)]}) == [(8.0,)]
    assert not held_in(with_documents(view, "Count trips"))
    assert len(requests) == 2

    reader = pipeline._comparer(doc).calculations
    raw = d.model_copy(update={"calculation": None})
    direct = raw.model_copy(update={"formula": "Travel speed = distance / elapsed"})
    [known] = reader(view, [direct], registry.records)
    assert known.calculation is None
    assert len(requests) == 2
    revised = raw.model_copy(update={"quotes": ["Speed equals distance divided by elapsed time."]})
    [updated] = reader(view, [revised], registry.records)
    assert updated.calculation and updated.calculation.held
    assert len(requests) == 4
    # One sentence the analysis read twice, worded apart: one definition, one calculation.
    other = raw.model_copy(update={"meaning": "How far a trip gets in an hour"})
    twice = reader(view, [raw, other], registry.records)
    assert [t.calculation.held["id"] for t in twice] == [d.calculation.held["id"]] * 2
    assert len(requests) == 6
    records = registry.records
    records.transact("p", {"SOURCE_BLOCK#guide": None}, {"SOURCE_BLOCK#guide": {}})
    [blocked] = reader(view, [raw], records)
    assert blocked.calculation is None
    assert len(requests) == 6


def test_optional_reviewed_average_requires_its_score_and_preserves_other_aggregations():
    from test_document_pairs import decision, review_example

    from core.knowledge.document_definitions import DocumentDefinition
    from core.query.document_calculation import says
    from core.query.document_held import document_id
    from core.query.held import held_in
    from core.query.spec_attempt import read_held

    view, d = review_example()
    d.word = "Mean VT-04 value per warehouse"
    key = document_id(d.document_id, d.word)
    view.tables[0].columns[1].name = "vt04_value"
    d.calculation.held.update(id=key, term=d.word)
    d.calculation.held["measures"][0]["column"] = "vt04_value"
    part = DocumentDefinition(word="VT-04 value", meaning="Reading per item", document_id="guide")
    d.calculation.written_with = {part.word: says(part)}
    d._weight = decision(view, d, "once")
    view._document_definitions = [part, d]
    question = "VT-04의 최댓값 하나만 알려줘"
    choice = with_documents(view, question)
    assert key in held_in(choice)
    raw = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="shop.items", column="vt04_value", aggregation="max", label="Peak")
        ],
    )
    assert read_held(choice, raw, question, may_send_back=False).spec == raw
    assert not held_in(view)
    view.metrics = [RENTALS.model_copy(update={"synonyms": ["VT04"], "status": "valid"})]
    assert not held_in(with_documents(view, question))
    view.metrics.clear()
    from application.knowledge.document_definitions import adopted_term
    from core.knowledge.model import TermKnowledge

    source = TermKnowledge(
        term=d.word,
        meaning=d.meaning,
        source=f"document:{d.document_id}",
        added_by="owner",
        added_at=NOW,
    )
    adopted = adopted_term(view, d, source)
    assert adopted.document_definition
    after = view.model_copy(update={"terms": [adopted]})
    read = with_documents(after, question)
    assert [t.term for t in read.terms] == [d.word]
    assert key in held_in(read)
    renamed = adopted.model_copy(update={"meaning": "A separate project rule"})
    assert not held_in(with_documents(after.model_copy(update={"terms": [renamed]}), question))
    part.meaning = "Different population"
    assert not held_in(with_documents(view, question))
    view._document_definitions = [d]
    assert not held_in(with_documents(view, question))


def test_a_definition_written_again_leaves_the_owners_decision_as_it_is():
    """Whatever writes a definition's row (an analysis, a translation, another release)
    writes nothing of what was decided of it: a row of its own."""
    from application.knowledge.document_definitions import _keep_pending, _pending_key
    from application.knowledge.expansion_store import InMemoryExpansionRepository
    from application.knowledge.weight_reviews import DECIDED, _key, decided
    from core.knowledge.document_definitions import DocumentDefinition, ReviewedWeight, WeightRoute
    from core.knowledge.model import TextForm

    d = DocumentDefinition(word="Volume", meaning="Units", document_id="doc", candidate_id="id")
    records = InMemoryExpansionRepository()
    names = [n for n in WeightRoute.model_fields]
    choice = ReviewedWeight(
        route=WeightRoute(**{n: n for n in names}), policy="once", wordings=["w"]
    )
    key = _key("doc", d.word)
    assert key.startswith(DECIDED)
    body = {"document": "doc", "word": d.word, "decision": choice.model_dump(mode="json")}
    records.transact("p", {key: None}, {key: body})
    _keep_pending(records, "p", d)
    translated = d.model_copy(
        update={"i18n": {"ja": TextForm(label="数量", origin="edited", basis="words")}}
    )
    _keep_pending(records, "p", translated)
    _keep_pending(records, "p", translated.model_copy(update={"formula": "Volume = units * 2"}))
    row = records.get("p", _pending_key("doc", "id"))
    assert set(row.data) == {"definition"} and row.data["definition"]["formula"]
    [about] = decided(records, "p")
    assert (about.document_id, about.word, about._decided) == ("doc", "Volume", choice)
    # Withdrawn, or kept by a release that says it otherwise: none.
    for given in (None, {"policy": "twice"}):
        revision = records.get("p", key).revision
        records.transact("p", {key: revision}, {key: {**body, "decision": given}})
        assert decided(records, "p") == []
