"""A published document's definitions become term candidates with their citations; one
compared with a metric and found different by structure becomes one decision card, one
whose comparison is pending is kept apart, both read by questions while undecided
(application/knowledge/document_definitions.py). Two synthetic documents; the model's
reading onto the catalog is given (STRUCTURES)."""

import json
from datetime import UTC, datetime
from functools import partial

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.document_definitions import (
    CLASS,
    CONTEXT,
    Comparer,
    compared,
    definitions_of,
    pending,
)
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from core.analysis.interpret import Filter
from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Evidence
from core.knowledge.definition_structure import RelatedRows, StructuredDefinition
from core.knowledge.document_definitions import DocumentDefinition, for_questions, read_unread
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
)

NOW = datetime(2026, 10, 21, tzinfo=UTC)
PROJECT = "p"
ACTIVE = MetricKnowledge(
    id="shop.vendor.active_vendors",
    name="active_vendors",
    label="Active vendors",
    table="shop.vendor",
    aggregation="count_distinct",
    target_column="vendor_id",
    filters=[Filter(column="active_flag", op="=", value="Y")],
    time_column=None,
)
AMOUNT = MetricKnowledge(
    id="shop.purchase.purchase_amount",
    name="purchase_amount",
    label="Purchase amount",
    table="shop.purchase",
    aggregation="sum",
    target_column="subtotal",
    time_column=None,
)
# What the document's sellers are counted by: as it says, and by a condition it does not say.
SELLERS = ACTIVE.model_copy(
    update={
        "id": "shop.seller.sellers",
        "name": "sellers",
        "label": "Listed sellers",
        "synonyms": ["Active vendor"],
        "table": "shop.seller",
        "target_column": "seller_id",
        "filters": [],
    }
)
OPEN = SELLERS.model_copy(
    update={
        "id": "shop.seller.open_sellers",
        "name": "open_sellers",
        "label": "Open sellers",
        "filters": [Filter(column="seller_id", op="!=", value="0")],
    }
)
POLICY = "A vendor with at least one approved purchase order in the last 90 days"
CONTRACT = "A vendor whose supply contract is in force"
SELLER = "A marketplace seller who listed an item this month"


VENDORS = {"mapped": True, "table": "shop.vendor", "aggregation": "count_distinct"}
# How the model reads each definition onto the catalog (definition_structure.structured).
STRUCTURES = {
    POLICY: StructuredDefinition(
        **VENDORS, column="vendor_id", related_rows=[RelatedRows(table="shop.purchase")]
    ),
    CONTRACT: StructuredDefinition(mapped=False, unmapped=["supply contract in force"]),
    "The subtotal of an order, before tax": StructuredDefinition(
        mapped=True, table="shop.purchase", aggregation="sum", column="subtotal"
    ),
    SELLER: StructuredDefinition(
        mapped=True, table="shop.seller", aggregation="count_distinct", column="seller_id"
    ),
}
COMPARER = Comparer(structure=lambda _snapshot, _tables, _word, meaning: STRUCTURES.get(meaning))


def knowledge_snapshot() -> KnowledgeSnapshot:
    def table(name, *columns):
        return TableKnowledge(
            id=f"shop.{name}",
            database="shop",
            name=name,
            source_id="s",
            columns=[ColumnKnowledge(name=c, type="string") for c in columns],
        )

    return KnowledgeSnapshot(
        project_id=PROJECT,
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[
            table("vendor", "vendor_id", "active_flag"),
            table("purchase", "subtotal"),
            table("seller", "seller_id"),
        ],
        joins=[],
        code_domains=[],
        concepts=[
            Concept(
                name=name,
                label=name.title(),
                identifiers=[f"shop.{name}.{key}"],
            )
            for name, key in (("vendor", "vendor_id"), ("seller", "seller_id"))
        ],
        metrics=[ACTIVE, AMOUNT],
    )


def document(id_: str, name: str) -> Document:
    return Document(
        id=id_,
        project_id=PROJECT,
        name=name,
        media_type="application/pdf",
        uploaded_by="alice",
        uploaded_at=NOW,
        status="analyzed",
        analysis_version=1,
        sha256=id_ * 8,
    )


def analysis(id_: str, *said: tuple[str, str, str]) -> DocumentAnalysis:
    return DocumentAnalysis(
        project_id=PROJECT,
        document_id=id_,
        version=1,
        created_at=NOW,
        model="synthetic",
        prompt_version="1",
        knowledge_version=1,
        statements=[
            DocumentStatement(
                id=f"s{i}",
                kind=kind,
                term=term,
                text=text,
                evidence=Evidence(segment=i, quote=text, start=0, end=len(text)),
            )
            for i, (kind, term, text) in enumerate(said)
        ],
    )


@pytest.fixture
def intake():
    artifacts = InMemoryArtifactStore()
    knowledge = InMemoryKnowledgeRepository()
    publish_version(
        artifacts,
        knowledge,
        knowledge_snapshot(),
        origin="test",
        applied="automatic",
        replaces=None,
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    found = ExpansionIntake(
        registry, identifiers=InMemoryIdentifierRepository(), knowledge=knowledge
    )
    found.document = partial(found.document, comparer=COMPARER)
    return found


POLICY_DOC = document("doc-policy", "Purchasing policy.pdf")
POLICY_READ = analysis(
    "doc-policy",
    ("definition", "Active vendor", POLICY),
    ("definition", "Active vendor", POLICY),  # said twice: one definition, two citations
    ("metric", "Purchase amount", "The subtotal of an order, before tax"),
)
BANDS_DOC = document("doc-bands", "Approval bands.pdf")
BANDS_READ = analysis(
    "doc-bands",
    ("rule", "", "Orders over 5,000 need a director's approval"),
    ("definition", "Approval band", "The amount range a role may approve"),
    ("definition", "active  Vendor", CONTRACT),  # the same word, written otherwise
)


def classes(registry: ExpansionRegistry) -> dict[str, str]:
    found = {}
    for case in registry.cases(PROJECT, limit=100)[0]:
        row = registry.records.get(PROJECT, CLASS + case.id)
        found[case.target] = row.data["disposition"] if row else "none"
    return found


def test_definitions_become_candidates_and_one_conflict_one_card_with_both_documents(intake):
    registry = intake.registry
    first = intake.document(POLICY_DOC, POLICY_READ)
    second = intake.document(BANDS_DOC, BANDS_READ)
    assert len(first) == 2 and len(second) == 2  # each distinct definition, once
    # One case per word: the two documents' "active vendor" are alternatives of one.
    assert classes(registry) == {
        "active vendor": "decision",
        "purchase amount": "source",
        "approval band": "source",
    }
    contexts = registry.records.page(PROJECT, CONTEXT)[0]
    cards = [row for row in contexts if "definition" in row.data]
    assert [row.data["definition"]["word"] for row in cards] == ["Active vendor"]
    held = [d for row in cards for d in row.data["definition"]["alternatives"]]
    # The contract's definition maps onto no column: pending, kept off the card.
    assert {(d["document_id"], d["meaning"]) for d in held} == {("doc-policy", POLICY)}
    policy = next(d for d in held if d["document_id"] == "doc-policy")
    assert policy["metrics"] == [ACTIVE.id]
    assert policy["citations"] == [
        "document:doc-policy#analysis-1/segment-0",
        "document:doc-policy#analysis-1/segment-1",
    ]
    need = cards[0].data["need"]
    assert POLICY in need["reason"] and "active_flag = Y" in need["reason"]
    assert "문서는 조건을 더합니다" in need["reason"]
    assert cards[0].data["disposition"] == "decision"
    # The candidate keeps the document's citations as its evidence.
    candidate = registry.candidate(PROJECT, policy["candidate_id"])
    [support] = registry.supports(PROJECT, candidate.id)[0]
    references = json.loads(registry.artifacts.get_json(support.references_key))
    assert references == policy["citations"]
    # Questions read both while undecided: the conflict, and the one pending.
    found = pending(registry.records, PROJECT)
    read = {d.meaning: d for d in found if not d.read_as_words}
    assert read.keys() == {POLICY, CONTRACT}
    # The others the analysis read no structure of: given a question as their words.
    assert {d.word for d in found if d.read_as_words} == {"Approval band"}
    assert read[POLICY].metrics == [ACTIVE.id] and read[CONTRACT].pending == [ACTIVE.id]
    assert read[CONTRACT].metrics == []


def test_the_same_word_from_two_documents_is_one_card(intake):
    intake.document(POLICY_DOC, POLICY_READ)
    intake.document(BANDS_DOC, BANDS_READ)
    cards = [
        row for row in intake.registry.records.page(PROJECT, CONTEXT)[0] if "definition" in row.data
    ]
    assert len(cards) == 1


def test_an_unchanged_reanalysis_writes_no_new_candidate_or_card(intake):
    registry = intake.registry
    ids = intake.document(POLICY_DOC, POLICY_READ)
    [card] = [r for r in registry.records.page(PROJECT, CONTEXT)[0] if "definition" in r.data]
    again = POLICY_READ.model_copy(update={"version": 2})
    assert intake.document(POLICY_DOC.model_copy(update={"analysis_version": 2}), again) == ids
    [after] = [r for r in registry.records.page(PROJECT, CONTEXT)[0] if "definition" in r.data]
    # The same decision (its premise unchanged), cited at the analysis now published.
    assert after.data["decision_key"] == card.data["decision_key"]
    [cited] = after.data["definition"]["alternatives"]
    assert all("#analysis-2/" in c for c in cited["citations"])
    assert len(registry.records.page(PROJECT, "CANDIDATE#")[0]) == 2


def test_a_decided_or_deleted_definition_is_no_longer_pending(intake):
    from application.knowledge.expansion_models import Candidate

    registry = intake.registry
    intake.document(POLICY_DOC, POLICY_READ)
    intake.document(BANDS_DOC, BANDS_READ)
    gone = {"doc-bands"}
    assert [
        d.document_id
        for d in pending(registry.records, PROJECT, usable=lambda _p, asked: {*asked} - gone)
    ] == ["doc-policy"]
    [held] = pending(registry.records, PROJECT, usable=lambda _p, _asked: {"doc-policy"})
    row = registry.records.get(PROJECT, "CANDIDATE#" + held.candidate_id)
    rejected = Candidate.model_validate(row.data).model_copy(update={"status": "rejected"})
    registry.records.transact(
        PROJECT, {row.key: row.revision}, {row.key: rejected.model_dump(mode="json")}
    )
    assert [d.document_id for d in pending(registry.records, PROJECT) if not d.read_as_words] == [
        "doc-bands"
    ]


def test_a_document_only_project_registers_source_candidates_and_no_card():
    registry = ExpansionRegistry(InMemoryExpansionRepository(), InMemoryArtifactStore())
    ids = ExpansionIntake(registry).document(POLICY_DOC, POLICY_READ)
    assert len(ids) == 2
    assert set(classes(registry).values()) == {"source"}
    assert [r for r in registry.records.page(PROJECT, CONTEXT)[0]] == []
    # Kept, unread (no knowledge to read them on): nothing asks of them yet.
    held = pending(registry.records, PROJECT)
    assert sorted(d.word for d in held) == ["Active vendor", "Purchase amount"]
    assert not any(d.read_as_words or d.named or d.structure or d.metrics for d in held)


def test_a_document_analysed_before_the_tables_is_read_on_the_knowledge_a_question_reads():
    """Documents may be analysed before any table's knowledge is published: their
    definitions are kept, and a question asked once the tables' knowledge is published
    reads them on it as the document's words, a formula's columns named, as had the
    tables come first; one of another document read on the knowledge stays as read."""
    registry = ExpansionRegistry(InMemoryExpansionRepository(), InMemoryArtifactStore())
    ExpansionIntake(registry).document(POLICY_DOC, POLICY_READ)
    held = pending(registry.records, PROJECT)
    read = {
        d.word: d
        for d in for_questions(knowledge_snapshot(), read_unread(knowledge_snapshot(), held))
    }
    assert read["Purchase amount"].read_as_words
    assert read["Purchase amount"].named == [("shop.purchase", "subtotal")]
    # Its meaning names no column: read as the document's words alone.
    assert read["Active vendor"].read_as_words and read["Active vendor"].named == []
    # What is stored stays unread: the knowledge a question reads may be another's view.
    assert not any(d.read_as_words for d in pending(registry.records, PROJECT))
    # Read already, it is read no further: one read on the knowledge stays as read.
    assert read_unread(knowledge_snapshot(), list(read.values())) == list(read.values())


def test_the_same_word_of_another_subject_makes_no_card(intake):
    from core.documents.model import DocumentEntity

    text = SELLER
    guide = analysis("doc-market", ("definition", "Active vendor", text)).model_copy(
        update={
            "entities": [
                DocumentEntity(
                    id="e1",
                    name="marketplace seller",
                    concept="seller",
                    mentions=[Evidence(segment=0, quote=text, start=0, end=len(text))],
                )
            ]
        }
    )
    guide.statements[0].entities = ["e1"]
    [id] = intake.document(document("doc-market", "Marketplace guide.pdf"), guide)
    registry = intake.registry
    assert classes(registry) == {"active vendor": "source"}
    assert registry.records.page(PROJECT, CONTEXT)[0] == []
    assert registry.candidate(PROJECT, id).status == "open"  # kept as source knowledge
    # And a question is given it, as the document's word for its own subject.
    [held] = pending(registry.records, PROJECT)
    assert held.usable and held.structure["table"] == "shop.seller"
    assert held.metrics == held.equivalent == held.pending == []


@pytest.mark.parametrize(
    ("beside", "usable", "metrics", "equivalent"),
    [([], True, [], []), ([OPEN], False, [OPEN.id], []), ([SELLERS], False, [], [SELLERS.id])],
)
def test_of_the_metrics_a_word_names_those_of_another_thing_say_nothing_of_it(
    beside, usable, metrics, equivalent
):
    """The vendors counted are no reading of a word for sellers, which nothing ties to them. Where
    they are all it names, the document alone says what it is; beside a metric of the sellers it
    is held against that one, or is just what that computes."""
    known = knowledge_snapshot().model_copy(update={"metrics": [ACTIVE, AMOUNT, *beside]})
    said = DocumentDefinition(word="Active vendor", meaning=SELLER, document_id="guide")
    held = compared(known, said, COMPARER)
    assert (held.usable, held.metrics, held.equivalent) == (usable, metrics, equivalent)
    assert held.pending == [] and held.structure["table"] == "shop.seller"
    # A term people keep of the word means something else: that is decided first.
    kept = TermKnowledge(
        term="Active vendor", meaning="In force", source="person", added_by="a", added_at=NOW
    )
    known = known.model_copy(update={"terms": [kept]})
    held = compared(known, said, COMPARER)
    assert held.terms == ["Active vendor"] and not held.usable


def test_every_definition_registered_is_kept_unless_a_metric_is_what_it_says(intake):
    """One neither usable, nor on a card, nor pending is given to no question, and nothing says
    so: that of a word whose metric counted another thing was lost so (2026-12-26)."""
    guide = analysis(
        "doc-guide",
        ("metric", "Purchase amount", "The subtotal of an order, before tax"),  # the metric's
        ("definition", "Active vendor", SELLER),  # its metric is of another thing
        ("definition", "Active vendors", POLICY),  # of the metric's own, by another condition
        ("metric", "Active vendor count", CONTRACT),  # read onto no column
        ("definition", "Listed seller", SELLER),  # no metric's word
        ("definition", "Approval band", "The amount range a role may approve"),  # not read
        ("rule", "", "Orders over 5,000 need a director's approval"),  # of no word
    )
    of = document("doc-guide", "Terms.pdf")
    intake.document(of, guide)
    held = {(d.word, d.meaning) for d in pending(intake.registry.records, PROJECT)}
    known, lost = knowledge_snapshot(), []
    for d in definitions_of(of, guide):
        if d.word and (d.word, d.meaning) not in held:
            lost.append((d.word, compared(known, d, COMPARER).equivalent))
    assert lost == [("Purchase amount", [AMOUNT.id])] and len(held) == 5


def test_a_word_written_with_its_abbreviation_stands_beside_the_metric_where_it_is_read(intake):
    """Its document registers it as a word of no metric, with no card; a question finds the
    metric of its name beside it, and is given of it what it was."""
    guide = analysis(
        "doc-guide",
        ("definition", "Active vendors (AV)", POLICY),
        ("metric", "Purchase amount (PA)", "The subtotal of an order, before tax"),
        ("definition", "Active vendors (regional)", POLICY),  # another name, not its letters
    )
    intake.document(document("doc-guide", "Terms.pdf"), guide)
    registry, knowledge = intake.registry, knowledge_snapshot()
    held = pending(registry.records, PROJECT)
    assert set(classes(registry).values()) == {"source"}
    assert all(d.usable and not (d.metrics or d.pending) for d in held)
    found = {d.word: d for d in for_questions(knowledge, read_unread(knowledge, held))}
    assert found["Active vendors (AV)"].metrics == [ACTIVE.id]
    assert found["Purchase amount (PA)"].equivalent == [AMOUNT.id]
    other = found["Active vendors (regional)"]
    assert not (other.metrics or other.equivalent or other.pending)
    assert all(d.usable for d in found.values()) and len(found) == 3


def test_a_statement_gone_is_taken_off_its_card_and_an_empty_card_is_no_decision(intake):
    registry = intake.registry
    intake.document(POLICY_DOC, POLICY_READ)
    intake.document(BANDS_DOC, BANDS_READ)
    # The bands document read again without its "active vendor": only the policy's left.
    again = analysis(
        "doc-bands", ("definition", "Approval band", "The amount range a role may approve")
    )
    intake.document(BANDS_DOC, again.model_copy(update={"version": 2}))
    [card] = [r for r in registry.records.page(PROJECT, CONTEXT)[0] if "definition" in r.data]
    assert [d["document_id"] for d in card.data["definition"]["alternatives"]] == ["doc-policy"]
    # Its pending definition, gone with its statement.
    assert {d.document_id for d in pending(registry.records, PROJECT) if not d.read_as_words} == {
        "doc-policy"
    }
    # And the policy's too: no card, the case source knowledge again.
    plain = analysis(
        "doc-policy", ("metric", "Purchase amount", "The subtotal of an order, before tax")
    )
    intake.document(POLICY_DOC, plain.model_copy(update={"version": 2}))
    assert [r for r in registry.records.page(PROJECT, CONTEXT)[0] if "definition" in r.data] == []
    assert classes(registry)["active vendor"] == "source"
    assert [d for d in pending(registry.records, PROJECT) if not d.read_as_words] == []


def test_a_metric_changed_to_the_documents_definition_holds_it_no_longer():
    from core.knowledge.document_definitions import still_held

    held = DocumentDefinition(
        word="Active vendor",
        meaning=POLICY,
        document_id="doc-policy",
        metrics=[ACTIVE.id],
        structure=STRUCTURES[POLICY].model_dump(mode="json"),
    )
    data = knowledge_snapshot()
    assert [d.metrics for d in still_held(data, [held])] == [[ACTIVE.id]]
    assert still_held(data.model_copy(update={"metrics": [AMOUNT]}), [held]) == []


def test_without_a_comparer_every_named_metric_is_pending_and_nothing_asked():
    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(
        artifacts, versions, knowledge_snapshot(), origin="t", applied="automatic", replaces=None
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), versions).document(
        POLICY_DOC, POLICY_READ
    )
    assert [r for r in registry.records.page(PROJECT, CONTEXT)[0] if "definition" in r.data] == []
    held = {d.word: d for d in pending(registry.records, PROJECT)}
    assert {w: (d.metrics, d.pending) for w, d in held.items()} == {
        "Active vendor": ([], [ACTIVE.id]),
        "Purchase amount": ([], [AMOUNT.id]),
    }
